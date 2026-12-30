"""Find anything you can open. Feeds the search page and the Ctrl+K box."""
from django.contrib.auth.decorators import login_required
from django.db.models import Case, IntegerField, Q, Value, When
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from .models import KnowledgePage, Space, Task
from .views import active, projects

LIMIT=8

def titles_first(items,query,field="title"):
    return items.annotate(rank=Case(When(**{field+"__icontains":query},then=Value(0)),default=Value(1),output_field=IntegerField()))

def find(user,query):
    mine=active(projects(user)).select_related("space")
    if not query:
        return [{"kind":"Project","title":p.name,"detail":p.space.name,"url":reverse("board",args=[p.pk])} for p in mine.order_by("name")[:LIMIT]]
    spaces=Space.objects.filter(membership__user=user,archived__isnull=True,name__icontains=query).order_by("name")[:LIMIT]
    tasks=active(Task.objects.filter(project__space__membership__user=user),"project__").select_related("project").prefetch_related("project__columns")
    number=query.removeprefix("#")
    match=Q(title__icontains=query)|Q(description__icontains=query)|Q(labels__icontains=query)|Q(external_references__external_id__iexact=query)
    if number.isdecimal() and len(number)<19: match|=Q(number=number)
    key,dash,number=query.upper().rpartition("-")
    if dash and number.isdecimal() and len(number)<19: match|=Q(project__key=key,number=number)
    pages=active(KnowledgePage.objects.filter(project__space__membership__user=user,archived__isnull=True),"project__").select_related("project")
    return (
        [{"kind":"Workspace","title":s.name,"detail":"","url":reverse("space",args=[s.pk])} for s in spaces]
        +[{"kind":"Project","title":p.name,"detail":p.space.name,"url":reverse("board",args=[p.pk])} for p in mine.filter(name__icontains=query).order_by("name")[:LIMIT]]
        +[{"kind":"Request" if t.project.desk else "Task","title":t.title,"detail":f"{t.label} · {t.project.name} · {t.get_status_display()}","url":reverse("edit",args=[t.project_id,t.pk])} for t in titles_first(tasks.filter(match).distinct(),query).order_by("rank","-updated")[:LIMIT]]
        +[{"kind":"Page","title":k.title,"detail":k.project.name,"url":reverse("knowledge_page",args=[k.project_id,k.pk])} for k in titles_first(pages.filter(Q(title__icontains=query)|Q(body__icontains=query)),query).order_by("rank","-updated")[:LIMIT]])

@login_required
def search(request):
    query=request.GET.get("q","").strip()[:200]
    results=find(request.user,query)
    if request.GET.get("format")=="json":
        response=JsonResponse({"items":results})
        response["Cache-Control"]="no-store"
        return response
    return render(request,"search.html",{"query":query,"results":results,"limit":LIMIT})
