"""A workspace as one file, and a new workspace from such a file.

The file is gzip over lines of JSON: a header, a line for each row, and an end. Files travel in parts. A hosted site may
only answer and accept a few megabytes at a time, so the browser fetches and sends the lines in pieces; the commands
`backup` and `restore` use the same functions.

Left out on purpose: passwords, access tokens, webhooks, mailboxes, invitations, notifications and unpublished drafts.
"""
import base64
import binascii
import hashlib
import json
import re
import secrets
from datetime import timedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, models, transaction
from django.db.models import Q
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods
from . import files
from .ecosystem import ExternalReference
from .models import Attachment, Column, Comment, CustomField, KnowledgePage, KnowledgeRevision, Membership, Project, SavedFilter, SavedReply, Space, Sprint, Task, TaskEvent, TaskLink, default_targets

VERSION=1
PIECE=2_500_000
PART=750_000
ROWS=200
TEXTS=200

class Restore(models.Model):
    """A restore that is under way. Its workspace has no members until the end, so nobody sees half of one."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    space = models.ForeignKey(Space,on_delete=models.CASCADE)
    # How many pieces have arrived, so that one sent twice counts once.
    pieces = models.PositiveIntegerField(default=0)
    # Old IDs and the new ones, people, and how far the links have been put right.
    state = models.JSONField(default=dict)
    created = models.DateTimeField(auto_now_add=True)

class Damaged(Exception):
    """Says in a sentence why the file can't be restored."""

PageTask=KnowledgePage.tasks.through
# What each kind of line holds: the model, the way to its workspace, its fields, and what it points to as {field: kind}.
# The order matters: a line may only point to kinds above it. Those marked with ! can't do without what they point to.
KINDS={
    "project":(Project,"space",["name","archived","kind","key","counter","portal","targets"],{}),
    "column":(Column,"project__space",["name","category","position","limit"],{"project":"project!"}),
    "field":(CustomField,"project__space",["name","kind","options","position","ask"],{"project":"project!"}),
    "sprint":(Sprint,"project__space",["name","goal","starts","ends","state","started","closed","committed","record"],{"project":"project!"}),
    "task":(Task,"project__space",["title","description","status","priority","due","labels","sprinted","position","updated","number","type","points","created","completed","customer","customer_email","track","waiting","respond_due","resolve_due","responded","rating","rating_note","rated","custom"],{"project":"project!","column":"column","sprint":"sprint","assignee":"person","reporter":"person"}),
    "part":(Task,"project__space",[],{"parent":"task!"}),
    "event":(TaskEvent,"task__project__space",["action","created"],{"task":"task!","actor":"person"}),
    "link":(TaskLink,"source__project__space",["kind"],{"source":"task!","target":"task!"}),
    "reference":(ExternalReference,"task__project__space",["provider","external_id","external_url"],{"task":"task!"}),
    "page":(KnowledgePage,"project__space",["title","body","updated","version","archived","template","public"],{"project":"project!"}),
    "under":(KnowledgePage,"project__space",[],{"parent":"page!"}),
    "revision":(KnowledgeRevision,"page__project__space",["version","title","body","author","note","created"],{"page":"page!"}),
    "about":(PageTask,"knowledgepage__project__space",[],{"knowledgepage":"page!","task":"task!"}),
    "comment":(Comment,None,["body","public","from_customer","app","external_id","created"],{"task":"task","page":"page","author":"person"}),
    "file":(Attachment,"project__space",["name","size","created"],{"project":"project!","task":"task","comment":"comment","page":"page","author":"person"}),
    "reply":(SavedReply,"project__space",["title","body"],{"project":"project!"}),
    "filter":(SavedFilter,"project__space",["name","query","shared"],{"project":"project!","user":"person!"}),
}
ORDER=["person",*KINDS]

def rows_of(kind,space):
    model,way,_,_=KINDS[kind]
    if kind=="comment": return model.objects.filter(Q(task__project__space=space)|Q(page__project__space=space))
    found=model.objects.filter(**{way:space})
    # Parents come after all tasks and pages, because one may have been made later than its child.
    if kind in ("part","under"): return found.filter(parent__isnull=False)
    # A file of a page that was never published belongs to somebody's draft.
    if kind=="file": return found.exclude(task=None,page=None).defer("data")
    return found

# Writing

def sign(user):
    """Lets another site tell whether an account is the same person's, without handing out the address."""
    return hashlib.sha256(f"{user.username}\n{user.email.lower()}".encode()).hexdigest() if user.email else ""

def people_of(space):
    """Members, and those who left but whose name is on something."""
    said=Q(pk__in=Membership.objects.filter(space=space).values("user"))
    for kind,(_,_,_,links) in KINDS.items():
        for field,target in links.items():
            if target.startswith("person"): said|=Q(pk__in=rows_of(kind,space).exclude(**{field:None}).values(field))
    return get_user_model().objects.filter(said)

