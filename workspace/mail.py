"""Email for a help desk, through any mailbox the team already has: SMTP to send, IMAP to read. No mail service is needed.

Whatever has to be sent is written in the same transaction as the reply that caused it. There is no background worker:
an open page, a connected app's call or a free scheduler asks for /mail/run/, and one of them at a time does the work.
The mailbox is only read. Nothing in it is deleted, moved or marked as seen.
"""
import base64
import hashlib
import imaplib
import logging
import re
import secrets
import smtplib
import socket
import ssl
import time
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, models, transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from . import letters
from .models import Comment, Membership, Notification, Project, Task, TaskEvent

TIMEOUT=6
EVERY=timedelta(minutes=2)
WAITS=[timedelta(minutes=m) for m in (1,5,15,60,240,720)]
GIVE_UP=timedelta(days=3)
BATCH=20
# Most of a large message is one attachment that couldn't be kept anyway.
FETCH=7*1024*1024
TEXT_LIMIT=20000
HOURLY_SENDER=10
HOURLY_CONFIRMATIONS=3
PORTS={"smtp":(465,587),"imap":(993,)}

class Mailbox(models.Model):
    """A help desk's address, and how to reach it."""
    project = models.OneToOneField(Project,on_delete=models.CASCADE,related_name="mailbox")
    provider = models.CharField(max_length=20)
    address = models.EmailField()
    username = models.CharField(max_length=254)
    # Encrypted. See seal().
    password = models.TextField()
    smtp_host = models.CharField(max_length=253)
    smtp_port = models.PositiveIntegerField(default=465)
    imap_host = models.CharField(max_length=253)
    imap_port = models.PositiveIntegerField(default=993)
    folder = models.CharField(max_length=100,default="INBOX")
    # Where links in emails lead: the address that was open when it was set up.
    site = models.CharField(max_length=200)
    tell_solved = models.BooleanField(default=True)
    # How far the folder has been read.
    validity = models.PositiveBigIntegerField(default=0)
    last = models.PositiveBigIntegerField(default=0)
    checked = models.DateTimeField(null=True)
    problem = models.CharField(max_length=250,blank=True)
    failures = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True)
    # Set while one request is at work, so that two never send or read the same message.
    busy = models.DateTimeField(null=True)

class Mail(models.Model):
    """One email that came in or goes out. It stays after that, because an answer names the message it answers."""
    KINDS = [("in","Received"),("received","Confirmation"),("reply","Reply"),("solved","Resolved")]
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="mails")
    task = models.ForeignKey(Task,on_delete=models.CASCADE,related_name="mails")
    comment = models.ForeignKey(Comment,on_delete=models.SET_NULL,null=True,related_name="mails")
    kind = models.CharField(max_length=10,choices=KINDS)
    message_id = models.CharField(max_length=250)
    created = models.DateTimeField(auto_now_add=True)
    sent = models.DateTimeField(null=True)
    tries = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(null=True)
    problem = models.CharField(max_length=250,blank=True)
    # Given up, or refused by the customer's side after it was sent.
    ended = models.BooleanField(default=False)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["project","message_id"],name="unique_mail")]

# Passwords

def locks():
    return MultiFernet([Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"mallarddesk.mailbox.v1"+str(key).encode()).digest())) for key in [settings.SECRET_KEY,*settings.SECRET_KEY_FALLBACKS]])
def seal(text): return locks().encrypt(text.encode()).decode()
def unseal(text):
    try: return locks().decrypt(text.encode()).decode()
    except InvalidToken: raise Trouble("The saved password can't be read any more, because the site's key changed. Type it again.")

class Trouble(Exception):
    """Says in a sentence why the mailbox can't be used."""

# Connections. The name is looked up and checked once, and that very address is used.

class Plain(smtplib.SMTP):
    ip=None
    def _get_socket(self,host,port,timeout): return socket.create_connection((self.ip,port),timeout)
class Secure(smtplib.SMTP_SSL):
    ip=None
    def _get_socket(self,host,port,timeout): return self.context.wrap_socket(socket.create_connection((self.ip,port),timeout),server_hostname=host)
