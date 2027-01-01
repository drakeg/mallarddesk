import re
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseForbidden, QueryDict
from django.urls import reverse
from datetime import timedelta
from django.views.decorators.http import require_POST
from django import forms
from django.db.models import Count, Q
from django.utils import timezone
from . import custom
from .models import Space, Membership, Project, Task, TaskEvent
DATE = forms.DateInput(format="%Y-%m-%d",attrs={"type":"date"})
class StatusField:
    """Status as a project's own columns. The model keeps both the column and what it counts as."""
    def offer_columns(self,project,task):
        self.fields["status"]=forms.ChoiceField(label="Status",choices=project.states)
        first=project.column(self.initial.get("status") or task.status)
        self.initial["status"]=task.place.key if task.pk else first.key if first else project.states[0][0]
    def clean_status(self):
        column=self.instance.project.column(self.cleaned_data["status"])
        self.instance.column=column if column.pk else None
        return column.category
class TaskForm(StatusField,custom.OwnFields,forms.ModelForm):
    class Meta:
        model = Task
        fields = ["title","type","description","status","priority","assignee","parent","points","due","labels","customer","customer_email"]
        labels = {"parent":"Part of","customer":"Customer name","customer_email":"Customer email"}
        widgets = {"due":DATE,"description":forms.Textarea(attrs={"rows":10})}
    def __init__(self,*args,project,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["assignee"].queryset = people(project)
        self.offer_columns(project,self.instance)
        self.add_own(project,self.instance)
        for name in (("type","parent","points") if project.desk else ("customer","customer_email")): del self.fields[name]
        if not project.desk:
            self.fields["type"].required = False
            self.fields["type"].choices = Task.TYPES[:-1]
            self.fields["parent"].queryset = project.task_set.filter(type__in=("epic","story","task","bug")).exclude(pk=self.instance.pk).select_related("project").order_by("type","number")
            self.fields["parent"].label_from_instance = lambda t: f"{t.label} {t.title}"
    def clean_type(self): return self.cleaned_data["type"] or self.instance.type
    def clean(self):
        data = super().clean()
        if "parent" in self.fields and "type" in data:
            problem = misplaced(self.instance,data["type"],data.get("parent"))
            if problem: self.add_error("parent",problem)
        self.keep_own()
        return data
def people(project):
    return get_user_model().objects.filter(membership__space=project.space_id,is_active=True).order_by("username")
def misplaced(task,kind,parent):
    """Epics hold stories, tasks and bugs, and those hold subtasks. Says what is wrong, if anything."""
    if kind=="epic" and parent: return "An epic can't be part of something else."
    if kind=="subtask" and (not parent or parent.type in ("epic","subtask")): return "Choose the story, task or bug that this subtask is part of."
    if kind not in ("epic","subtask") and parent and parent.type!="epic": return "This can only be part of an epic. Make it a subtask to put it here."
    children = set(task.children.values_list("type",flat=True)) if task.pk else set()
    if children and (kind=="subtask" or ("subtask" in children)==(kind=="epic")): return "Move what is inside this item out first."
    return ""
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
    return render(request,"home.html",{"archived_spaces":mine.filter(archived__isnull=False),"projects":active(projects(request.user)).select_related("space").order_by("space__name","name").annotate(total=Count("task"),done=Count("task",filter=Q(task__status="done"))),"spaces":mine.filter(archived__isnull=True),"recent":items.select_related("project").prefetch_related("project__columns").order_by("-updated")[:8],"open_count":items.exclude(status="done").count(),"due_count":items.exclude(status="done").filter(due__lte=timezone.localdate()).count()})
@login_required
def board(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if project.desk and "view" not in request.GET:
        from .desk import queue
        return queue(request,project)
    from . import filters
    everything=project.task_set.select_related("assignee","parent").prefetch_related("external_references").order_by("position","pk")
    labels=sorted({label for text in project.task_set.exclude(labels="").values_list("labels",flat=True) for label in split_labels(text)},key=str.lower)
    chosen={key:request.GET.get(key,"").strip() for key in ("q","type","epic","assignee","priority","label","due")}
    items=everything
    sprint=project.sprints.filter(state="active").first()
    in_sprint=bool(sprint) and request.GET.get("scope")!="all" and request.GET.get("view")!="list"
    if in_sprint: items=items.filter(sprint=sprint)
    if chosen["type"] in dict(Task.TYPES): items=items.filter(type=chosen["type"])
    if chosen["epic"].isdecimal() and len(chosen["epic"])<19: items=items.filter(Q(parent=chosen["epic"])|Q(parent__parent=chosen["epic"]))
    if chosen["q"]: items=items.filter(Q(title__icontains=chosen["q"])|Q(description__icontains=chosen["q"])|Q(labels__icontains=chosen["q"]))
    if chosen["assignee"]=="me": items=items.filter(assignee=request.user)
    elif chosen["assignee"]=="none": items=items.filter(assignee__isnull=True)
    elif chosen["assignee"].isdecimal() and len(chosen["assignee"])<19: items=items.filter(assignee_id=chosen["assignee"])
    if chosen["priority"] in ("low","normal","high"): items=items.filter(priority=chosen["priority"])
    if chosen["due"]=="late": items=items.filter(due__lt=timezone.localdate()).exclude(status="done")
    elif chosen["due"]=="week": items=items.filter(due__range=(timezone.localdate(),timezone.localdate()+timedelta(days=7)))
    # The project's own fields with a fixed list of answers filter too.
    own=[(f,custom.choices(f),request.GET.get(f.key,"").strip()) for f in project.custom_fields.all() if f.kind in ("choice","check")]
    for field,offered,value in own:
        if value in dict(offered): items=items.filter(**{f"custom__{field.key}":value=="yes" if field.kind=="check" else value})
    items=list(items)
    # Labels are comma-separated text, so a whole-label match is made here.
    if chosen["label"]: items=[t for t in items if chosen["label"].lower() in [l.lower() for l in split_labels(t.labels)]]
    kept=request.GET.copy()
    kept.pop("view",None)
    return render(request,"board.html",{"project":project,"columns":[(c,c.name,[t for t in items if t.place.key==c.key and t.type!="epic"]) for c in project.board_columns],"sprint":sprint,"in_sprint":in_sprint,"types":Task.TYPES[:-1],"epics":project.task_set.filter(type="epic").order_by("title"),"write":writable(request.user,project),"items":items,
        "chosen":chosen,"own_filters":own,"filtered":any(chosen.values()) or any(v for _,_,v in own),"filters_open":any(v for k,v in chosen.items() if k!="q") or any(v for _,_,v in own),**filters.context(request,project),"labels":labels,"people":people(project).exclude(pk=request.user.pk),"priorities":[("high","High"),("normal","Normal"),("low","Low")],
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
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    task=get_object_or_404(project.task_set,pk=task_id) if task_id else Task(project=project,reporter=request.user)
    first={} if task_id else {k:request.GET[k] for k in ("type","parent","status") if k in request.GET}
    before=task.assignee_id
    form=TaskForm(request.POST or None,instance=task,project=project,initial=first)
    if request.method=="POST" and form.is_valid():
        from .work import notify
        with transaction.atomic():
            saved=form.save()
            changed=[str(form.fields[name].label).lower() for name in form.changed_data]
            if changed or not task_id: TaskEvent.objects.create(task=saved,actor=request.user,action=("Changed "+", ".join(changed))[:200] if task_id else "Created")
            if saved.assignee_id!=before: notify([saved.assignee],request.user,f"{request.user} assigned you {saved.label} {saved.title}",saved)
        return redirect("edit",pk=pk,task_id=saved.pk)
    return render(request,"edit.html",{"form":form,"project":project,"task":task})
def rank(project,task,before="",after=None):
    """Put a task in front of another one, or behind one. The project has a single order for every view."""
    order=[t for t in project.task_set.order_by("position","pk").only("pk","position") if t.pk!=task.pk]
    spot=next((i for i,t in enumerate(order) if str(t.pk)==before),None) if before else next((i+1 for i,t in enumerate(order) if after and t.pk==after.pk),None)
    if spot is None: return
    order.insert(spot,task)
    changed=[]
    for i,item in enumerate(order,1):
        if item.position!=i:
            item.position=i
            changed.append(item)
    Task.objects.bulk_update(changed,["position"])
@login_required
@require_POST
def move(request,pk,task_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    task=get_object_or_404(project.task_set,pk=task_id)
    column=project.column(request.POST.get("status"))
    if not column: return HttpResponseForbidden()
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=project.pk)
        if request.POST.get("before"): rank(project,task,request.POST["before"])
        elif "before" in request.POST: rank(project,task,after=next((t for t in project.task_set.filter(status=column.category).exclude(pk=task.pk).order_by("-position","-pk") if t.place.key==column.key),None))
        previous=task.get_status_display()
        moved=task.status!=column.category or task.place.key!=column.key
        if moved:
            task.put(column)
            task.save(update_fields=["status","column","updated"])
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
    key = forms.CharField(max_length=10,required=False,help_text="The letters in front of numbers, as in MD-12. Leave it empty to have one made from the name.")
    class Meta:
        model = Project
        fields = ["name","key"]
    def clean_key(self):
        key = self.cleaned_data["key"].strip().upper() or self.instance.key
        if key and not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}",key): raise forms.ValidationError("Use 2 to 10 letters and digits, starting with a letter.")
        if key and Project.objects.filter(space=self.instance.space_id,key=key).exclude(pk=self.instance.pk).exists(): raise forms.ValidationError("Another project in this workspace uses that key.")
        return key
class NewProjectForm(ProjectForm):
    kind = forms.ChoiceField(label="What is it for?",choices=Project.KINDS,required=False,widget=forms.RadioSelect,initial="work")
    class Meta(ProjectForm.Meta):
        fields = ["name","kind","key"]
    def clean_kind(self): return self.cleaned_data["kind"] or "work"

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
    form = NewProjectForm(request.POST or None,instance=Project(space=membership.space))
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

from .models import Postbox, SiteConfiguration
from zoneinfo import available_timezones

class SiteConfigurationForm(forms.ModelForm):
    timezone = forms.ChoiceField(choices=[(z,z) for z in sorted(available_timezones())])
    class Meta:
        model = SiteConfiguration
        fields = ("name","organization","timezone","contact_email","private_webhooks")
        labels = {"private_webhooks":"Let connected apps and mail servers be on this server's own network"}
        help_texts = {"private_webhooks":"Only needed when an app such as Paperclip, or your mail server, runs on the same computer or network. Workspace owners can then use addresses there."}

@login_required
def configuration(request):
    if not request.user.is_superuser:
        return HttpResponseForbidden()
    config,_ = SiteConfiguration.objects.get_or_create(pk=1)
    form = SiteConfigurationForm(request.POST or None,instance=config)
    from django.conf import settings
    if settings.HOSTED: del form.fields["private_webhooks"]
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("configuration")
    return render(request,"configuration.html",{"form":form,"postbox":Postbox.objects.first()})
