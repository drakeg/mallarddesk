from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseForbidden, QueryDict
from django.urls import reverse
from datetime import timedelta
from django.views.decorators.http import require_POST
from django import forms
from django.forms import modelform_factory
from django.db.models import Count, Q
from django.utils import timezone
from .models import Space, Membership, Project, Task, TaskEvent
TaskForm = modelform_factory(Task,fields=["title","description","status","priority","due","assignee","labels"],widgets={"due":forms.DateInput(format="%Y-%m-%d",attrs={"type":"date"})})
def projects(user):
    return Project.objects.filter(space__membership__user=user)
def active(items,prefix=""):
    """Leave out archived projects, and everything in archived workspaces."""
    return items.filter(**{prefix+"archived__isnull":True,prefix+"space__archived__isnull":True})
def writable(user,project):
    return not project.read_only and Membership.objects.filter(user=user,space=project.space,role__in=["owner","admin","member"]).exists()
@login_required
def home(request):
    items = active(Task.objects.filter(project__space__membership__user=request.user),"project__")
    mine = Space.objects.filter(membership__user=request.user).order_by("name")
    return render(request,"home.html",{"archived_spaces":mine.filter(archived__isnull=False),"projects":active(projects(request.user)).select_related("space").order_by("space__name","name").annotate(total=Count("task"),done=Count("task",filter=Q(task__status="done"))),"spaces":mine.filter(archived__isnull=True),"recent":items.select_related("project").order_by("-updated")[:8],"open_count":items.exclude(status="done").count(),"due_count":items.exclude(status="done").filter(due__lte=timezone.localdate()).count()})
@login_required
def board(request,pk):
    project=get_object_or_404(projects(request.user),pk=pk)
    everything=project.task_set.select_related("assignee").prefetch_related("external_references").order_by("position","pk")
    labels=sorted({label for text in project.task_set.exclude(labels="").values_list("labels",flat=True) for label in split_labels(text)},key=str.lower)
    chosen={key:request.GET.get(key,"").strip() for key in ("q","assignee","priority","label","due")}
    items=everything
    if chosen["q"]: items=items.filter(Q(title__icontains=chosen["q"])|Q(description__icontains=chosen["q"])|Q(labels__icontains=chosen["q"]))
    if chosen["assignee"]=="me": items=items.filter(assignee=request.user)
    elif chosen["assignee"]=="none": items=items.filter(assignee__isnull=True)
    elif chosen["assignee"].isdecimal() and len(chosen["assignee"])<19: items=items.filter(assignee_id=chosen["assignee"])
    if chosen["priority"] in ("low","normal","high"): items=items.filter(priority=chosen["priority"])
    if chosen["due"]=="late": items=items.filter(due__lt=timezone.localdate()).exclude(status="done")
    elif chosen["due"]=="week": items=items.filter(due__range=(timezone.localdate(),timezone.localdate()+timedelta(days=7)))
    items=list(items)
    # Labels are comma-separated text, so a whole-label match is made here.
    if chosen["label"]: items=[t for t in items if chosen["label"].lower() in [l.lower() for l in split_labels(t.labels)]]
    people=get_user_model().objects.filter(membership__space=project.space,is_active=True).exclude(pk=request.user.pk).order_by("username")
    kept=request.GET.copy()
    kept.pop("view",None)
    return render(request,"board.html",{"project":project,"columns":[(key,label,[t for t in items if t.status==key]) for key,label in Task.STATES],"write":writable(request.user,project),"items":items,
        "chosen":chosen,"filtered":any(chosen.values()),"filters_open":any(v for k,v in chosen.items() if k!="q"),"labels":labels,"people":people,"priorities":[("high","High"),("normal","Normal"),("low","Low")],
        "kept":kept.urlencode(),"query_string":request.GET.urlencode(),"list_view":request.GET.get("view")=="list"})
def split_labels(text):
    return [label.strip() for label in text.split(",") if label.strip()]
