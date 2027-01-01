"""Email to the people who work here: their notifications, and links to choose a new password.

One mailbox for the whole site sends it, set up under Settings. Like the help desks' email it needs no mail service and no
worker: mail.run() calls work(). A notification is its own record of what has to be sent, so there is no second outbox.
"""
import smtplib
import time
from datetime import datetime, time as clock, timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, views as auth
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.db import models, transaction
from django.db.models import F, Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from . import letters, mail
from .models import Notification, SiteConfiguration

# So that a burst of notifications becomes one email, and what is read at once becomes none.
PAUSE=timedelta(minutes=2)
MORNING=8
SHOWN=30
PEOPLE=20
RESET_HOURLY=3
RESET_HOURLY_ALL=60
RESET_LASTS=timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT)
SALT="mallarddesk.stop-email"

class Postbox(models.Model):
    """The address that the site itself writes from. There is one, or none."""
    provider = models.CharField(max_length=20)
    address = models.EmailField()
    username = models.CharField(max_length=254)
    # Encrypted. See mail.seal().
    password = models.TextField()
    smtp_host = models.CharField(max_length=253)
    smtp_port = models.PositiveIntegerField(default=465)
    # Where links lead. Never taken from the request that asks for an email, because anyone can make that up.
    site = models.CharField(max_length=200)
    # Notifications from before it was turned on are not sent.
    since = models.DateTimeField()
    problem = models.CharField(max_length=250,blank=True)
    failures = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True)
    busy = models.DateTimeField(null=True)

class MailChoice(models.Model):
    """Which emails someone wants. Without one, each notification is sent."""
    HOW = [("each","As they come in"),("daily","Once a day, in the morning"),("off","Never")]
    user = models.OneToOneField(settings.AUTH_USER_MODEL,on_delete=models.CASCADE,related_name="mail_choice")
    how = models.CharField(max_length=5,choices=HOW,default="each")
    since = models.DateTimeField(default=timezone.now)
    sent = models.DateTimeField(null=True)
    tries = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True)
    problem = models.CharField(max_length=250,blank=True)

class ResetRequest(models.Model):
    """Someone asked for a new password. The link is made when the email is sent and never kept."""
    # Empty when there is no such account. It takes the same time then, so that nobody can find out who has one.
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE,null=True)
    created = models.DateTimeField(auto_now_add=True)
    tries = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True)
    ended = models.BooleanField(default=False)

def turned_on(): return Postbox.objects.exists()

# What is waiting

def last_morning():
    """The latest time that daily emails were due, by the site's own clock."""
    from .middleware import zone
    here=zone(SiteConfiguration.objects.filter(pk=1).values_list("timezone",flat=True).first())
    now=timezone.now().astimezone(here)
    found=datetime.combine(now.date(),clock(MORNING),here)
    return found if found<=now else datetime.combine(now.date()-timedelta(days=1),clock(MORNING),here)

def unsent(box):
    """Notifications that should go out now."""
    now,morning=timezone.now(),last_morning()
    choice="user__mail_choice"
    each=Q(**{choice:None})|Q(**{choice+"__how":"each"})
    daily=Q(**{choice+"__how":"daily",choice+"__since__lt":morning})&(Q(**{choice+"__sent":None})|Q(**{choice+"__sent__lt":morning}))
    return (Notification.objects.filter(read=False,emailed=False,created__gt=box.since,created__lte=now-PAUSE,user__is_active=True).exclude(user__email="")
        .filter(each|daily).filter(Q(**{choice:None})|Q(created__gt=F(choice+"__since"))).filter(Q(**{choice+"__retry_at":None})|Q(**{choice+"__retry_at__lte":now})))

def resets():
    now=timezone.now()
    return ResetRequest.objects.filter(ended=False).filter(Q(retry_at=None)|Q(retry_at__lte=now))

def ready():
    now=timezone.now()
    return Postbox.objects.filter(Q(busy=None)|Q(busy__lt=now),Q(retry_at=None)|Q(retry_at__lte=now))

def due():
    box=ready().first()
    return bool(box) and (resets().exists() or unsent(box).exists())

# Writing and sending

def site_name(): return letters.line(SiteConfiguration.objects.filter(pk=1).values_list("name",flat=True).first() or "MallardDesk")

def letter(box,to,subject,text,stop=""):
    note=EmailMessage()
    note["Subject"]=letters.line(subject)[:200]
    note["From"]=formataddr((site_name(),box.address))
    note["To"]=to
    note["Date"]=formatdate(localtime=False)
    note["Message-ID"]=make_msgid("desk",box.address.rpartition("@")[2])
    note["Auto-Submitted"]="auto-generated"
    if stop:
        note["List-Unsubscribe"]=f"<{stop}>"
        note["List-Unsubscribe-Post"]="List-Unsubscribe=One-Click"
    note.set_content(text)
    return note