def line(**row): return json.dumps(row,default=lambda v:v.isoformat(),separators=(",",":"))+"\n"

def lines(space,stage,after):
    """Lines of one kind with the place to go on from after each, as (line, last ID, part of a file)."""
    kind,(after,part)=ORDER[stage],after
    if kind=="person":
        roles=dict(Membership.objects.filter(space=space).values_list("user_id","role"))
        for user in people_of(space).filter(pk__gt=after).order_by("pk")[:ROWS]:
            yield line(t="person",id=user.pk,username=user.username,name=user.get_full_name(),role=roles.get(user.pk),check=sign(user)),user.pk,0
        return
    _,_,fields,links=KINDS[kind]
    query=rows_of(kind,space).order_by("pk")
    if part:
        # In the middle of a file: its own line has already been written.
        data=bytes(Attachment.objects.filter(pk=after,project__space=space).values_list("data",flat=True).first() or b"")
        yield from parts(after,data,part-1)
    for row in query.filter(pk__gt=after)[:ROWS]:
        made=line(t=kind,id=row.pk,**{f:getattr(row,f) for f in fields},**{f:getattr(row,f+"_id") for f in links})
        if kind!="file": yield made,row.pk,0; continue
        data=bytes(Attachment.objects.values_list("data",flat=True).get(pk=row.pk))
        yield made,row.pk,1
        yield from parts(row.pk,data,0)

def parts(number,data,first):
    count=(len(data)+PART-1)//PART
    for i in range(first,count): yield line(t="data",file=number,data=base64.b64encode(data[i*PART:(i+1)*PART]).decode()),number,i+2 if i+1<count else 0

def piece(space,start="",limit=PIECE):
    """The lines from this place on, and the next place, or "" at the end."""
    out,size=[],0
    if start: stage,after,part=(int(n) for n in start.split("."))
    else:
        stage,after,part=0,0,0
        out.append(line(mallarddesk="backup",version=VERSION,name=space.name,made=timezone.now()))
    while stage<len(ORDER):
        found=False
        for text,after,part in lines(space,stage,(after,part)):
            found=True
            out.append(text)
            size+=len(text)
            if size>=limit: return "".join(out),f"{stage}.{after}.{part}"
        if not found: stage,after,part=stage+1,0,0
    return "".join(out)+line(t="end"),""

def whole(space):
    """All pieces, one after the other."""
    start=None
    while start!="":
        text,start=piece(space,start or "")
        yield text

def file_name(space): return f"{re.sub(r'[^a-z0-9]+','-',space.name.lower()).strip('-')[:60] or 'workspace'}-{timezone.localdate()}.jsonl.gz"

@login_required
@require_GET
def download(request,pk):
    """One piece. backup.js asks for them in turn and makes the file."""
    from .views import space_membership
    membership=space_membership(request,pk)
    if membership.role not in ("owner","admin"): return HttpResponseForbidden()
    start=request.GET.get("from","")
    if start and (not re.fullmatch(r"\d{1,2}\.\d{1,18}\.\d{1,4}",start) or int(start.split(".")[0])>=len(ORDER)): return HttpResponse(status=400)
    text,following=piece(membership.space,start)
    answer=HttpResponse(text,content_type="application/x-ndjson")
    answer["X-Next"]=following
    answer["Cache-Control"]="no-store"
    return answer

# Reading

def begin(user,head):
    if not isinstance(head,dict) or head.get("mallarddesk")!="backup": raise Damaged("That isn't a MallardDesk backup.")
    if head.get("version")!=VERSION: raise Damaged("This backup was made by a newer release. Update this site first.")
    # What was broken off earlier leaves nothing behind.
    Space.objects.filter(pk__in=Restore.objects.filter(user=user,created__lt=timezone.now()-timedelta(days=1)).values("space")).delete()
    name=head.get("name")
    space=Space.objects.create(name=(name.strip()[:120] if isinstance(name,str) else "") or "Restored workspace")
    return Restore.objects.create(user=user,space=space,state={"ids":{},"people":{},"names":{},"roles":{},"missing":[],"end":False,"text":[0,0]})

def put(job,rows):
    """Add the rows of one piece."""
    at=0
    while at<len(rows):
        kind=rows[at].get("t") if isinstance(rows[at],dict) else None
        group=[]
        while at<len(rows) and isinstance(rows[at],dict) and rows[at].get("t")==kind and len(group)<500:
            group.append(rows[at])
            at+=1
        if not group or job.state["end"]: raise Damaged("This backup is damaged: it holds something that doesn't belong there.")
        if kind=="person": meet(job,group)
        elif kind=="data":
            for row in group: append(job,row)
        elif kind=="end": job.state["end"]=True
        elif kind in KINDS: add(job,kind,group)
        else: raise Damaged("This backup is damaged: it holds something that doesn't belong there.")