def task_context(project,task,write):
    """A task with its documentation: pages linked to it, and pages that mention its number."""
    context={"project":project,"task":task,"write":write}
    if task.pk:
        from .markup import pages_naming_task, render as markdown
        linked=list(task.pages.filter(archived__isnull=True).order_by("title","pk"))
        context|={"linked_pages":linked,"mentions":[p for p in pages_naming_task(task) if p not in linked],
            "other_pages":project.pages.filter(archived__isnull=True).exclude(tasks=task).order_by("title","pk").only("pk","title") if write else [],
            "description":"" if write else markdown(task.description,project)}
    return context
@login_required
def edit(request,pk,task_id=None):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project):
        if task_id and request.method=="GET": return render(request,"task_read.html",task_context(project,get_object_or_404(project.task_set,pk=task_id),False))
        return HttpResponseForbidden()
    task=get_object_or_404(project.task_set,pk=task_id) if task_id else Task(project=project)
    form=TaskForm(request.POST or None,instance=task)
    form.fields["assignee"].queryset=get_user_model().objects.filter(membership__space=project.space,is_active=True)
    if request.method=="POST" and form.is_valid():
        with transaction.atomic():
            saved=form.save()
            TaskEvent.objects.create(task=saved,actor=request.user,action="Updated task" if task_id else "Created task")
        return redirect("board",pk=pk)
    return render(request,"edit.html",{"form":form,**task_context(project,task,True)})
@login_required
@require_POST
def move(request,pk,task_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    task=get_object_or_404(project.task_set,pk=task_id)
    status=request.POST.get("status")
    if status not in dict(Task.STATES): return HttpResponseForbidden()
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=project.pk)
        siblings=list(project.task_set.filter(status=status).exclude(pk=task.pk).order_by("position","pk"))
        before=request.POST.get("before","")
        index=next((i for i,t in enumerate(siblings) if str(t.pk)==before),len(siblings))
        siblings.insert(index,task)
        previous=task.get_status_display()
        moved=task.status!=status
        if moved:
            task.status=status
            task.save(update_fields=["status","updated"])
        for i,item in enumerate(siblings): item.position=i
        Task.objects.bulk_update(siblings,["position"])
        # Changing the order alone is not a change to the task.
        if moved: TaskEvent.objects.create(task=task,actor=request.user,action=f"Moved from {previous} to {task.get_status_display()}")
    # Back to the same view and filters. Only the query is taken, so this can't lead to another site.
    kept=QueryDict(request.POST.get("kept","")[:1000]).urlencode()
    return redirect(reverse("board",args=[pk])+("?"+kept if kept else ""))

from django import forms
from django.contrib.auth import get_user_model
from django.db import transaction

class SpaceForm(forms.ModelForm):
    class Meta:
        model = Space
        fields = ["name"]

class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name"]

class MemberForm(forms.Form):
    username = forms.CharField(max_length=150)
    role = forms.ChoiceField(choices=[("admin","Admin"),("member","Member"),("viewer","Viewer")])

@login_required
def space_create(request):
    form = SpaceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            space = form.save()
            Membership.objects.create(space=space,user=request.user,role="owner")
        return redirect("space",pk=space.pk)
    return render(request,"manage_form.html",{"form":form,"heading":"Create workspace"})

def assignable_roles(membership):
    """Admins manage members and viewers; only an owner can make or change an admin."""
    if membership.space.archived: return []
    return {"owner":[("admin","Admin"),("member","Member"),("viewer","Viewer")],"admin":[("member","Member"),("viewer","Viewer")]}.get(membership.role,[])

def space_membership(request,pk):
    return get_object_or_404(Membership.objects.select_related("space"),space_id=pk,user=request.user)

@login_required
def space_detail(request,pk):
    membership = space_membership(request,pk)
    return render(request,"space.html",{"space":membership.space,"membership":membership,"members":Membership.objects.filter(space_id=pk).select_related("user"),"can_manage":membership.role in ("owner","admin"),"can_change":membership.role in ("owner","admin") and not membership.space.archived,
        "roles":assignable_roles(membership),"archived_projects":Project.objects.filter(space_id=pk,archived__isnull=False).order_by("name"),
        "space_projects":Project.objects.filter(space_id=pk,archived__isnull=True).order_by("name").annotate(total=Count("task"),done=Count("task",filter=Q(task__status="done")))})