class Reader(imaplib.IMAP4_SSL):
    def __init__(self,host,port,ip,context):
        self.ip=ip
        super().__init__(host,port,ssl_context=context,timeout=TIMEOUT)
    def _create_socket(self,timeout): return self.ssl_context.wrap_socket(socket.create_connection((self.ip,self.port),timeout),server_hostname=self.host)

def find(host,port,what):
    from .webhooks import locate, private_allowed
    if port not in PORTS[what] and not private_allowed(): raise Trouble(f"Use port {' or '.join(map(str,PORTS[what]))} for {what.upper()}.")
    ip,wrong=locate(host,port)
    if wrong: raise Trouble(f"{host}: {wrong}".replace("no site","no server"))
    return ip

def plainly(host,problem):
    """What went wrong with a connection, for the person who set it up."""
    if isinstance(problem,Trouble): return problem
    if isinstance(problem,ssl.SSLCertVerificationError): return Trouble(f"{host}: its security certificate isn't valid.")
    if isinstance(problem,TimeoutError): return Trouble(f"{host} didn't answer in time.")
    return Trouble(f"{host} can't be reached or closed the connection.")

REFUSED="{} didn't accept the user name and password. Many providers need an app password here, not your usual one."

def sender(box):
    """A signed-in SMTP connection. Always encrypted."""
    server=None
    try:
        server=(Secure if box.smtp_port==465 else Plain)(timeout=TIMEOUT,local_hostname="[127.0.0.1]",**({"context":ssl.create_default_context()} if box.smtp_port==465 else {}))
        server.ip,server._host=find(box.smtp_host,box.smtp_port,"smtp"),box.smtp_host
        server.connect(box.smtp_host,box.smtp_port)
        if box.smtp_port!=465: server.starttls(context=ssl.create_default_context())
        server.login(box.username,unseal(box.password))
        return server
    except (Trouble,OSError,smtplib.SMTPException,UnicodeError) as problem:
        if server: server.close()
        if isinstance(problem,smtplib.SMTPAuthenticationError) and 500<=problem.smtp_code<600 or isinstance(problem,UnicodeError): raise Trouble(REFUSED.format(box.smtp_host))
        if isinstance(problem,smtplib.SMTPNotSupportedError): raise Trouble(f"{box.smtp_host} doesn't offer an encrypted connection with a password there.")
        raise plainly(box.smtp_host,problem)

def reader(box):
    """A signed-in IMAP connection with the folder open for reading only."""
    server=None
    try:
        server=Reader(box.imap_host,box.imap_port,find(box.imap_host,box.imap_port,"imap"),ssl.create_default_context())
        password=unseal(box.password)
        try: server.login(box.username,password)
        except (server.error,UnicodeError) as problem:
            if isinstance(problem,server.abort): raise
            raise Trouble(REFUSED.format(box.imap_host))
        kind,_=server.select('"'+box.folder.replace("\\","\\\\").replace('"','\\"')+'"',readonly=True)
        if kind!="OK": raise Trouble(f"There is no folder “{box.folder}” in that mailbox.")
        return server
    except (Trouble,OSError,imaplib.IMAP4.error) as problem:
        if server: close(server)
        raise plainly(box.imap_host,problem)

def close(server):
    try: server.logout() if isinstance(server,imaplib.IMAP4) else server.quit()
    except (OSError,imaplib.IMAP4.error,smtplib.SMTPException): pass

def told(server,name):
    """A number the server gave when the folder was opened."""
    value=server.response(name)[1]
    return int(value[-1]) if value and value[-1] and value[-1].isdigit() else 0

def connect(box):
    """Try both ways before anything is kept, and start after the mail that is already there."""
    close(sender(box))
    server=reader(box)
    try:
        validity,following=told(server,"UIDVALIDITY"),told(server,"UIDNEXT")
        if not following: following=max(numbers(server,"UID","1:*"),default=0)+1
        if validity!=box.validity or not box.last: box.validity,box.last=validity,following-1
    except (OSError,imaplib.IMAP4.error) as problem: raise plainly(box.imap_host,problem)
    finally: close(server)

