"""Project sprint planning with tenant-scoped assignment and lifecycle."""
from datetime import date
from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.db.models import Case, Count, Q, When
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from .ecosystem import ARCHIVED, authenticate, error, read, whole
from .models import Project, Sprint, Task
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
        if (sprint.state,target) not in STEPS: return HttpResponseForbidden()
        if target=="closed":
            following=request.POST.get("next","")
            finish(sprint,project.sprints.filter(state="planned",pk=following).first() if following.isdecimal() and len(following)<19 else None)
        elif not start(sprint): messages.error(request,RUNNING)
    return redirect("planning",pk=pk)

STEPS=(("planned","active"),("active","closed"))
RUNNING="Complete the sprint that is running first."

def work_in(sprint): return list(sprint.tasks.exclude(type__in=("epic","subtask")))

def start(sprint):
    """Both this and finish need the project locked. Returns False while another sprint is running."""
    if sprint.project.sprints.filter(state="active").exists(): return False
    items=work_in(sprint)
    sprint.state,sprint.started="active",timezone.now()
    sprint.committed={"points":sum(t.points or 0 for t in items),"items":len(items)}
    sprint.save(update_fields=["state","started","committed"])
    return True

def finish(sprint,following=None):
    """Unfinished work goes to the following sprint, or back to the backlog."""
    sprint.state,sprint.closed,sprint.record="closed",timezone.now(),entries(work_in(sprint))
    sprint.save(update_fields=["state","closed","record"])
    sprint.tasks.exclude(status="done").update(sprinted=timezone.now(),sprint=following)

def serialize(sprint):
    rows=sprint.record if sprint.state=="closed" and sprint.record is not None else entries(work_in(sprint))
    count=lambda rows:{"items":len(rows),"points":sum(r[0] or 0 for r in rows)}
    moment=lambda t:t.isoformat() if t else None
    return {"id":str(sprint.pk),"project_id":str(sprint.project_id),"name":sprint.name,"goal":sprint.goal,"starts":sprint.starts.isoformat(),"ends":sprint.ends.isoformat(),"state":sprint.state,
        "started_at":moment(sprint.started),"completed_at":moment(sprint.closed),"planned":sprint.committed,"total":count(rows),"done":count([r for r in rows if r[2]])}

def apply(sprint,data,extra=()):
    """Puts name, goal and dates on a sprint that isn't saved yet. Returns what is wrong, if anything."""
    if not isinstance(data,dict) or set(data)-{"name","goal","starts","ends",*extra}: return "Unsupported fields"
    for key,most in (("name",120),("goal",5000)):
        if key not in data: continue
        value=data[key]
        if not isinstance(value,str) or len(value.strip())>most or "\x00" in value or (key=="name" and not value.strip()): return f"Invalid {key}"
        setattr(sprint,key,value.strip())
    for key in ("starts","ends"):
        if key not in data: continue
        try: value=date.fromisoformat(data[key]) if isinstance(data[key],str) and len(data[key])==10 else None
        except ValueError: value=None
        if not value: return f"Invalid {key}. Send a date such as 2027-01-04"
        setattr(sprint,key,value)
    if not sprint.name or not sprint.starts or not sprint.ends: return "Send name, starts and ends"
    return "ends must not be before starts" if sprint.ends<sprint.starts else ""

@csrf_exempt
@require_http_methods(["GET","POST"])
def sprints_api(request,pk):
    token=authenticate(request,"tasks:write" if request.method=="POST" else "tasks:read")
    if isinstance(token,JsonResponse):
        token["Retry-After"]="60"
        return token
    if not token: return error("Unauthorized",401)
    project=Project.objects.select_related("space").filter(pk=pk,space=token.space).first()
    if not project: return error("Project not found",404)
    if request.method=="GET":
        after,state=request.GET.get("after","0"),request.GET.get("state")
        if not after.isascii() or not after.isdecimal() or len(after)>18: return error("Invalid cursor")
        if state is not None and state not in ("planned","active","closed"): return error("Invalid state")
        found=project.sprints.filter(pk__gt=after)
        if state: found=found.filter(state=state)
        found=list(found.order_by("pk")[:51])
        return JsonResponse({"version":"1","items":[serialize(s) for s in found[:50]],"next_after":str(found[49].pk) if len(found)>50 else None})
    if project.read_only: return error(ARCHIVED,403)
    if project.desk: return error("A help desk has no sprints")
    data,wrong=read(request)
    if wrong: return wrong
    sprint=Sprint(project=project)
    problem=apply(sprint,data)
    if problem: return error(problem)
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=pk)
        # A repeated call finds the sprint that the first one made.
        before=project.sprints.filter(name=sprint.name,starts=sprint.starts,ends=sprint.ends).order_by("pk").first()
        if not before: sprint.save()
    return JsonResponse({"version":"1","item":serialize(before or sprint),"replayed":bool(before)},status=200 if before else 201)

@csrf_exempt
@require_http_methods(["GET","PATCH"])
def sprint_api(request,pk,sprint_id):
    token=authenticate(request,"tasks:write" if request.method=="PATCH" else "tasks:read")
    if isinstance(token,JsonResponse):
        token["Retry-After"]="60"
        return token
    if not token: return error("Unauthorized",401)
    sprint=Sprint.objects.select_related("project__space").filter(pk=sprint_id,project=pk,project__space=token.space).first()
    if not sprint: return error("Sprint not found",404)
    if request.method=="GET": return JsonResponse({"version":"1","item":serialize(sprint)})
    if sprint.project.read_only: return error(ARCHIVED,403)
    data,wrong=read(request)
    if wrong: return wrong
    if not data: return error("Nothing to change")
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=pk)
        sprint=Sprint.objects.select_related("project").get(pk=sprint_id)
        problem=apply(sprint,data,("state","next_sprint_id"))
        if problem: return error(problem)
        target,following=data.get("state",sprint.state),data.get("next_sprint_id")
        if target not in ("planned","active","closed"): return error("Invalid state")
        if "next_sprint_id" in data:
            if data.get("state")!="closed": return error("Send next_sprint_id together with the state closed")
            if following is not None:
                following=sprint.project.sprints.filter(pk=whole(following),state="planned").first()
                if not following: return error("The next sprint must be a planned sprint of this project")
        if sprint.state=="closed":
            # Asking again to complete it is fine. Anything else would change what the reports already say.
            if set(data)<={"state","next_sprint_id"} and target=="closed": return JsonResponse({"version":"1","item":serialize(sprint)})
            return error("This sprint is completed and can't be changed",409)
        if target!=sprint.state and (sprint.state,target) not in STEPS: return error(f"A sprint that is {sprint.state} can't become {target}",409)
        if target=="active"!=sprint.state and sprint.project.sprints.filter(state="active").exists(): return error("Another sprint is running. Complete it first",409)
        if {"name","goal","starts","ends"}&set(data): sprint.save(update_fields=["name","goal","starts","ends"])
        if target!=sprint.state: start(sprint) if target=="active" else finish(sprint,following)
    return JsonResponse({"version":"1","item":serialize(sprint)})
