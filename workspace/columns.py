"""A project's own board columns. Each counts as one of four statuses, so everything outside the board keeps working."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from .manage import manages
from .models import Column, Project, Task
from .views import projects

MOST=12
KINDS=dict(Task.STATES)

def read(post):
    """The rows of the form as dicts, in order. A row without a name is left out."""
    rows=[]
    for i in range(MOST+1):
        name=" ".join(post.get(f"name_{i}","").split())
        if name: rows.append({"i":str(i),"id":post.get(f"id_{i}",""),"name":name,"category":post.get(f"category_{i}",""),"limit":post.get(f"limit_{i}","").strip()})
    return rows

def problem(rows):
    if len(rows)>MOST: return f"A board can have up to {MOST} columns."
    if any(len(r["name"])>40 for r in rows): return "Column names can have up to 40 characters."
    if len({r["name"].lower() for r in rows})<len(rows): return "Give each column its own name."
    if any(r["category"] not in KINDS for r in rows): return "Choose what each column counts as."
    if any(r["limit"] and not (r["limit"].isascii() and r["limit"].isdecimal() and 0<int(r["limit"][:6])<=999) for r in rows): return "Use a limit from 1 to 999, or leave it empty."
    kinds={r["category"] for r in rows}
    if "done" not in kinds or len(kinds)<2: return "Keep at least one column for open work and one that counts as finished."
    return ""

@login_required
@require_POST
def save(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not manages(request.user,project.space_id) or project.read_only: return HttpResponseForbidden()
    back=redirect("project_settings",pk=pk)
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=pk)
        if "standard" in request.POST:
            project.columns.all().delete()
            messages.success(request,"The board has the standard columns again.")
            return back
        rows=[r for r in read(request.POST) if r["i"]!=request.POST.get("remove")]
        at=next((n for n,r in enumerate(rows) if r["i"]==request.POST.get("up")),0)
        if at: rows[at-1],rows[at]=rows[at],rows[at-1]
        wrong=problem(rows)
        if wrong:
            messages.error(request,wrong)
            return back
        old={str(c.pk):c for c in project.columns.all()}
        # Work without a column of its own shows in the first one with its status. Fix it there before the order changes.
        for status in KINDS if old else ():
            home=project.column_for(status)
            if home.category==status: project.task_set.filter(column=None,status=status).update(column=home)
        for n,row in enumerate(rows):
            column=old.pop(row["id"],None) or Column(project=project)
            changed=column.pk and column.category!=row["category"]
            column.name,column.category,column.position,column.limit=row["name"],row["category"],n,int(row["limit"]) if row["limit"] else None
            column.save()
            # What is in the column stays there and takes on its new meaning.
            if changed:
                for task in project.task_set.filter(column=column):
                    task.status=column.category
                    task.save(update_fields=["status","updated"])
        # Work in a removed column goes to the first one that counts as the same.
        for column in old.values(): column.delete()
        messages.success(request,"Saved.")
    return back