# What has to be sent

def queue(task,kind,comment=None):
    if not task.customer_email or not task.project.desk: return
    box=Mailbox.objects.filter(project=task.project_id).first()
    if not box or (kind=="solved" and not box.tell_solved): return
    if kind=="received":
        # Anyone can type someone else's address in the form.
        since=timezone.now()-timedelta(hours=1)
        if Mail.objects.filter(project=task.project_id,kind=kind,task__customer_email__iexact=task.customer_email,created__gt=since).count()>=HOURLY_CONFIRMATIONS: return
    Mail.objects.create(project=task.project,task=task,comment=comment,kind=kind,message_id=f"<md.{secrets.token_urlsafe(18)}@{box.address.rpartition('@')[2]}>")

@receiver(post_save,sender=Comment)
def replied(instance,created,raw=False,**_):
    if created and not raw and instance.public and not instance.from_customer and instance.task_id: queue(instance.task,"reply",instance)

@receiver(post_save,sender=Task)
def solved(instance,created,raw=False,**_):
    if getattr(instance,"_solved",False) and not raw:
        instance._solved=False
        if not created: queue(instance,"solved")

def compose(box,mail):
    """The email, or None when there is nothing left to say."""
    task=mail.task
    link=box.site+reverse("help_track",args=[task.track])
    note=EmailMessage()
    title=letters.line(task.title)
    subject=f"Re: {title} [{task.label}]"
    if mail.kind=="received":
        # The form takes any address, so this repeats nothing that a stranger typed.
        by_mail=task.mails.filter(kind="in").exists()
        if not by_mail: subject=f"We have your request [{task.label}]"
        text=f"We have your request. Its number is {task.label}.\n\nTo add something, reply to this email. You can also read and answer here:\n{link}"
    elif mail.kind=="solved":
        if task.status!="done": return None
        text=f"Your request is resolved.\n\nHow did we do? You can tell us here:\n{link}#rating\n\nNot solved? Reply to this email and it opens again."
    else:
        if not mail.comment: return None
        text=f"{mail.comment.body or 'We sent you a file.'}\n\n-- \n{letters.line(task.project.name)}\nReply to this email, or see the whole conversation:\n{link}"
    note["Subject"]=subject
    note["From"]=formataddr((letters.line(task.project.name),box.address))
    note["Reply-To"]=box.address
    note["To"]=task.customer_email
    note["Date"]=formatdate(localtime=False)
    note["Message-ID"]=mail.message_id
    earlier=list(task.mails.filter(pk__lt=mail.pk).filter(Q(kind="in")|Q(sent__isnull=False)).order_by("pk").values_list("message_id","kind"))
    if earlier:
        note["In-Reply-To"]=next((i for i,kind in reversed(earlier) if kind=="in"),earlier[-1][0])
        note["References"]=" ".join(i for i,_ in earlier[-10:])
    if mail.kind!="reply": note["Auto-Submitted"]="auto-replied" if mail.kind=="received" else "auto-generated"
    note.set_content(f"{letters.MARKER}\n\n{text}\n")
    if mail.comment:
        for item in mail.comment.files.order_by("pk"):
            main,_,sub=(item.kind or "application/octet-stream").partition("/")
            note.add_attachment(bytes(item.data),maintype=main,subtype=sub,filename=item.name)
    return note

def tell_team(task,text):
    from .desk import team
    from .work import notify
    notify([task.assignee] if task.assignee else team(task.project),None,text,task)

def undelivered(mail,why):
    """Nobody should wait for an answer that never arrived."""
    Mail.objects.filter(pk=mail.pk).update(problem=why[:250],ended=True)
    task=mail.task
    what={"reply":"The last reply","received":"The confirmation","solved":"The message that this is resolved"}[mail.kind]
    if mail.comment: what=f"The reply “{letters.line(mail.comment.body)[:60]}”"
    Comment.objects.create(task=task,app="Email",body=f"{what} did not reach {task.customer_email}. {why}")
    tell_team(task,f"An email about {task.label} did not reach the customer")