def told(box,user,items):
    """One email with everything new for one person."""
    stop=box.site+reverse("mail_stop",args=[signing.dumps(user.pk,salt=SALT)])
    rows=[f"{letters.line(n.text)}\n{box.site}{reverse('notification',args=[n.pk])}" for n in items[:SHOWN]]
    if len(items)>SHOWN: rows.append(f"And {len(items)-SHOWN} more:\n{box.site}{reverse('notifications')}")
    subject=items[0].text if len(items)==1 else f"{len(items)} new notifications"
    end=f"-- \n{site_name()}\nChoose which emails you get: {box.site}{reverse('account')}#email\nStop them all: {stop}"
    return letter(box,user.email,subject,"\n\n".join([*rows,end])+"\n",stop)

def new_password(box,user):
    link=box.site+reverse("password_new",args=[urlsafe_base64_encode(force_bytes(user.pk)),default_token_generator.make_token(user)])
    return letter(box,user.email,f"Choose a new password for {site_name()}",
        f"Someone asked for a new password for your account, {user.get_username()}. Choose it here:\n{link}\n\nThe link works once, within two hours. If it wasn't you, do nothing: your password stays as it is.\n")

class Line:
    """A connection that is made when the first email needs it."""
    def __init__(self,box): self.box,self.server=box,None
    def open(self):
        self.server=self.server or mail.sender(self.box)
        return self.server
    def send(self,note):
        """Returns None when it went out, or (whether that is final, why)."""
        server=self.open()
        try: server.send_message(note,self.box.address,[note["To"].addresses[0].addr_spec])
        except smtplib.SMTPServerDisconnected: raise mail.Trouble(f"{self.box.smtp_host} closed the connection.")
        except mail.REFUSALS as problem: return mail.refusal(problem)
        except OSError as problem: raise mail.plainly(self.box.smtp_host,problem)
    def close(self):
        if self.server: mail.close(self.server)

def later(tries): return timezone.now()+mail.WAITS[min(tries,len(mail.WAITS)-1)]

def send_resets(line,until):
    ResetRequest.objects.filter(created__lt=timezone.now()-timedelta(days=1)).delete()
    for row in resets().select_related("user").order_by("pk")[:PEOPLE]:
        if time.monotonic()>until: return
        wrong=None
        if row.created<timezone.now()-RESET_LASTS: pass
        elif row.user and row.user.is_active and row.user.email: wrong=line.send(new_password(line.box,row.user))
        else: line.open()
        if wrong and not wrong[0]: ResetRequest.objects.filter(pk=row.pk).update(tries=row.tries+1,retry_at=later(row.tries))
        else: ResetRequest.objects.filter(pk=row.pk).update(ended=True)

def send_notifications(line,until):
    people=list(unsent(line.box).values_list("user_id",flat=True).order_by("user_id").distinct()[:PEOPLE])
    for user in get_user_model().objects.filter(pk__in=people).order_by("pk"):
        if time.monotonic()>until: return
        items=list(unsent(line.box).filter(user=user).order_by("pk"))
        if not items: continue
        choice,_=MailChoice.objects.get_or_create(user=user,defaults={"since":line.box.since})
        wrong=line.send(told(line.box,user,items))
        mine=MailChoice.objects.filter(pk=choice.pk)
        if wrong and not wrong[0] and items[0].created>timezone.now()-mail.GIVE_UP:
            mine.update(tries=choice.tries+1,retry_at=later(choice.tries),problem=wrong[1][:250])
            continue
        # Given up on or sent: either way these are done. They are still in the app.
        Notification.objects.filter(pk__in=[n.pk for n in items]).update(emailed=True)
        mine.update(tries=0,retry_at=None,sent=timezone.now(),problem=wrong[1][:250] if wrong else "")

def work(until):
    """Send what is due. Called by mail.run()."""
    if not due(): return
    now=timezone.now()
    if not ready().update(busy=now+timedelta(seconds=120)): return
    box=Postbox.objects.first()
    line=Line(box)
    try:
        send_resets(line,until)
        send_notifications(line,until)
    except mail.Trouble as problem: failed(box,str(problem))
    else: Postbox.objects.update(problem="",failures=0,retry_at=None)
    finally:
        line.close()
        Postbox.objects.update(busy=None)

def failed(box,why):
    Postbox.objects.update(problem=why[:250],failures=min(box.failures+1,1000),retry_at=later(box.failures))
    if box.failures==2:
        people=get_user_model().objects.filter(is_superuser=True,is_active=True)
        # Only in the app, because email is what doesn't work.
        Notification.objects.bulk_create([Notification(user=u,text=f"The site's email isn't working: {why}"[:300],url=reverse("site_email"),emailed=True) for u in people])

# Setting it up

class PostboxForm(mail.ServerRules,forms.ModelForm):
    KINDS=("smtp",)
    MAIN=("address","provider","password")
    provider=forms.ChoiceField(label="Where the mailbox is",choices=[(k,v[0]) for k,v in mail.PROVIDERS.items()])
    password=forms.CharField(label="App password",max_length=500,required=False,strip=True,widget=forms.PasswordInput(attrs={"autocomplete":"new-password"}))
    username=forms.CharField(label="User name, if it isn't the address",max_length=254,required=False)
    smtp_host=forms.CharField(label="SMTP server",max_length=253,required=False)
    smtp_port=forms.IntegerField(label="SMTP port",min_value=1,max_value=65535,required=False)
    class Meta:
        model=Postbox
        fields=["address","provider","password","username","smtp_host","smtp_port"]
        labels={"address":"Address to send from"}