@login_required
def project_create(request,pk):
    membership = space_membership(request,pk)
    if membership.role not in ("owner","admin") or membership.space.archived: return HttpResponseForbidden()
    form = ProjectForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        project = form.save(commit=False)
        project.space = membership.space
        project.save()
        return redirect("board",pk=project.pk)
    return render(request,"manage_form.html",{"form":form,"heading":"Create project","space":membership.space})

@login_required
def member_add(request,pk):
    membership = space_membership(request,pk)
    if not assignable_roles(membership): return HttpResponseForbidden()
    form = MemberForm(request.POST or None)
    form.fields["role"].choices = assignable_roles(membership)
    if request.method == "POST" and form.is_valid():
        user = get_user_model().objects.filter(username=form.cleaned_data["username"],is_active=True).first()
        if not user:
            form.add_error("username","No active account with that username.")
        elif Membership.objects.filter(space_id=pk,user=user).exists():
            form.add_error("username","This account is already a member.")
        else:
            Membership.objects.get_or_create(space_id=pk,user=user,defaults={"role":form.cleaned_data["role"]})
            return redirect("space",pk=pk)
    return render(request,"manage_form.html",{"form":form,"heading":"Add existing account","space":membership.space})

@login_required
@require_POST
def member_remove(request,pk,member_id):
    with transaction.atomic():
        membership = space_membership(request,pk)
        target = get_object_or_404(Membership.objects.select_for_update(),space_id=pk,pk=member_id)
        leaving = target.pk == membership.pk
        if target.role == "owner" or (not leaving and (membership.role not in ("owner","admin") or (membership.role == "admin" and target.role == "admin"))):
            return HttpResponseForbidden()
        target.delete()
    return redirect("home") if leaving else redirect("space",pk=pk)

def health(request):
    from django.db import connection
    from django.http import JsonResponse
    from django.conf import settings
    if settings.MISSING_SETTINGS:
        return JsonResponse({"status":"unavailable"},status=503)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"status":"unavailable"},status=503)
    return JsonResponse({"status":"ok"})

from django.contrib.auth import login
from django.contrib.auth.forms import UserCreationForm
from .models import Installation

class AccountForm(UserCreationForm):
    """A new account, with the rules short enough that the card fits the window. Problems are still explained in full."""
    email = forms.EmailField(required=True)
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["username"].help_text = self.fields["password2"].help_text = ""
        self.fields["password1"].help_text = "At least 12 characters."
        self.fields["password2"].label = "Password again"

class SetupForm(AccountForm):
    workspace_name = forms.CharField(max_length=120,label="Workspace name")
    class Meta(UserCreationForm.Meta):
        fields = ("username","email")

def setup_required():
    return not Installation.objects.filter(pk=1,initialized=True).exists() and not get_user_model().objects.exists()

def setup(request):
    if not setup_required():
        return redirect("/login/")
    form = SetupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # Conditional update serializes concurrent bootstrap attempts on the singleton.
            if get_user_model().objects.exists() or not Installation.objects.filter(pk=1,initialized=False).update(initialized=True):
                return redirect("/login/")
            user = form.save(commit=False)
            user.email = form.cleaned_data["email"]
            user.is_staff = True
            user.is_superuser = True
            user.save()
            space = Space.objects.create(name=form.cleaned_data["workspace_name"])
            Membership.objects.create(space=space,user=user,role="owner")
        login(request,user)
        return redirect("space",pk=space.pk)
    return render(request,"setup.html",{"form":form})

from .models import SiteConfiguration
from zoneinfo import available_timezones

class SiteConfigurationForm(forms.ModelForm):
    timezone = forms.ChoiceField(choices=[(z,z) for z in sorted(available_timezones())])
    class Meta:
        model = SiteConfiguration
        fields = ("name","organization","timezone","contact_email")

@login_required
def configuration(request):
    if not request.user.is_superuser:
        return HttpResponseForbidden()
    config,_ = SiteConfiguration.objects.get_or_create(pk=1)
    form = SiteConfigurationForm(request.POST or None,instance=config)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("configuration")
    return render(request,"configuration.html",{"form":form})