def waiting(project=None):
    now=timezone.now()
    found=Mail.objects.exclude(kind="in").filter(sent=None,ended=False).filter(Q(retry_at=None)|Q(retry_at__lte=now))
    return found.filter(project=project) if project else found

BUSY=re.compile(r"limit|quota|rate|too many|try again|5\.4\.5",re.I)

REFUSALS=(smtplib.SMTPResponseException,smtplib.SMTPRecipientsRefused,smtplib.SMTPNotSupportedError,UnicodeError,ValueError)

def refusal(problem):
    """Whether the server's no to one message is final, and its reason."""
    code,words=next(iter(problem.recipients.values())) if isinstance(problem,smtplib.SMTPRecipientsRefused) else (getattr(problem,"smtp_code",550),getattr(problem,"smtp_error",b""))
    words=letters.line(words.decode("utf-8","replace") if isinstance(words,bytes) else words)
    return code>=500 and not BUSY.search(words),f"The mail server said: {words[:180]}" if words else "The address can't be used."

def send_waiting(box,until):
    rows=list(waiting(box.project).select_related("task__project","task__assignee","comment").order_by("pk")[:BATCH])
    if not rows: return
    server=None
    try:
        for mail in rows:
            if time.monotonic()>until: return
            note=compose(box,mail)
            if not note:
                mail.delete()
                continue
            server=server or sender(box)
            try: server.send_message(note,box.address,[mail.task.customer_email])
            except smtplib.SMTPServerDisconnected: raise Trouble(f"{box.smtp_host} closed the connection.")
            except REFUSALS as problem:
                final,why=refusal(problem)
                late=timezone.now()-mail.created>GIVE_UP
                if late or final: undelivered(mail,why)
                else: Mail.objects.filter(pk=mail.pk).update(problem=why[:250],tries=mail.tries+1,retry_at=timezone.now()+WAITS[min(mail.tries,len(WAITS)-1)])
            else: Mail.objects.filter(pk=mail.pk).update(sent=timezone.now(),problem="",tries=mail.tries+1)
    except OSError as problem: raise plainly(box.smtp_host,problem)
    finally:
        if server: close(server)

# What came in

def numbers(server,*what):
    kind,data=server.uid("SEARCH",*what)
    if kind!="OK": raise Trouble("The mailbox couldn't be searched.")
    return sorted(int(n) for row in data if row for n in row.split() if n.isdigit())

class Later(Exception):
    """Leave this message, and those after it, for the next check."""

def read_new(box,until):
    """Returns how many messages became a request or an answer."""
    from .desk import HOURLY_REQUESTS
    server=reader(box)
    taken=0
    try:
        validity=told(server,"UIDVALIDITY")
        if validity!=box.validity:
            # The provider numbered the folder anew. Look again from the day it was last read; known messages are skipped.
            day=(box.checked or timezone.now()).astimezone(timezone.get_fixed_timezone(0))
            months="Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
            recent=numbers(server,"SINCE",f"{day.day}-{months[day.month-1]}-{day.year}")
            box.validity,box.last=validity,(recent[0] if recent else told(server,"UIDNEXT") or max(numbers(server,"UID","1:*"),default=0)+1)-1
            box.save(update_fields=["validity","last"])
        new=[n for n in numbers(server,"UID",f"{box.last+1}:*") if n>box.last]
        for number in new[:BATCH]:
            if time.monotonic()>until: break
            kind,data=server.uid("FETCH",str(number),f"(RFC822.SIZE BODY.PEEK[]<0.{FETCH}>)")
            if kind!="OK": raise Trouble("A message couldn't be read from the mailbox.")
            raw=next((row[1] for row in data if isinstance(row,tuple)),None)
            size=re.search(rb"RFC822\.SIZE (\d+)",b" ".join(b"".join(row[:1]) if isinstance(row,tuple) else row or b"" for row in data))
            if raw:
                try:
                    with transaction.atomic(): taken+=take(box,raw,not size or int(size[1])<=len(raw))
                except Later:
                    tell_managers(box.project,f"More than {HOURLY_REQUESTS} new requests came in within an hour. The other messages to {box.address} wait in the mailbox and follow by themselves.")
                    break
                except IntegrityError: pass
                except DatabaseError as problem:
                    if not type(problem).__name__=="DataError": raise
                    unread(box)
                except Exception:
                    # One strange message must not hold up all others.
                    logging.getLogger(__name__).exception("A message could not be read")
                    unread(box)
            box.last=number
            Mailbox.objects.filter(pk=box.pk,last__lt=number).update(last=number)
    except (OSError,imaplib.IMAP4.error) as problem: raise plainly(box.imap_host,problem)
    finally: close(server)
    return taken