@login_required
def setup(request):
    if not request.user.is_superuser: return HttpResponseForbidden()
    box,possible=Postbox.objects.first(),mail.possible()
    back=redirect("site_email")
    if request.method=="POST" and not possible:
        messages.error(request,"Email only works on the live site, not on a preview.")
        return back
    if request.method=="POST" and "off" in request.POST:
        Postbox.objects.all().delete()
        ResetRequest.objects.all().delete()
        messages.success(request,"Email is off. Notifications stay in the app.")
        return back
    if request.method=="POST" and "test" in request.POST and box:
        if not request.user.email: messages.error(request,"Add your own email address under Your account first.")
        else:
            line=Line(box)
            try: wrong=line.send(letter(box,request.user.email,f"{site_name()} can send email",f"This is the test you asked for. People now get their notifications by email, and can choose a new password by themselves.\n\n{box.site}/\n"))
            except mail.Trouble as problem: wrong=(False,str(problem))
            finally: line.close()
            if wrong: messages.error(request,wrong[1])
            else:
                Postbox.objects.update(problem="",failures=0,retry_at=None)
                messages.success(request,f"Sent to {request.user.email}. Look in the spam folder too.")
        return back
    form=PostboxForm(request.POST or None,instance=box or Postbox(),initial=None if box else {"provider":"gmail"})
    if request.method=="POST" and form.is_valid():
        new=form.save(commit=False)
        new.pk=box.pk if box else 1
        new.site,new.since=request.build_absolute_uri("/").rstrip("/"),box.since if box else timezone.now()
        try: mail.close(mail.sender(new))
        except mail.Trouble as problem: form.add_error(None,str(problem))
        else:
            new.problem,new.failures,new.retry_at="",0,None
            new.save()
            messages.success(request,f"Email is on. It comes from {new.address}.")
            return back
    return render(request,"site_email.html",{"box":Postbox.objects.first(),"form":form,"ready":possible,"without":get_user_model().objects.filter(is_active=True,email="").count()})

# What each person chooses

class ChoiceForm(forms.ModelForm):
    class Meta:
        model=MailChoice
        fields=["how"]
        labels={"how":"Email me my notifications"}
        widgets={"how":forms.RadioSelect}

def choose(user,how):
    choice,new=MailChoice.objects.get_or_create(user=user,defaults={"how":how})
    if not new and choice.how!=how:
        # What came in under the earlier choice is not sent afterwards.
        choice.how,choice.since,choice.retry_at,choice.tries,choice.problem=how,timezone.now(),None,0,""
        choice.save()

@csrf_exempt
@require_http_methods(["GET","POST"])
def stop(request,code):
    """From the link in an email, without signing in. Opening it changes nothing, because mail programs open links by themselves."""
    try: user=get_object_or_404(get_user_model(),pk=signing.loads(code,salt=SALT))
    except signing.BadSignature: user=None
    if user and request.method=="POST": choose(user,"off")
    return render(request,"mail_stop.html",{"found":user,"stopped":bool(user) and request.method=="POST"},status=200 if user else 404)

# A new password

class SignIn(auth.LoginView):
    template_name="login.html"
    redirect_authenticated_user=True

def forgot(request):
    """The answer is the same whether or not there is such an account."""
    on=turned_on() and mail.possible()
    if request.method=="POST" and on:
        who=request.POST.get("who","").strip()[:254]
        if who: ask(who)
        return redirect("password_sent")
    return render(request,"password_forgot.html",{"on":on})

def ask(who):
    hour=timezone.now()-timedelta(hours=1)
    with transaction.atomic():
        # One at a time, so that the limits hold.
        box=Postbox.objects.select_for_update().first()
        recent=ResetRequest.objects.filter(created__gt=hour)
        if not box or recent.count()>=RESET_HOURLY_ALL: return
        found=[u for u in get_user_model().objects.filter(Q(username=who)|Q(email__iexact=who),is_active=True).exclude(email="").order_by("pk")[:5] if u.has_usable_password()]
        found=[u for u in found if recent.filter(user=u).count()<RESET_HOURLY]
        ResetRequest.objects.bulk_create([ResetRequest(user=u) for u in found or [None]])
        # Someone is waiting for it, so a mailbox that failed earlier gets another try.
        Postbox.objects.filter(pk=box.pk).update(retry_at=None)

def sent(request): return render(request,"password_sent.html")

class NewPassword(auth.PasswordResetConfirmView):
    template_name="password_new.html"
    success_url=reverse_lazy("login")
    def get_form(self,*args):
        form=super().get_form(*args)
        form.fields["new_password1"].help_text="At least 12 characters."
        form.fields["new_password2"].help_text=""
        form.fields["new_password2"].label="New password again"
        return form
    def form_valid(self,form):
        answer=super().form_valid(form)
        ResetRequest.objects.filter(user=self.user).update(ended=True)
        messages.success(self.request,"Your new password is saved. Sign in with it.")
        return answer
