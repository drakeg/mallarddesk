"""One work item or request: its page, quick changes, comments, links and notifications."""
import re
from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Prefetch
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from . import custom, files
from .markup import pages_naming_task, render as markdown
from .models import Attachment, Comment, KnowledgePage, Membership, Notification, Project, Task, TaskEvent, TaskLink, default_targets
from .views import StatusField, edit, misplaced, people, projects, writable

MENTION=re.compile(r"(?<![\w@./])@([\w.@+-]+)")
COMMENT_LIMIT=20000

def notify(users,actor,text,item):
    """Tell people about a task or page. Never the one who did it, nor anyone who can't open it."""
    page=isinstance(item,KnowledgePage)
    url=reverse("knowledge_page" if page else "edit",args=[item.project_id,item.pk])
    ids={u.pk for u in users if u and u!=actor}
    members=Membership.objects.filter(space=item.project.space_id,user__in=ids,user__is_active=True).values_list("user_id",flat=True)
    Notification.objects.bulk_create([Notification(user_id=pk,text=text[:300],url=url) for pk in members])

def mentioned(text,project):
    names={n.rstrip(".") for n in MENTION.findall(text)}
    return list(people(project).filter(username__in=names)) if names else []

def spread_word(item,actor,who,body):
    """Tell people about a new comment: those it names, and those who take part."""
    task=None if isinstance(item,KnowledgePage) else item
    about=f"{who} commented on {task.label+' '+task.title if task else item.title}"
    named=mentioned(body,item.project)
    others=get_user_model().objects.filter(pk__in=item.comments.exclude(author=None).values("author"))
    notify(named,actor,about.replace("commented on","mentioned you on",1),item)
    notify((set(others)|({task.assignee,task.reporter} if task else set()))-set(named),actor,about,item)

def log(task,actor,action): TaskEvent.objects.create(task=task,actor=actor,action=action[:200])

def inserts(request,task):
    """What an agent can put in a reply with one choice: saved replies, filled in, and links to help articles."""
    project,blanks=task.project,{"{name}":task.customer or "there","{number}":task.label,"{title}":task.title}
    fill=lambda text:re.sub("|".join(map(re.escape,blanks)),lambda m:blanks[m[0]],text)
    return {"replies":[(r.title,fill(r.body)) for r in project.replies.all()],
        "articles":[(p.title,f"{p.title}\n{request.build_absolute_uri(reverse('help_article',args=[project.portal,p.pk]))}") for p in project.pages.filter(public=True,archived__isnull=True).order_by("title").only("pk","title")] if project.portal else []}

def own_widget(field,value):
    """One of the project's own fields for the side panel, where a change saves itself."""
    made=custom.form_field(field,now=value)
    return made.widget.render(field.key,made.prepare_value(custom.to_form(field,value)),{"id":f"own-{field.key}","data-submit":True})

@login_required
def detail(request,pk,task_id):
    if request.method=="POST": return edit(request,pk,task_id)
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    task=get_object_or_404(project.task_set.select_related("parent__project","assignee","reporter","sprint"),pk=task_id)
    write=writable(request.user,project)
    linked=list(task.pages.filter(archived__isnull=True).order_by("title","pk"))
    children=list(task.children.select_related("assignee","project").prefetch_related("project__columns").order_by("position","pk"))
    links=[(l.pk,l.get_kind_display(),l.target) for l in task.links_out.select_related("target__project")]+[(l.pk,{"blocks":"is blocked by","relates":"relates to","duplicates":"is duplicated by"}[l.kind],l.source) for l in task.links_in.select_related("source__project")]
    kept=Prefetch("files",Attachment.objects.defer("data").order_by("pk"))
    return render(request,"task.html",{"project":project,"task":task,"write":write,"description":markdown(task.description,project),
        "children":children,"children_done":sum(c.status=="done" for c in children),"links":links,"link_kinds":TaskLink.KINDS,
        "comments":[(c,markdown(c.body,project)) for c in task.comments.select_related("author").prefetch_related(kept,"mails")],"files":task.files.filter(comment=None).defer("data"),
        "own_fields":[(f,custom.in_words(f,v),own_widget(f,v)) for f,v in custom.rows(task)],
        "typed":request.session.pop("unsent",{}).get(str(task.pk),"") if write and "unsent" in request.session else "","inserts":inserts(request,task) if write and project.desk else {},"people":people(project) if write else [],
        "parents":project.task_set.filter(type="epic").exclude(pk=task.pk).order_by("title") if task.type not in ("epic","subtask") else [],
        "sprints":project.sprints.exclude(state="closed").order_by("starts"),"linked_pages":linked,"mentions":[p for p in pages_naming_task(task) if p not in linked],
        "other_pages":project.pages.filter(archived__isnull=True).exclude(tasks=task).order_by("title","pk").only("pk","title") if write else [],
        "track_url":request.build_absolute_uri(reverse("help_track",args=[task.track])) if task.track and write else "",
        "mailbox":project.desk and hasattr(project,"mailbox"),"manages":Membership.objects.filter(user=request.user,space=project.space_id,role__in=("owner","admin")).exists()})