def tell_managers(project,text,once=timedelta(hours=12)):
    url=reverse("mailbox",args=[project.pk])
    if Notification.objects.filter(url=url,text=text,created__gt=timezone.now()-once).exists(): return
    people=Membership.objects.filter(space=project.space_id,role__in=("owner","admin"),user__is_active=True).values_list("user_id",flat=True)
    Notification.objects.bulk_create([Notification(user_id=pk,text=text[:300],url=url) for pk in people])

def unread(box): tell_managers(box.project,f"A message to {box.address} couldn't be read. It is still in the mailbox.")

def take(box,raw,whole):
    letter=letters.read(raw,whole)
    project=box.project
    if Mail.objects.filter(project=project,message_id=letter.id[:250]).exists(): return 0
    if letter.bounce:
        returned(project,raw)
        return 0
    if letter.automatic or letter.sender.casefold() in ("",box.address.casefold()): return 0
    try: validate_email(letter.sender)
    except ValidationError: return 0
    answered=Mail.objects.filter(project=project,message_id__in=letter.refs[:50]).order_by("-pk").first()
    task=answered.task if answered else None
    if not task:
        # In a mailbox that is shared with other mail, only what was sent to the help desk's own address counts.
        if box.username.casefold()!=box.address.casefold() and "@" in box.username and box.address.casefold() not in letter.recipients: return 0
        tag=re.search(rf"\[{re.escape(project.key)}-(\d{{1,18}})\]",letter.subject)
        task=project.task_set.filter(number=tag[1],customer_email__iexact=letter.sender).first() if tag else None
    return answer(box,letter,task,whole) if task else request(box,letter,whole)

def uploads(project,letter,whole):
    """The files that can be kept, and a sentence about those that can't."""
    from . import files
    left="They are still in the mailbox."
    kept=[ContentFile(data,name=name) for name,data in letter.files[:files.COUNT_LIMIT]]
    wrong="" if whole else f"This message is too large, so its files were left out. {left}"
    if len(letter.files)>len(kept): wrong=f"Only the first {len(kept)} of {len(letter.files)} files were kept. {left}"
    try: files.reserve(project,kept,customer=True)
    except files.FileProblem as problem: kept,wrong=[],f"Its files were left out: {problem} {left}"
    return kept,wrong

def clip(text): return text if len(text)<=TEXT_LIMIT else text[:TEXT_LIMIT-60].rstrip()+"\n\n(Shortened. The whole message is in the mailbox.)"

def request(box,letter,whole):
    from . import files
    from .desk import HOURLY_REQUESTS, team
    from .work import notify
    project,hour=box.project,timezone.now()-timedelta(hours=1)
    found,wrong=uploads(project,letter,whole)
    Project.objects.select_for_update().get(pk=project.pk)
    recent=project.task_set.filter(reporter=None,created__gt=hour)
    if recent.filter(customer_email__iexact=letter.sender).count()>=HOURLY_SENDER:
        tell_managers(project,f"{letter.sender} sent more than {HOURLY_SENDER} requests in an hour. The rest were left in the mailbox.")
        return 0
    if recent.count()>=HOURLY_REQUESTS: raise Later()
    title=re.sub(r"^((re|fwd?|aw|wg|sv|tr)\s*:\s*)+","",letter.subject,flags=re.I)[:200].strip() or "(No subject)"
    task=Task(project=project,title=title,description=clip(letter.text),customer=letter.name or letter.sender.split("@")[0][:120],customer_email=letter.sender)
    task.save()
    files.attach(found,task)
    Mail.objects.create(project=project,task=task,kind="in",message_id=letter.id[:250],sent=timezone.now())
    TaskEvent.objects.create(task=task,action="Sent by email")
    if wrong: Comment.objects.create(task=task,app="Email",body=wrong)
    queue(task,"received")
    notify(team(project),None,f"New request {task.label} {task.title}",task)
    return 1