def meet(job,rows):
    """Match people with accounts here. Only the same user name with the same email address counts."""
    known={u.username:u for u in get_user_model().objects.filter(username__in=[str(r["username"]) for r in rows],is_active=True)}
    for row in rows:
        old,name=str(int(row["id"])),str(row["username"])[:150]
        user=known.get(name)
        job.state["names"][old]=name
        if user and row.get("check") and sign(user)==row["check"]:
            job.state["people"][old]=user.pk
            if row.get("role") in ("owner","admin","member","viewer"): job.state["roles"][str(user.pk)]=row["role"]
        elif row.get("role"): job.state["missing"].append(name)

def target(job,kind,old):
    if old is None: return None
    return (job.state["people"] if kind=="person" else job.state["ids"].get(kind,{})).get(str(old))

def add(job,kind,rows):
    model,_,fields,links=KINDS[kind]
    ids=job.state["ids"].setdefault(kind,{})
    made,old=[],[]
    for row in rows:
        values,lost={},False
        for field,wanted in links.items():
            new=target(job,wanted.rstrip("!"),row.get(field))
            # What was deleted while the backup was being made.
            if new is None and wanted.endswith("!"): lost=True
            values[field+"_id"]=new
        if kind in ("part","under"):
            own=target(job,links["parent"].rstrip("!"),row["id"])
            if own and not lost and own!=values["parent_id"]: model.objects.filter(pk=own,project__space=job.space_id).update(parent=values["parent_id"])
            continue
        if lost: continue
        for field in fields:
            value=row.get(field)
            values[field]=None if value is None and model._meta.get_field(field).null else model._meta.get_field(field).clean(value,None) if value not in ("",[],{}) else value
        item=model(**values)
        if not fit(job,kind,item,row): continue
        made.append(item)
        old.append(row["id"] if kind!="about" else 0)
    if not made: return
    # These columns set themselves to now when a row is added. The true moment goes in right after.
    moments=[f for f in fields if getattr(model._meta.get_field(f),"auto_now",False) or getattr(model._meta.get_field(f),"auto_now_add",False)]
    true=[{f:getattr(item,f) for f in moments} for item in made]
    model.objects.bulk_create(made)
    if moments:
        for item,values in zip(made,true):
            for f,value in values.items(): setattr(item,f,value)
        model.objects.bulk_update(made,moments,batch_size=200)
    if kind!="about": ids.update({str(int(o)):item.pk for o,item in zip(old,made)})

def fit(job,kind,item,row):
    """What one kind needs besides its fields. Returns False to leave the row out."""
    someone=lambda field:job.state["names"].get(str(row.get(field)),"") if row.get(field) is not None and getattr(item,field+"_id") is None else ""
    if kind=="project":
        item.space=job.space
        if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}",item.key): raise Damaged("This backup is damaged: a project has no usable key.")
        # Links that customers have keep working, unless the original is still on this site.
        if item.portal and (not re.fullmatch(r"[\w-]{6,40}",item.portal) or Project.objects.filter(portal=item.portal).exists()): item.portal=secrets.token_urlsafe(24)
        hours=item.targets
        if not (isinstance(hours,dict) and set(hours)==set(default_targets()) and all(isinstance(h,list) and len(h)==2 and all(type(n) in (int,float) and 0<=n<100000 for n in h) for h in hours.values())): item.targets=default_targets()
    elif kind=="field":
        if not isinstance(item.options,list) or not all(isinstance(o,str) for o in item.options): item.options=[]
    elif kind=="task":
        fields=job.state["ids"].get("field",{})
        item.custom={"f"+str(fields[k[1:]]):v for k,v in (item.custom or {}).items() if k[1:] in fields}
        if item.track and (not re.fullmatch(r"[\w-]{20,43}",item.track) or Task.objects.filter(track=item.track).exists()): item.track=secrets.token_urlsafe(32)
    elif kind=="event":
        if someone("actor"): item.action=f"{someone('actor')}: {item.action}"[:200]
    elif kind=="comment":
        if someone("author") and not item.app: item.app=someone("author")[:100]
        return (item.task_id is None)!=(item.page_id is None)
    elif kind=="file":
        if item.task_id is None and item.page_id is None: return False
        # Its size and type are taken from what really arrives.
        item.size,item.data,item.name=0,b"",files.clean_name(item)
    elif kind=="filter":
        # Filters name people, epics and own fields by number.
        def swap(match):
            key,number=match[1],match[2]
            new=target(job,{"epic":"task","assignee":"person"}.get(key,""),number)
            return f"{key}={new or ''}"
        query=re.sub(r"(?<![\w])(epic|assignee)=(\d+)",swap,item.query)
        fields=job.state["ids"].get("field",{})
        item.query=re.sub(r"(?<![\w])f(\d+)=",lambda m:f"f{fields.get(m[1],0)}=",query)[:600]
    return True

