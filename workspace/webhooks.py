"""Signed messages that tell other apps at once when something changes.

A change writes an event in its own transaction, so neither exists without the other. Events go out at the end of the
request that made them. One that can't be delivered waits, and later requests try it again, so no background worker or
paid queue is needed. A message only says what changed: the app reads the details through the API, with its own rights.
"""
import hashlib
import hmac
import http.client
import ipaddress
import json
import secrets
import socket
import ssl
import time
from contextvars import ContextVar
from datetime import timedelta
from urllib.parse import urlsplit
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import models
from django.db.models import Exists, OuterRef, Q
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from .ecosystem import IntegrationToken, authenticate, error
from .models import Comment, KnowledgePage, Membership, Notification, SiteConfiguration, Space, Sprint, Task

TIMEOUT=3
BATCH=50
MOST=10
WAITS=[timedelta(minutes=m) for m in (1,5,15,60,240,720)]
GIVE_UP=timedelta(days=3)

class Webhook(models.Model):
    space = models.ForeignKey(Space,on_delete=models.CASCADE,related_name="webhooks")
    # The app that set it up for itself. Empty when a person did, on the Connected apps page.
    token = models.OneToOneField(IntegrationToken,on_delete=models.CASCADE,null=True,blank=True,related_name="webhook")
    url = models.CharField(max_length=500)
    # Both sides need it to sign and check, so it can't be kept as a hash.
    secret = models.CharField(max_length=200)
    active = models.BooleanField(default=True)
    created = models.DateTimeField(auto_now_add=True)
    delivered = models.DateTimeField(null=True)
    problem = models.CharField(max_length=200,blank=True)
    failures = models.PositiveSmallIntegerField(default=0)
    failing = models.DateTimeField(null=True)
    retry_at = models.DateTimeField(null=True)
    # Set while one request is sending, so that two never send the same events.
    busy = models.DateTimeField(null=True)

class WebhookEvent(models.Model):
    webhook = models.ForeignKey(Webhook,on_delete=models.CASCADE,related_name="events")
    type = models.CharField(max_length=20)
    item = models.PositiveBigIntegerField()
    created = models.DateTimeField(auto_now_add=True)

# What the running request has done: the app that made it, and whether something may be waiting to be sent.
running=ContextVar("mallarddesk_request",default=None)

class WebhookMiddleware:
    def __init__(self,get_response): self.get_response=get_response
    def __call__(self,request):
        state={"token":None,"due":False}
        mark=running.set(state)
        try: response=self.get_response(request)
        finally: running.reset(mark)
        if state["due"]: flush()
        if state["token"]:
            # An app's calls also keep email moving while nobody has a page open. Kept short, because the app is waiting.
            from .mail import run
            run(budget=4,most=1)
        return response

def working():
    """Webhooks that are on, and whose app is still connected."""
    now=timezone.now()
    return Webhook.objects.filter(active=True).filter(Q(token=None)|Q(token__revoked_at=None)&(Q(token__expires_at=None)|Q(token__expires_at__gt=now)))

def note(space_id,kind,item,scope):
    state=running.get()
    source=state and state["token"]
    # An app isn't told about what it did itself, nor about what it may not read.
    hooks=[h for h in working().filter(space=space_id).select_related("token") if not h.token or (h.token_id!=source and scope in h.token.scopes.split(","))]
    if not hooks: return
    WebhookEvent.objects.bulk_create([WebhookEvent(webhook=h,type=kind,item=item) for h in hooks])
    if state: state["due"]=True

@receiver(post_save,sender=Task)
def task_saved(instance,created,raw=False,**_):
    if not raw: note(instance.project.space_id,"task.created" if created else "task.updated",instance.pk,"tasks:read")

@receiver(post_save,sender=Comment)
def comment_saved(instance,created,raw=False,**_):
    if created and not raw: note((instance.task or instance.page).project.space_id,"comment.created",instance.pk,"tasks:read" if instance.task_id else "knowledge:read")

@receiver(post_save,sender=KnowledgePage)
def page_saved(instance,created,raw=False,**_):
    if not raw: note(instance.project.space_id,"page.created" if created else "page.updated",instance.pk,"knowledge:read")

@receiver(post_save,sender=Sprint)
def sprint_saved(instance,created,raw=False,**_):
    if not raw: note(instance.project.space_id,"sprint.created" if created else "sprint.updated",instance.pk,"tasks:read")