def answer(box,letter,task,whole):
    from .desk import HOURLY_REPLIES, hear
    found,wrong=uploads(box.project,letter,whole)
    task=Task.objects.select_for_update(of=("self",)).select_related("project__space","assignee").get(pk=task.pk)
    if task.comments.filter(from_customer=True,created__gt=timezone.now()-timedelta(hours=1)).count()>=HOURLY_REPLIES:
        tell_managers(box.project,f"There were too many answers on {task.label} in an hour. The rest were left in the mailbox.")
        return 0
    text=letters.newest(letter.text)
    if not text and not found: text="(An empty email)"
    if letter.sender.casefold()!=task.customer_email.casefold(): text=f"From {letter.sender}:\n\n{text}"
    comment=hear(task,clip(text),found)
    Mail.objects.create(project=box.project,task=task,comment=comment,kind="in",message_id=letter.id[:250],sent=timezone.now())
    if wrong: Comment.objects.create(task=task,app="Email",body=wrong)
    return 1

def returned(project,raw):
    """A message from a mail system about one of ours. Only final failures count."""
    if re.search(rb"^Action:\s*(delayed|delivered|relayed|expanded)",raw,re.I|re.M): return
    ids=[m.decode("ascii","replace") for m in re.findall(rb"<md\.[\w-]{10,40}@[^<>\s]{1,200}>",raw)]
    mail=Mail.objects.filter(project=project,message_id__in=ids[:20],ended=False,sent__isnull=False).exclude(kind="in").select_related("task__project","task__assignee","comment").first()
    if mail: undelivered(mail,"It came back as undeliverable, so check the address.")

# Doing the work

def possible():
    """A preview of a hosted site may hold a copy of the live data. It must not write to real customers."""
    import os
    return not settings.HOSTED or os.getenv("VERCEL_ENV")=="production"

def due():
    now=timezone.now()
    return Mailbox.objects.filter(project__archived=None,project__space__archived=None).filter(Q(busy=None)|Q(busy__lt=now),Q(retry_at=None)|Q(retry_at__lte=now)).filter(
        Q(checked=None)|Q(checked__lt=now-EVERY)|Exists(waiting().filter(project=OuterRef("project"))))

def run(budget=20,most=3):
    """Send what waits and look for new mail, where that is due."""
    if not possible(): return
    until=time.monotonic()+budget
    from . import post
    post.work(until)
    for box in due().select_related("project__space").order_by(models.F("checked").asc(nulls_first=True))[:most]:
        if time.monotonic()>until: return
        work(box,until)

def work(box,until,look=False):
    """Returns the number of new messages, or None when another request is at it."""
    now=timezone.now()
    if not Mailbox.objects.filter(pk=box.pk).filter(Q(busy=None)|Q(busy__lt=now)).update(busy=now+timedelta(seconds=120)): return None
    box=Mailbox.objects.select_related("project__space").get(pk=box.pk)
    new=0
    try:
        if look or not box.checked or box.checked<now-EVERY:
            new=read_new(box,until)
            Mailbox.objects.filter(pk=box.pk).update(checked=timezone.now())
        # Last, so that a confirmation goes out in the same go.
        send_waiting(box,until)
    except Trouble as problem: failed(box,str(problem))
    else: Mailbox.objects.filter(pk=box.pk).update(problem="",failures=0,retry_at=None)
    finally: Mailbox.objects.filter(pk=box.pk).update(busy=None)
    return new

def failed(box,why):
    Mailbox.objects.filter(pk=box.pk).update(problem=why[:250],failures=min(box.failures+1,1000),retry_at=timezone.now()+WAITS[min(box.failures,len(WAITS)-1)])
    if box.failures==2: tell_managers(box.project,f"Email for {letters.line(box.project.name)} isn't working: {why}")
    for mail in Mail.objects.filter(project=box.project,sent=None,ended=False,created__lt=timezone.now()-GIVE_UP).exclude(kind="in").select_related("task__project","task__assignee","comment")[:BATCH]: undelivered(mail,why)

