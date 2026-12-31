"""Reports from what is already recorded: sprint burndown and velocity, and help desk numbers. Drawn as SVG on the server."""
from datetime import datetime, timedelta
from math import ceil
from statistics import median
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from .views import projects

def entries(items):
    """[points, joined, finished] for each item of a sprint."""
    text=lambda moment:moment.isoformat() if moment else None
    return [[t.points,text(t.sprinted),text(t.completed)] for t in items]

def day(text): return timezone.localdate(datetime.fromisoformat(text)) if text else None

def scale(top):
    """Round grid lines from 0 to at least this value."""
    step=next(s*10**e for e in range(9) for s in (1,2,5) if s*10**e*4>=top)
    return [step*i for i in range(ceil(max(top,1)/step)+1)]

W,H,LEFT,RIGHT,TOP,BOTTOM=640,240,36,12,16,28
def across(x): return round(LEFT+x*(W-LEFT-RIGHT),1)
def down(value,top): return round(H-BOTTOM-value/top*(H-TOP-BOTTOM),1)
def grid(ticks): return [{"value":t,"y":down(t,ticks[-1]),"text":down(t,ticks[-1])+4} for t in ticks]

def bars(groups):
    """Pairs of bars. Each group is (name, first value or None, second value)."""
    if not groups: return None
    ticks=scale(max(max(a or 0,b) for _,a,b in groups))
    room=1/len(groups)
    wide=min(24,(W-LEFT-RIGHT)*room*.36)
    drawn=[]
    for i,(name,a,b) in enumerate(groups):
        middle=across((i+.5)*room)
        pair=[{"kind":kind,"value":v,"x":round(middle+shift,1),"y":down(v,ticks[-1]),"height":round(H-BOTTOM-down(v,ticks[-1]),1),"label_x":round(middle+shift+wide/2,1),"label_y":down(v,ticks[-1])-5} for kind,v,shift in (("first",a,-wide-1),("second",b,-wide/2 if a is None else 1)) if v is not None]
        drawn.append({"name":name,"short":name if len(name)*7<(W-LEFT-RIGHT)*room else name[:max(3,int((W-LEFT-RIGHT)*room/7)-1)]+"…","x":middle,"first":a,"second":b,"bars":pair})
    return {"grid":grid(ticks),"groups":drawn,"wide":round(wide,1),"base":H-BOTTOM,"right":W-RIGHT,"w":W,"h":H,"left":LEFT}

def burndown(sprint):
    """What was left at the end of each day, next to an even pace."""
    rows=sprint.record if sprint.state=="closed" else entries(sprint.tasks.exclude(type__in=("epic","subtask")))
    if not rows: return None
    points=any(r[0] for r in rows)
    first=timezone.localdate(sprint.started) if sprint.started else sprint.starts
    today=timezone.localdate()
    until=min(timezone.localdate(sprint.closed) if sprint.closed else today,first+timedelta(days=120))
    last=min(max(sprint.ends,until,first),first+timedelta(days=120))
    work=[((r[0] or 0) if points else 1,day(r[1]) or first,day(r[2])) for r in rows]
    # Finished before the sprint began, so it was never part of its work.
    work=[w for w in work if not (w[2] and w[2]<first)]
    left=lambda d:sum(size for size,joined,done in work if joined<=d and not (done and done<=d))
    days=[first+timedelta(days=n) for n in range((last-first).days+1)]
    start=sum(size for size,joined,_ in work if joined<=first)
    values=[start]+[left(d) for d in days if d<=until]
    ticks=scale(max(values+[1]))
    spot=lambda n:across(n/len(days))
    dots=[{"x":spot(n),"y":down(v,ticks[-1]),"value":v,"name":"Start" if not n else days[n-1],"start":not n} for n,v in enumerate(values)]
    end=min(max((sprint.ends-first).days+1,1),len(days))
    every=ceil(len(days)/7)
    return {"unit":"points" if points else "items","grid":grid(ticks),"dots":dots,"line":" ".join(f"{d['x']},{d['y']}" for d in dots),"last":dots[-1],
        "pace":(spot(0),down(start,ticks[-1]),spot(end),down(0,ticks[-1])),"days":[{"x":spot(n+1),"day":d} for n,d in enumerate(days) if n%every==0],"half":round((spot(1)-spot(0))/2,1),"band":round(spot(1)-spot(0),1),
        "w":W,"h":H,"left":LEFT,"right":W-RIGHT,"base":H-BOTTOM,"left_now":values[-1],"done":sum(size for size,_,done in work if done and done<=until),"total":sum(w[0] for w in work),"late":max((today-sprint.ends).days,0),"days_left":max((sprint.ends-today).days,0)}

