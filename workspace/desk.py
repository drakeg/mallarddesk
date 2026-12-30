"""Help desk: queues for the team, and a form and a private page for customers without an account."""
import secrets
from datetime import timedelta
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from .models import Comment, Project, Task, TaskEvent
from .views import projects, writable

# Per help desk and hour, so a flood of made-up requests stays small.
HOURLY_REQUESTS=40
HOURLY_REPLIES=30

def is_late():
    now=timezone.now()
    return Q(responded__isnull=True,respond_due__lt=now)|Q(waiting__isnull=True,resolve_due__lt=now)

def queue(request,project):
    everything=project.task_set.select_related("assignee","project")
    unsolved=everything.exclude(status="done")
    queues=[("open","All open",unsolved),("mine","Mine",unsolved.filter(assignee=request.user)),("unassigned","Unassigned",unsolved.filter(assignee=None)),
        ("late","Late",unsolved.filter(is_late())),("waiting","Waiting for customer",unsolved.filter(waiting__isnull=False)),("resolved","Resolved",everything.filter(status="done"))]
    chosen=request.GET.get("queue") if request.GET.get("queue") in [k for k,_,_ in queues] else "open"
    items=next(found for key,_,found in queues if key==chosen)
    q=request.GET.get("q","").strip()
    if q: items=items.filter(Q(title__icontains=q)|Q(description__icontains=q)|Q(customer__icontains=q)|Q(customer_email__icontains=q)|Q(comments__body__icontains=q)).distinct()
    return render(request,"desk.html",{"project":project,"write":writable(request.user,project),"queues":[(k,name,found.count()) for k,name,found in queues],"chosen":chosen,"query":q,
        "items":items.order_by("-completed" if chosen=="resolved" else "resolve_due","pk")[:200]})

class TargetsForm(forms.Form):
    """Hours until a first reply and a solution are due."""
    def __init__(self,*args,project,**kwargs):
        super().__init__(*args,**kwargs)
        for level,name in (("high","High"),("normal","Normal"),("low","Low")):
            for i,what in enumerate(("first reply","solution")):
                self.fields[f"{level}_{i}"]=forms.IntegerField(label=f"{name} priority: {what}",min_value=1,max_value=2000,initial=(project.targets or {}).get(level,[4,24])[i])
    def targets(self): return {level:[self.cleaned_data[f"{level}_0"],self.cleaned_data[f"{level}_1"]] for level in ("high","normal","low")}

@login_required
@require_POST
def settings(request,pk):
    from .manage import manages
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk,kind="desk")
    if not manages(request.user,project.space_id) or project.read_only: return HttpResponseForbidden()
    if "portal" in request.POST:
        project.portal="" if request.POST["portal"]=="off" else secrets.token_urlsafe(9)
        project.save(update_fields=["portal"])
        messages.success(request,"The request form is on." if project.portal else "The request form is off. Its old link no longer works.")
        return redirect("project_settings",pk=pk)
    form=TargetsForm(request.POST,project=project)
    if form.is_valid():
        project.targets=form.targets()
        project.save(update_fields=["targets"])
        messages.success(request,"Saved. New requests use these times.")
    else: messages.error(request,"Use whole hours from 1 to 2000.")
    return redirect("project_settings",pk=pk)

class RequestForm(forms.Form):
    customer=forms.CharField(label="Your name",max_length=120)
    customer_email=forms.EmailField(label="Your email")
    title=forms.CharField(label="What do you need help with?",max_length=200)
    description=forms.CharField(label="Details",max_length=20000,widget=forms.Textarea(attrs={"rows":7}))
    priority=forms.ChoiceField(label="How urgent is it?",choices=[("normal","I can keep working"),("high","I can't work"),("low","It can wait")])
    # People don't see this field, but programs that fill in every field do.
    website=forms.CharField(required=False)

def team(project):
    return list(get_user_model().objects.filter(membership__space=project.space_id,membership__role__in=("owner","admin","member"),is_active=True))

@never_cache
def portal(request,code):
    project=Project.objects.select_related("space").filter(kind="desk",portal=code).exclude(portal="").first()
    if not project or project.read_only: raise Http404()
    form=RequestForm(request.POST or None)
    if request.method=="POST" and form.is_valid():
        data=form.cleaned_data
        if data.pop("website"): return render(request,"help_form.html",{"desk":project,"sent":True})
        from .work import notify
        with transaction.atomic():
            Project.objects.select_for_update().get(pk=project.pk)
            if project.task_set.filter(reporter=None,created__gt=timezone.now()-timedelta(hours=1)).count()>=HOURLY_REQUESTS:
                form.add_error(None,"There are too many new requests right now. Please try again in an hour.")
                return render(request,"help_form.html",{"desk":project,"form":form},status=429)
            task=Task.objects.create(project=project,**data)
            TaskEvent.objects.create(task=task,action="Sent through the request form")
            notify(team(project),None,f"New request {task.label} {task.title}",task)
        return redirect(reverse("help_track",args=[task.track])+"?new=1")
    return render(request,"help_form.html",{"desk":project,"form":form})

@never_cache
def track(request,code):
    """What the customer sees: their own words, the replies sent to them and the status. Nothing internal."""
    task=get_object_or_404(Task.objects.select_related("project__space","assignee"),track=code,project__kind="desk")
    open_=not task.project.read_only
    if request.method=="POST":
        body=request.POST.get("body","").strip()
        if not open_: return HttpResponseForbidden()
        if not 0<len(body)<=20000: messages.error(request,"Write a message of up to 20,000 characters.")
        else:
            from .work import notify
            with transaction.atomic():
                task=Task.objects.select_for_update(of=("self",)).select_related("project__space","assignee").get(pk=task.pk)
                if task.comments.filter(from_customer=True,created__gt=timezone.now()-timedelta(hours=1)).count()>=HOURLY_REPLIES:
                    messages.error(request,"That's a lot of messages in one hour. Please wait a little.")
                    return redirect("help_track",code=code)
                Comment.objects.create(task=task,body=body,public=True,from_customer=True)
                if task.waiting:
                    # Time spent waiting for the customer doesn't count against the team.
                    if task.resolve_due: task.resolve_due+=timezone.now()-task.waiting
                    task.waiting=None
                if task.status=="done":
                    task.status="todo"
                    TaskEvent.objects.create(task=task,action="Opened again by the customer")
                task.save()
                notify([task.assignee] if task.assignee else team(task.project),None,f"{task.customer or 'The customer'} replied on {task.label} {task.title}",task)
        return redirect("help_track",code=code)
    return render(request,"help_track.html",{"desk":task.project,"request_item":task,"comments":task.comments.filter(public=True).select_related("author"),"open":open_,"new":"new" in request.GET})