@csrf_exempt
@require_http_methods(["GET","POST"])
def run_now(request):
    """Open to anyone, because all it does is what is due anyway, and it says nothing."""
    run()
    return HttpResponse(status=204)

def pending(request):
    """Lets a page ask for /mail/run/ after it has loaded, so that nobody waits for a mail server."""
    # Always, or the page would show whether there is such an account.
    if request.path==reverse("password_sent"): return {"mail_due":possible()}
    if not (request.path.startswith("/help/") or getattr(request,"user",None) and request.user.is_authenticated) or not possible(): return {}
    from . import post
    return {"mail_due":due().exists() or post.due()}

# Setting it up

PROVIDERS={"gmail":("Gmail or Google Workspace","smtp.gmail.com","imap.gmail.com"),"icloud":("iCloud Mail","smtp.mail.me.com","imap.mail.me.com"),"yahoo":("Yahoo Mail","smtp.mail.yahoo.com","imap.mail.yahoo.com"),"fastmail":("Fastmail","smtp.fastmail.com","imap.fastmail.com"),"other":("Another provider",None,None)}
HOST=re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")

class ServerRules:
    """What every form for a mailbox shares: known providers, and care with a saved password."""
    KINDS=("smtp","imap")
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.before={k:getattr(self.instance,k) for k in self.fields if k in ("password","username","smtp_host","smtp_port","imap_host","imap_port")} if self.instance.pk else {}
        self.initial["password"]=""
        if self.initial.get("username")==self.initial.get("address"): self.initial["username"]=""
        for key,value in (("smtp_port",465),("imap_port",993),("folder","INBOX")): self.initial.setdefault(key,value)
        if self.before: self.fields["password"].help_text="Leave empty to keep the one you saved."
        for key in {"smtp_host","imap_host","username","address"}&set(self.fields): self.fields[key].widget.attrs.update(autocapitalize="none",spellcheck="false",autocomplete="off")
    def main(self): return [self[k] for k in self.MAIN]
    def more(self): return [self[k] for k in self.fields if k not in self.MAIN]
    @property
    def more_open(self): return self["provider"].value()=="other" or any(self.errors.get(k) for k in self.fields if k not in self.MAIN)
    def clean(self):
        data=super().clean()
        data["username"]=(data.get("username") or data.get("address") or "").strip()
        if not data["username"].isprintable(): self.add_error("username","Use letters, digits and signs only.")
        _,smtp,imap=PROVIDERS.get(data.get("provider"),PROVIDERS["other"])
        if smtp: data.update({k:v for k,v in {"smtp_host":smtp,"smtp_port":465,"imap_host":imap,"imap_port":993}.items() if k in self.fields})
        for kind in self.KINDS:
            if not data.get(kind+"_host"): self.add_error(kind+"_host","Your provider's help pages name this server.")
            elif not HOST.fullmatch(data[kind+"_host"]): self.add_error(kind+"_host","Type only the server's name, such as mail.example.com.")
            data[kind+"_port"]=data.get(kind+"_port") or (465 if kind=="smtp" else 993)
        # Google shows it in groups of four.
        password=data.get("password","").replace(" ","") if data.get("provider")=="gmail" else data.get("password","")
        same=self.before and all(self.before[k]==data.get(k) for k in self.before if k!="password")
        if password: data["password"]=seal(password)
        elif same: data["password"]=self.before["password"]
        # Otherwise someone could send the saved password to a server of their own.
        else: self.add_error("password","Type the password again, because the user name or server changed." if self.before else "Type the password.")
        return data