def finished(sprint):
    """Points and items done in a completed sprint. Sprints completed before records were kept still have their finished work."""
    rows=sprint.record if sprint.record is not None else entries(t for t in sprint.tasks.all() if t.type not in ("epic","subtask"))
    done=[r for r in rows if r[2]]
    return {"points":sum(r[0] or 0 for r in done),"items":len(done)}

def work(request,project):
    sprints=list(project.sprints.exclude(state="planned").order_by("-ends","-pk"))
    sprints.sort(key=lambda s:s.state!="active")
    chosen=next((s for s in sprints if str(s.pk)==request.GET.get("sprint")),sprints[0] if sprints else None)
    closed=[s for s in project.sprints.filter(state="closed").order_by("-ends","-pk").prefetch_related("tasks")[:8]][::-1]
    totals=[(s,finished(s)) for s in closed]
    unit="points" if any(t["points"] for _,t in totals) or not totals else "items"
    recent=[t[unit] for _,t in totals[-3:]]
    pace=sum(recent)/len(recent) if recent else 0
    waiting=list(project.task_set.filter(sprint=None).exclude(status="done").exclude(type__in=("epic","subtask")).values_list("points",flat=True))
    backlog=sum(p or 0 for p in waiting) if unit=="points" else len(waiting)
    return render(request,"reports.html",{"project":project,"sprints":sprints,"sprint":chosen,"chart":burndown(chosen) if chosen and not (chosen.state=="closed" and chosen.record is None) else None,
        "velocity":bars([(s.name,(s.committed or {}).get(unit),t[unit]) for s,t in totals]),"unit":unit,"pace":f"{pace:.1f}".removesuffix(".0"),"averaged":len(recent),"backlog":backlog,"unestimated":sum(p is None for p in waiting) if unit=="points" else 0,"sprints_left":ceil(backlog/pace) if pace and backlog else 0})

def span(times):
    """The middle one of these durations, in words."""
    if not times: return "–"
    minutes=median(times).total_seconds()/60
    amount,name=(minutes,"minute") if minutes<60 else (minutes/60,"hour") if minutes<60*48 else (minutes/1440,"day")
    amount=round(amount,1) if name!="minute" and amount<10 else round(amount)
    return f"{amount:g} {name}{'' if amount==1 else 's'}"

def share(hits): return f"{round(100*sum(hits)/len(hits))}%" if hits else "–"

PERIODS=((7,"7 days"),(30,"30 days"),(90,"90 days"))
def desk(request,project):
    from .desk import is_late
    days=int(request.GET["days"]) if request.GET.get("days") in ("7","30","90") else 30
    today=timezone.localdate()
    midnight=lambda d:timezone.make_aware(datetime.combine(d,datetime.min.time()))
    since=midnight(today-timedelta(days=days-1))
    items=project.task_set.all()
    came=list(items.filter(created__gte=since).values_list("created",flat=True))
    replied=list(items.filter(responded__gte=since).values_list("created","responded","respond_due"))
    solved=list(items.filter(status="done",completed__gte=since).values_list("created","completed","resolve_due","assignee__username"))
    rated=list(items.filter(rated__gte=since).exclude(rating="").order_by("-rated").select_related("assignee","project"))
    opinions={}
    for t in rated: opinions.setdefault(t.assignee.username if t.assignee else "Unassigned",[]).append(t.rating=="good")
    size=1 if days==7 else 5 if days==30 else 15
    groups,end=[],today
    while end>=today-timedelta(days=days-1):
        start=max(end-timedelta(days=size-1),today-timedelta(days=days-1))
        inside=lambda moment:start<=timezone.localdate(moment)<=end
        groups.insert(0,(f"{start.day} {start:%b}",sum(map(inside,came)),sum(inside(r[1]) for r in solved)))
        end=start-timedelta(days=1)
    people={}
    for created,completed,due,name in solved: people.setdefault(name or "Unassigned",[]).append(completed-created)
    waiting=items.exclude(status="done")
    return render(request,"reports_desk.html",{"project":project,"days":days,"periods":PERIODS,"chart":bars(groups) if came or solved else None,"per":"day" if size==1 else f"{size} days",
        "received":len(came),"resolved":len(solved),"open":waiting.count(),"late":waiting.filter(is_late()).count(),
        "first_reply":span([r-c for c,r,_ in replied]),"first_share":share([r<=d for _,r,d in replied if d]),
        "solution":span([d-c for c,d,_,_ in solved]),"solution_share":share([done<=due for _,done,due,_ in solved if due]),
        "rated":len(rated),"satisfied":share([t.rating=="good" for t in rated]),"good":sum(t.rating=="good" for t in rated),"notes":[t for t in rated if t.rating_note][:10],
        "people":sorted(((name,len(times),span(times),share(opinions.get(name,[]))) for name,times in people.items()),key=lambda p:(-p[1],p[0]))})

@login_required
def index(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    return (desk if project.desk else work)(request,project)
