"""Project sprint planning with tenant-scoped assignment and lifecycle."""
from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.db.models import Case, Count, Q, When
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from .models import Sprint, Task
from .reports import entries
from .views import projects, rank, writable

class SprintForm(forms.ModelForm):
    class Meta:
        model=Sprint
        fields=["name","goal","starts","ends"]
        widgets={key:forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d") for key in ("starts","ends")}
    def clean(self):
        data=super().clean()
        if data.get("starts") and data.get("ends") and data["ends"]<data["starts"]:
            self.add_error("ends","End date must follow the start date.")
        return data

def context(request,project,form):
    """Sprints that still run or wait, each with its items, and the backlog. Subtasks stay with their parent."""
    items=project.task_set.exclude(type__in=("epic","subtask")).select_related("assignee","parent").annotate(inside=Count("children")).order_by("position","pk")
    epic=request.GET.get("epic","")
    if epic.isdecimal() and len(epic)<19: items=items.filter(parent=epic)
    def group(sprint,found):
        found=list(found)
        return {"sprint":sprint,"items":found,"points":sum(t.points or 0 for t in found),"done":sum(t.points or 0 for t in found if t.status=="done")}
    live=list(project.sprints.exclude(state="closed").order_by(Case(When(state="active",then=0),default=1),"starts","pk"))
    return {"project":project,"write":writable(request.user,project),"form":form,"groups":[group(s,items.filter(sprint=s)) for s in live],"backlog":group(None,items.filter(sprint=None).exclude(status="done")),
        "closed":project.sprints.filter(state="closed").order_by("-ends","-pk").annotate(finished=Count("tasks",filter=Q(tasks__status="done",tasks__parent__isnull=True)|Q(tasks__status="done",tasks__parent__type="epic")))[:20],"live":live,"active":any(s.state=="active" for s in live),"chosen_epic":epic,
        "epics":project.task_set.filter(type="epic").annotate(total=Count("children"),done=Count("children",filter=Q(children__status="done"))).order_by("position","pk"),"types":[t for t in Task.TYPES if t[0] in ("story","task","bug")]}

@login_required
def index(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk,kind="work")
    return render(request,"planning.html",context(request,project,SprintForm()))

@login_required
@require_POST
def create(request,pk):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    form=SprintForm(request.POST)
    if form.is_valid():
        sprint=form.save(commit=False)
        sprint.project=project
        sprint.save()
        return redirect("planning",pk=pk)
    return render(request,"planning.html",context(request,project,form),status=400)

@login_required
@require_POST
def assign(request,pk,task_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    with transaction.atomic():
        type(project).objects.select_for_update().get(pk=pk)
        task=get_object_or_404(project.task_set.select_for_update(),pk=task_id)
        if task.sprint_id and task.sprint.state=="closed": return HttpResponseForbidden()
        target=request.POST.get("sprint","")
        if target and not target.isdecimal(): return HttpResponseForbidden()
        sprint=get_object_or_404(project.sprints.exclude(state="closed"),pk=target) if target else None
        task.sprint=sprint
        if sprint and task.type in ("epic","subtask"): return HttpResponseForbidden()
        task.save(update_fields=["sprint","updated"])
        task.children.update(sprint=sprint)
        # Dragged: in front of the item it was dropped on, or at the end of the list.
        if request.POST.get("before"): rank(project,task,request.POST["before"])
        elif "before" in request.POST: rank(project,task,after=project.task_set.filter(sprint=sprint).exclude(type__in=("epic","subtask")).exclude(pk=task.pk).order_by("position","pk").last())
    return redirect("planning",pk=pk)

@login_required
@require_POST
def transition(request,pk,sprint_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    with transaction.atomic():
        type(project).objects.select_for_update().get(pk=pk)
        sprint=get_object_or_404(project.sprints.select_for_update(),pk=sprint_id)
        target=request.POST.get("state")
        if (sprint.state,target) not in (("planned","active"),("active","closed")): return HttpResponseForbidden()
        if target=="active" and project.sprints.filter(state="active").exists():
            messages.error(request,"Complete the sprint that is running first.")
            return redirect("planning",pk=pk)
        sprint.state=target
        items=list(sprint.tasks.exclude(type__in=("epic","subtask")))
        if target=="active":
            sprint.started=timezone.now()
            sprint.committed={"points":sum(t.points or 0 for t in items),"items":len(items)}
        else:
            sprint.closed=timezone.now()
            sprint.record=entries(items)
        sprint.save(update_fields=["state","started","closed","committed","record"])
        if target=="closed":
            following=request.POST.get("next","")
            sprint.tasks.exclude(status="done").update(sprinted=timezone.now(),sprint=project.sprints.filter(state="planned",pk=following).first() if following.isdecimal() and len(following)<19 else None)
    return redirect("planning",pk=pk)