def describe(events):
    """The events as they are sent. Repeats are sent once, and what no longer exists is left out."""
    wanted=lambda kind:{e.item for e in events if e.type.startswith(kind)}
    text=lambda number:str(number) if number else None
    items={}
    for t in Task.objects.filter(pk__in=wanted("task.")).select_related("project").prefetch_related("external_references"):
        items["task",t.pk]={"task_id":str(t.pk),"project_id":str(t.project_id),"key":t.label,"status":t.status,"references":[{"provider":r.provider,"external_id":r.external_id} for r in t.external_references.all()]}
    for c in Comment.objects.filter(pk__in=wanted("comment.")).select_related("task","page"):
        items["comment",c.pk]={"comment_id":str(c.pk),"task_id":text(c.task_id),"page_id":text(c.page_id),"project_id":str((c.task or c.page).project_id),"public":c.public,"from_customer":c.from_customer}
    for p in KnowledgePage.objects.filter(pk__in=wanted("page.")):
        items["page",p.pk]={"page_id":str(p.pk),"project_id":str(p.project_id),"version":p.version,"archived":bool(p.archived)}
    for s in Sprint.objects.filter(pk__in=wanted("sprint.")):
        items["sprint",s.pk]={"sprint_id":str(s.pk),"project_id":str(s.project_id),"state":s.state}
    last={(e.type,e.item):e for e in events}
    return [{"id":str(e.pk),"type":e.type,"at":e.created.isoformat(),**items[e.type.split(".")[0],e.item]} for e in sorted(last.values(),key=lambda e:e.pk) if (e.type.split(".")[0],e.item) in items]

def private_allowed():
    """Addresses inside the server's own network, when the person who runs it says so. Never on a hosted site."""
    return not settings.HOSTED and SiteConfiguration.objects.filter(pk=1,private_webhooks=True).exists()

def address_problem(url):
    try:
        parts=urlsplit(url)
        parts.port
    except ValueError: return "That isn't a web address."
    if len(url)>500 or not parts.hostname or parts.username or parts.password or parts.fragment or not url.isascii() or not url.isprintable() or " " in url: return "That isn't a web address."
    if parts.scheme=="https" or (parts.scheme=="http" and private_allowed()): return ""
    return "Use an address that starts with https://."

class PinnedHTTP(http.client.HTTPConnection):
    """Connects to the address that was checked, so a name can't point elsewhere a moment later."""
    ip=None
    def connect(self): self.sock=socket.create_connection((self.ip,self.port),self.timeout)

class PinnedHTTPS(http.client.HTTPSConnection):
    ip=None
    def connect(self): self.sock=ssl.create_default_context().wrap_socket(socket.create_connection((self.ip,self.port),self.timeout),server_hostname=self.host)

def allowed(ip,private):
    ip=getattr(ip,"ipv4_mapped",None) or ip
    if ip.is_multicast or ip.is_link_local or ip.is_unspecified or ip.is_reserved: return False
    return private or ip.is_global

def locate(host,port):
    """The checked address behind a name, to connect to, or a sentence that says why there is none."""
    try: found=[ipaddress.ip_address(row[4][0]) for row in socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)]
    except (OSError,UnicodeError): return None,"There is no site at that address."
    private=private_allowed()
    if not found or not all(allowed(ip,private) for ip in found): return None,"That address is on a private network, which this site can't reach."
    return str(next((ip for ip in found if ip.version==4),found[0])),""

def post(url,body,headers):
    """Returns a sentence that says what went wrong, or nothing. Redirects are not followed and the answer is not read."""
    wrong=address_problem(url)
    if wrong: return wrong
    parts=urlsplit(url)
    secure=parts.scheme=="https"
    connection=None
    try:
        port=parts.port or (443 if secure else 80)
        ip,wrong=locate(parts.hostname,port)
        if wrong: return wrong
        connection=(PinnedHTTPS if secure else PinnedHTTP)(parts.hostname,port,timeout=TIMEOUT)
        connection.ip=ip
        connection.request("POST",(parts.path or "/")+("?"+parts.query if parts.query else ""),body,headers)
        status=connection.getresponse().status
        return "" if 200<=status<300 else f"It answered with an error ({status})."
    except ssl.SSLError: return "Its security certificate isn't valid."
    except TimeoutError: return f"It didn't answer within {TIMEOUT} seconds."
    except (OSError,http.client.HTTPException,ValueError): return "It can't be reached."
    finally:
        if connection: connection.close()

def send(space_id,url,secret,events):
    body=json.dumps({"version":"1","workspace_id":str(space_id),"events":events}).encode()
    stamp=str(int(time.time()))
    signature=hmac.new(secret.encode(),stamp.encode()+b"."+body,hashlib.sha256).hexdigest()
    return post(url,body,{"Content-Type":"application/json","User-Agent":"MallardDesk","MallardDesk-Signature":f"t={stamp},v1={signature}"})

def ping(): return [{"id":secrets.token_hex(8),"type":"ping","at":timezone.now().isoformat()}]

def flush():
    """Send what is waiting. A webhook that failed is left alone until its next try, so a dead address slows nobody down."""
    now=timezone.now()
    waiting=working().filter(Exists(WebhookEvent.objects.filter(webhook=OuterRef("pk")))).filter(Q(retry_at=None)|Q(retry_at__lte=now)).order_by("retry_at","pk")
    for hook in waiting[:3]: deliver(hook)