class FieldsForm(StatusField,custom.OwnFields,forms.ModelForm):
    """The side panel. Each change sends only its own field."""
    class Meta:
        model=Task
        fields=["status","priority","assignee","parent","sprint","points","due"]

@login_required
@require_POST
def fields(request,pk,task_id):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    with transaction.atomic():
        task=get_object_or_404(project.task_set.select_for_update(of=("self",)),pk=task_id)
        before={"assignee":task.assignee_id,"priority":task.priority}
        form=FieldsForm(request.POST,instance=task)
        form.offer_columns(project,task)
        form.add_own(project,task)
        for name in list(form.fields):
            if name not in request.POST: del form.fields[name]
        for name,choices in (("assignee",people(project)),("parent",project.task_set.exclude(pk=task.pk)),("sprint",project.sprints.exclude(state="closed"))):
            if name in form.fields: form.fields[name].queryset=choices
        problem="" if form.is_valid() else next(iter(form.errors.values()))[0]
        if not problem and "parent" in form.fields: problem=misplaced(task,task.type,form.cleaned_data["parent"])
        if not problem and "sprint" in form.fields and (task.type in ("epic","subtask") or project.desk): problem="Only stories, tasks and bugs go in a sprint."
        if problem: messages.error(request,problem)
        elif form.has_changed():
            if task.project.desk and task.priority!=before["priority"]:
                targets=project.targets or default_targets()
                for name,i in (("respond_due",0),("resolve_due",1)):
                    if getattr(task,name): setattr(task,name,getattr(task,name)+timezone.timedelta(hours=targets[task.priority][i]-targets[before["priority"]][i]))
            form.keep_own()
            task.save()
            own={f.key:f for f in form.own}
            if "sprint" in form.changed_data: task.children.update(sprint=task.sprint)
            for name in form.changed_data:
                value=(custom.in_words(own[name],task.custom.get(name)) or None) if name in own else task.get_status_display() if name=="status" else task.get_priority_display() if name=="priority" else getattr(task,name)
                log(task,request.user,f"{form.fields[name].label} is now {value.title if name=='parent' and value else 'empty' if value is None else value}")
            if task.assignee_id!=before["assignee"]: notify([task.assignee],request.user,f"{request.user} assigned you {task.label} {task.title}",task)
    return redirect("edit",pk=pk,task_id=task_id)

@login_required
@require_POST
def comment(request,pk):
    """Add a comment to a task, a request or a page."""
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    number=lambda key:int(request.POST[key]) if request.POST.get(key,"").isdecimal() and len(request.POST[key])<19 else 0
    body=request.POST.get("body","").strip()
    page=get_object_or_404(project.pages.select_related("project"),pk=number("page"),archived__isnull=True) if "page" in request.POST else None
    uploads=[] if page else request.FILES.getlist("files")
    try: return add_comment(request,project,page,number("task"),body,uploads)
    except files.FileProblem as problem:
        messages.error(request,str(problem))
        # The words come back in the box.
        request.session["unsent"]={str(number("task")):body[:COMMENT_LIMIT]}
        return redirect(reverse("edit",args=[pk,number("task")])+"#comments")

