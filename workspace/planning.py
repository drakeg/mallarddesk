"""Project sprint planning with tenant-scoped assignment and lifecycle."""
from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from .models import Sprint, Task
from .views import projects, writable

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

@login_required
def index(request,pk):
    project=get_object_or_404(projects(request.user),pk=pk)
    return render(request,"planning.html",{"project":project,"write":writable(request.user,project),"sprints":project.sprints.order_by("-starts","-pk"),"backlog":project.task_set.filter(sprint__isnull=True).exclude(status="done"),"form":SprintForm()})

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
    return render(request,"planning.html",{"project":project,"write":True,"sprints":project.sprints.all(),"backlog":project.task_set.filter(sprint__isnull=True).exclude(status="done"),"form":form},status=400)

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
        task.save(update_fields=["sprint","updated"])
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
        sprint.state=target
        sprint.save(update_fields=["state"])
        if target=="closed":
            sprint.tasks.exclude(status="done").update(sprint=None)
    return redirect("planning",pk=pk)