class MailboxForm(ServerRules,forms.ModelForm):
    provider=forms.ChoiceField(label="Where the mailbox is",choices=[(k,v[0]) for k,v in PROVIDERS.items()])
    password=forms.CharField(label="App password",max_length=500,required=False,strip=True,widget=forms.PasswordInput(attrs={"autocomplete":"new-password"}))
    username=forms.CharField(label="User name, if it isn't the address",max_length=254,required=False)
    smtp_host=forms.CharField(label="SMTP server",max_length=253,required=False)
    smtp_port=forms.IntegerField(label="SMTP port",min_value=1,max_value=65535,required=False)
    imap_host=forms.CharField(label="IMAP server",max_length=253,required=False)
    imap_port=forms.IntegerField(label="IMAP port",min_value=1,max_value=65535,required=False)
    folder=forms.CharField(label="Folder",max_length=100,required=False)
    MAIN=("address","provider","password","tell_solved")
    class Meta:
        model=Mailbox
        fields=["address","provider","password","username","folder","smtp_host","smtp_port","imap_host","imap_port","tell_solved"]
        labels={"address":"Address that customers write to","tell_solved":"Email customers when their request is resolved, and ask how it went"}
        help_texts={"address":"Best a mailbox of its own, because every new message in it becomes a request."}
    def clean_folder(self):
        folder=self.cleaned_data["folder"] or "INBOX"
        if not folder.isascii() or not folder.isprintable(): raise forms.ValidationError("Use a folder with plain letters in its name.")
        return folder

@login_required
def mailbox(request,pk):
    from .manage import manages
    from .views import projects
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk,kind="desk")
    if not manages(request.user,project.space_id): return HttpResponseForbidden()
    box=Mailbox.objects.filter(project=project).first()
    back=redirect("mailbox",pk=pk)
    ready=possible()
    if request.method=="POST":
        if project.read_only: return HttpResponseForbidden()
        if not ready:
            messages.error(request,"Email only works on the live site, not on a preview.")
            return back
        if "off" in request.POST:
            if box:
                Mail.objects.filter(project=project,sent=None,ended=False).exclude(kind="in").delete()
                box.delete()
            messages.success(request,"Email is off. Nothing in the mailbox was changed.")
            return back
    form=MailboxForm(request.POST or None,instance=box or Mailbox(project=project),initial=None if box else {"provider":"gmail","tell_solved":True})
    if request.method=="POST" and form.is_valid():
        new=form.save(commit=False)
        new.site=request.build_absolute_uri("/").rstrip("/")
        if not box or (new.username,new.imap_host)!=(form.before["username"],form.before["imap_host"]) or "folder" in form.changed_data: new.validity=new.last=0
        try: connect(new)
        except Trouble as problem: form.add_error(None,str(problem))
        else:
            new.problem,new.failures,new.retry_at,new.checked="",0,None,timezone.now()
            new.save()
            messages.success(request,f"Email is on. New messages to {new.address} become requests.")
            return back
    shown=Mailbox.objects.filter(project=project).first()
    return render(request,"mailbox.html",{"project":project,"box":shown,"form":form,"ready":ready,"waiting":Mail.objects.filter(project=project,sent=None,ended=False).exclude(kind="in").count(),"run_url":request.build_absolute_uri(reverse("mail_run"))})

@login_required
@require_http_methods(["POST"])
def check(request,pk):
    """Look now, for someone who is waiting for a message."""
    from .views import projects, writable
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk,kind="desk")
    if not writable(request.user,project): return HttpResponseForbidden()
    box=get_object_or_404(Mailbox,project=project)
    back=redirect("mailbox" if request.POST.get("back")=="mailbox" else "board",pk=pk)
    if not possible(): messages.error(request,"Email only works on the live site, not on a preview.")
    # A quick second press would only repeat what was just done.
    elif box.checked and not box.problem and box.checked>timezone.now()-timedelta(seconds=10): messages.success(request,"Checked a moment ago.")
    else:
        new=work(box,time.monotonic()+20,look=True)
        problem=Mailbox.objects.filter(pk=box.pk).values_list("problem",flat=True).first()
        if new is None: messages.success(request,"The mailbox is being checked right now.")
        elif problem: messages.error(request,problem)
        else: messages.success(request,f"{new} new message{'' if new==1 else 's'}." if new else "No new messages.")
    return back
