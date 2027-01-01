"""A project's tasks as a spreadsheet, and its pages as Markdown files: for reading elsewhere. backup.py is for moving and keeping."""
import csv
import io
import re
import zipfile
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET
from . import custom
from .manage import manages
from .views import projects

# A hosted site can't send more in one answer.
HOSTED_LIMIT=4_300_000

def safe(value):
    """Spreadsheet programs run text that starts like a formula, and customers write some of these."""
    text="" if value is None else str(value)
    return "'"+text if isinstance(value,str) and text[:1] in ("=","+","-","@","\t","\r") else text

def moment(value): return timezone.localtime(value).strftime("%Y-%m-%d %H:%M") if value else ""

def allowed(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    return project,manages(request.user,project.space_id)

def send(request,project,data,kind,name):
    if settings.HOSTED and len(data)>HOSTED_LIMIT:
        messages.error(request,"This is too large to download in one go here. Use the backup of the whole workspace instead.")
        return redirect("space_settings",pk=project.space_id)
    answer=HttpResponse(data,content_type=kind)
    answer["Content-Disposition"]=content_disposition_header(True,name)
    answer["Cache-Control"]="no-store"
    return answer

@login_required
@require_GET
def tasks(request,pk):
    project,may=allowed(request,pk)
    if not may: return HttpResponseForbidden()
    own=list(project.custom_fields.all())
    heads=["Number","Type","Title","Status","Priority","Assignee","Labels","Due","Created","Completed"]+(["Customer","Customer email","First reply","Rating","Rating comment"] if project.desk else ["Points","Part of","Sprint"])+[f.name for f in own]+["Description"]
    out=io.StringIO()
    sheet=csv.writer(out)
    sheet.writerow([safe(h) for h in heads])
    for t in project.task_set.select_related("assignee","parent","sprint").order_by("position","pk"):
        t.project=project
        if t.parent: t.parent.project=project
        more=[t.customer,t.customer_email,moment(t.responded),t.get_rating_display(),t.rating_note] if project.desk else [t.points,t.parent and t.parent.label,t.sprint and t.sprint.name]
        kept=t.custom or {}
        sheet.writerow([safe(v) for v in [t.label,t.get_type_display(),t.title,t.get_status_display(),t.get_priority_display(),t.assignee and t.assignee.username,t.labels,t.due and t.due.isoformat(),moment(t.created),moment(t.completed),*more,*[("Yes" if kept[f.key] else "No") if f.kind=="check" and f.key in kept else kept.get(f.key) for f in own],t.description]])
    # The mark at the start makes spreadsheet programs read accents correctly.
    return send(request,project,out.getvalue().encode("utf-8-sig"),"text/csv; charset=utf-8",f"{project.name} tasks.csv")

def plain(title):
    """A page title as the name of a file on any system."""
    return re.sub(r'[\x00-\x1f<>:"/\\|?*]+',"-",title).strip(" .")[:80] or "Page"

@login_required
@require_GET
def pages(request,pk):
    project,may=allowed(request,pk)
    if not may: return HttpResponseForbidden()
    found={p.pk:p for p in project.pages.order_by("title","pk")}
    taken,names=set(),{}
    def folder(page,seen=()):
        """Where a page goes: in a folder named like the page it is under."""
        if page.pk in names: return names[page.pk]
        above=found.get(page.parent_id) if page.parent_id not in seen else None
        start=(folder(above,(*seen,page.pk))+"/" if above else "")+plain(page.title)
        name,n=start,2
        while name.lower() in taken: name,n=f"{start} ({n})",n+1
        taken.add(name.lower())
        names[page.pk]=name
        return name
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as packed:
        for page in found.values(): packed.writestr(("Archived/" if page.archived else "")+folder(page)+".md",f"# {page.title}\n\n{page.body}\n")
    return send(request,project,out.getvalue(),"application/zip",f"{project.name} pages.zip")