def add_comment(request,project,page,task_id,body,uploads):
    pk=project.pk
    with transaction.atomic():
        files.reserve(project,uploads)
        task=None if page else get_object_or_404(project.task_set.select_for_update(of=("self",)),pk=task_id)
        item=page or task
        back=redirect(reverse("knowledge_page" if page else "edit",args=[pk,item.pk])+"#comments")
        if not (body or uploads) or len(body)>COMMENT_LIMIT:
            messages.error(request,"Write something first." if len(body)<=COMMENT_LIMIT else "That comment is longer than 20,000 characters.")
            return back
        send=request.POST.get("send") if task and project.desk else None
        made=Comment.objects.create(task=task,page=page,author=request.user,body=body,public=send in ("reply","wait"))
        if uploads: files.attach(uploads,task,made,request.user)
        if send in ("reply","wait"):
            now=timezone.now()
            task.responded=task.responded or now
            if send=="wait": task.waiting=task.waiting or now
            if task.status=="backlog": task.status="todo"
            task.save()
        spread_word(item,request.user,str(request.user),body)
    return back

@login_required
@require_POST
def comment_delete(request,pk,comment_id):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    item=Comment.objects.filter(pk=comment_id,task__project=project).first() or get_object_or_404(Comment,pk=comment_id,page__project=project)
    manages=Membership.objects.filter(user=request.user,space=project.space_id,role__in=("owner","admin")).exists()
    # What the customer has seen or written stays.
    if not writable(request.user,project) or item.public or not (manages or item.author_id==request.user.pk): return HttpResponseForbidden()
    item.delete()
    return redirect(reverse("knowledge_page" if item.page_id else "edit",args=[pk,item.page_id or item.task_id])+"#comments")

def blocks(start,end):
    """Whether start already blocks end, directly or through others."""
    seen,waiting=set(),[start.pk]
    while waiting:
        found=set(TaskLink.objects.filter(kind="blocks",source__in=waiting).values_list("target_id",flat=True))-seen
        if end.pk in found: return True
        seen|=found
        waiting=list(found)
    return False

@login_required
@require_POST
def link(request,pk,task_id):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    task=get_object_or_404(project.task_set,pk=task_id)
    back=redirect("edit",pk=pk,task_id=task_id)
    if request.POST.get("remove","").isdecimal():
        (task.links_out.filter(pk=request.POST["remove"]) or task.links_in.filter(pk=request.POST["remove"])).delete()
        return back
    key,_,number=request.POST.get("other","").strip().upper().removeprefix("#").rpartition("-")
    other=Task.objects.filter(project__space=project.space_id,project__key=key or project.key,number=number).select_related("project").first() if number.isdecimal() and len(number)<19 else None
    kind=request.POST.get("kind")
    source,target=(other,task) if kind=="blocked" else (task,other)
    kind="blocks" if kind=="blocked" else kind
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=pk)
        if not other or other==task: messages.error(request,f"Type the number of another item, such as {project.key}-12.")
        elif kind not in dict(TaskLink.KINDS): messages.error(request,"Choose how they are linked.")
        elif kind=="blocks" and blocks(target,source): messages.error(request,f"{target.label} already blocks {source.label}, so that would go round in a circle.")
        else:
            _,new=TaskLink.objects.get_or_create(source=source,target=target,kind=kind)
            if new: log(task,request.user,f"Linked to {other.label}")
    return back

@login_required
@require_POST
def quick(request,pk):
    """Create an item from its title alone, in the backlog, a sprint or another item."""
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    choice=lambda key,items:get_object_or_404(items,pk=request.POST[key]) if request.POST.get(key,"").isdecimal() and len(request.POST[key])<19 else None
    title,kind=request.POST.get("title","").strip(),request.POST.get("type","task")
    parent,sprint=choice("parent",project.task_set),choice("sprint",project.sprints.exclude(state="closed"))
    problem="Type a title of up to 200 characters." if not 0<len(title)<=200 else "Choose a type." if kind not in dict(Task.TYPES[:-1]) else misplaced(Task(project=project),kind,parent)
    if problem: messages.error(request,problem)
    else:
        with transaction.atomic():
            task=Task.objects.create(project=project,title=title,type=kind,parent=parent,sprint=parent.sprint if kind=="subtask" else None if kind=="epic" else sprint,reporter=request.user)
            log(task,request.user,"Created")
    return redirect("edit",pk=pk,task_id=parent.pk) if parent else redirect("planning",pk=pk)

@login_required
def notifications(request):
    if request.method=="POST":
        request.user.notifications.filter(read=False).update(read=True)
        return redirect("notifications")
    return render(request,"notifications.html",{"items":request.user.notifications.order_by("-pk")[:60]})

@login_required
def notification(request,item_id):
    item=get_object_or_404(request.user.notifications,pk=item_id)
    Notification.objects.filter(pk=item.pk).update(read=True)
    return redirect(item.url)