def deliver(hook):
    for _ in range(3):
        now=timezone.now()
        if not Webhook.objects.filter(pk=hook.pk).filter(Q(busy=None)|Q(busy__lt=now)).update(busy=now+timedelta(seconds=30)): return
        try:
            batch=list(hook.events.order_by("pk")[:BATCH])
            events=describe(batch)
            wrong=send(hook.space_id,hook.url,hook.secret,events) if events else ""
            if wrong: return failed(hook,wrong)
            hook.events.filter(pk__in=[e.pk for e in batch]).delete()
            if events: succeeded(hook)
        finally: Webhook.objects.filter(pk=hook.pk).update(busy=None)
        # Looked at after letting go, so an event that came in meanwhile isn't left behind.
        if not hook.events.exists(): return

def succeeded(hook):
    Webhook.objects.filter(pk=hook.pk).update(delivered=timezone.now(),problem="",failures=0,failing=None,retry_at=None)

def failed(hook,wrong):
    now=timezone.now()
    since=hook.failing or now
    Webhook.objects.filter(pk=hook.pk).update(problem=wrong,failures=min(hook.failures+1,1000),failing=since,retry_at=now+WAITS[min(hook.failures,len(WAITS)-1)])
    if now-since<GIVE_UP: return
    Webhook.objects.filter(pk=hook.pk).update(active=False)
    hook.events.all().delete()
    name=hook.token.name if hook.token else urlsplit(hook.url).hostname
    managers=Membership.objects.filter(space=hook.space_id,role__in=("owner","admin"),user__is_active=True).values_list("user_id",flat=True)
    Notification.objects.bulk_create([Notification(user_id=pk,text=f"{name} couldn't be reached for three days, so it is no longer told about changes",url=reverse("integration_credentials",args=[hook.space_id])) for pk in managers])

def serialize(hook):
    moment=lambda t:t.isoformat() if t else None
    return {"url":hook.url,"active":hook.active,"delivered_at":moment(hook.delivered),"waiting":hook.events.count(),"problem":hook.problem or None}

@csrf_exempt
@require_http_methods(["GET","PUT","DELETE"])
def api(request):
    """An app's own webhook. Each connection has at most one."""
    token=authenticate(request,"tasks:read")
    if isinstance(token,JsonResponse):
        token["Retry-After"]="60"
        return token
    if not token: return error("Unauthorized",401)
    hook=Webhook.objects.filter(token=token).first()
    if request.method=="DELETE":
        if hook: hook.delete()
        return JsonResponse({"version":"1","item":None})
    if request.method=="PUT":
        if len(request.body)>4096: return error("Request too large",413)
        try: body=json.loads(request.body)
        except (ValueError,UnicodeDecodeError): return error("Invalid JSON")
        if not isinstance(body,dict) or set(body)!={"url","secret"} or not all(isinstance(v,str) for v in body.values()): return error("Send url and secret")
        if not 32<=len(body["secret"])<=200 or not body["secret"].isascii(): return error("The secret must be 32 to 200 characters")
        # It is only kept once it has answered, so an address that can't work changes nothing.
        wrong=address_problem(body["url"]) or send(token.space_id,body["url"],body["secret"],ping())
        if wrong: return error(wrong,422)
        hook,_=Webhook.objects.update_or_create(token=token,defaults={"space_id":token.space_id,"url":body["url"],"secret":body["secret"],"active":True,"delivered":timezone.now(),"problem":"","failures":0,"failing":None,"retry_at":None})
    return JsonResponse({"version":"1","item":serialize(hook) if hook else None})

@login_required
@require_POST
def change(request,space_id):
    """Add, test or remove one by hand, for an app that can't set up its own."""
    membership=get_object_or_404(Membership.objects.select_related("space"),user=request.user,space_id=space_id)
    if membership.role not in ("owner","admin"): return HttpResponseForbidden()
    back=redirect("integration_credentials",space_id=space_id)
    number=lambda key:int(request.POST[key]) if request.POST.get(key,"").isdecimal() and len(request.POST[key])<19 else 0
    hooks=membership.space.webhooks
    if "remove" in request.POST:
        get_object_or_404(hooks,pk=number("remove")).delete()
        messages.success(request,"Removed.")
    elif "test" in request.POST:
        hook=get_object_or_404(hooks,pk=number("test"))
        wrong=send(hook.space_id,hook.url,hook.secret,ping())
        if wrong:
            Webhook.objects.filter(pk=hook.pk).update(problem=wrong)
            messages.error(request,f"The test message didn't arrive. {wrong}")
        else:
            succeeded(hook)
            Webhook.objects.filter(pk=hook.pk).update(active=True)
            deliver(hook)
            messages.success(request,"The test message arrived.")
    else:
        url=request.POST.get("url","").strip()
        wrong=address_problem(url) or (f"A workspace can have up to {MOST} of these." if hooks.filter(token=None).count()>=MOST else "")
        if wrong: messages.error(request,wrong)
        else:
            secret="whs_"+secrets.token_urlsafe(32)
            Webhook.objects.create(space=membership.space,url=url,secret=secret)
            from .integration_admin import page
            return page(request,membership.space,signing_secret=secret)
    return back