def append(job,row):
    number=target(job,"file",row["file"])
    if number is None: return
    item=Attachment.objects.get(pk=number,project__space=job.space_id)
    data=bytes(item.data)+base64.b64decode(row["data"],validate=True)
    if len(data)>files.FILE_LIMIT: raise Damaged("This backup is damaged: one of its files is larger than 4 MB.")
    item.data,item.size,item.kind=data,len(data),files.image_type(data)
    item.save(update_fields=["data","size","kind"])

def receive(job,number,text):
    """One piece of lines. A piece that was already added is skipped."""
    with transaction.atomic():
        job=Restore.objects.select_for_update().select_related("space").get(pk=job.pk)
        if number<job.pieces: return job
        if number>job.pieces: raise Damaged("A part of the backup went missing on the way. Start again.")
        try: put(job,[json.loads(row) for row in text.split("\n") if row.strip()])
        except ValidationError: raise Damaged("This backup is damaged: a value in it isn't valid.")
        except (ValueError,TypeError,KeyError,AttributeError,binascii.Error,IntegrityError,DataError): raise Damaged("This backup is damaged and can't be read.")
        job.pieces+=1
        job.save()
    return job

# Links inside texts lead to the old numbers. Addresses on another site stay as they are.
PLACE=re.compile(r"(?<![\w.:-])/projects/(\d{1,18})/(?:(knowledge/files|knowledge|tasks)/(\d{1,18})/)?")

def relink(job,text):
    def swap(match):
        project=target(job,"project",match[1])
        if not project: return match[0]
        if not match[2]: return f"/projects/{project}/"
        new=target(job,{"knowledge/files":"file","knowledge":"page","tasks":"task"}[match[2]],match[3])
        return f"/projects/{project}/{match[2]}/{new}/" if new else match[0]
    return PLACE.sub(swap,text)

def finish(job):
    """Put links right, some at a time, then open the workspace. Returns False while there is more to do."""
    with transaction.atomic():
        job=Restore.objects.select_for_update().select_related("space","user").get(pk=job.pk)
        if not job.state["end"]: raise Damaged("This backup is incomplete: its end is missing.")
        stage,after=job.state["text"]
        kinds=[("task","description"),("page","body"),("revision","body"),("comment","body")]
        if stage<len(kinds):
            kind,field=kinds[stage]
            found=list(rows_of(kind,job.space).filter(pk__gt=after,**{field+"__contains":"/projects/"}).order_by("pk").only("pk",field)[:TEXTS])
            for row in found:
                new=relink(job,getattr(row,field))
                if new!=getattr(row,field): type(row).objects.filter(pk=row.pk).update(**{field:new})
            job.state["text"]=[stage,found[-1].pk] if len(found)==TEXTS else [stage+1,0]
            job.save(update_fields=["state"])
            return False
        people={int(pk):role for pk,role in job.state["roles"].items()}|{job.user_id:"owner"}
        Membership.objects.bulk_create([Membership(space=job.space,user_id=pk,role=role) for pk,role in people.items()])
        job.delete()
    return True

def give_up(job): Space.objects.filter(pk=job.space_id).delete()

@login_required
@require_http_methods(["GET","POST"])
def restore(request):
    """Only for the site's administrators: a backup says who wrote what, and whoever restores one is taken at their word."""
    if not request.user.is_superuser: return HttpResponseForbidden()
    if request.method=="GET": return render(request,"restore.html")
    number=lambda key:int(request.POST[key]) if re.fullmatch(r"\d{1,18}",request.POST.get(key,"")) else 0
    job=None
    try:
        if "job" in request.POST:
            job=Restore.objects.filter(pk=number("job"),user=request.user).select_related("space").first()
            if not job: raise Damaged("This restore has ended. Start again.")
            if "stop" in request.POST:
                give_up(job)
                return JsonResponse({"stopped":True})
        if "finish" in request.POST and job:
            missing,space=job.state["missing"],job.space
            done=finish(job)
            return JsonResponse({"done":done,**({"url":reverse("space",args=[space.pk]),"name":space.name,"missing":missing} if done else {})})
        upload=request.FILES.get("part")
        text=upload.read().decode("utf-8") if upload else ""
        if not job:
            head,_,text=text.partition("\n")
            try: head=json.loads(head)
            except ValueError: head=None
            job=begin(request.user,head)
        job=receive(job,number("number"),text)
        return JsonResponse({"job":job.pk,"pieces":job.pieces})
    except (Damaged,UnicodeDecodeError) as problem:
        if job: give_up(job)
        return JsonResponse({"error":str(problem) if isinstance(problem,Damaged) else "That isn't a MallardDesk backup."},status=400)
