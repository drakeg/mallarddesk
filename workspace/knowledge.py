"""Shared human and agent documentation workflow."""
import difflib
import json
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from .models import KnowledgePage, KnowledgeRevision, Project, TaskEvent
from .views import projects, writable
from .ecosystem import ARCHIVED, authenticate, error
from .markup import pages_naming_page, render as markdown

BODY_LIMIT=100000

def tree(project):
    """Pages in use as (page, depth, parent), each one under its parent, in title order."""
    pages=list(project.pages.filter(archived__isnull=True).order_by("title","pk").defer("body"))
    known={p.pk:p for p in pages}
    under={}
    for page in pages: under.setdefault(page.parent_id if page.parent_id in known else None,[]).append(page)
    rows,waiting=[],[(p,0) for p in reversed(under.get(None,[]))]
    while waiting:
        page,depth=waiting.pop()
        rows.append((page,depth,known.get(page.parent_id)))
        waiting+=[(p,depth+1) for p in reversed(under.get(page.pk,[]))]
    return rows

def below(project,page):
    """The numbers of every page under this one, archived or not."""
    under={}
    for pk,parent in project.pages.values_list("pk","parent_id"): under.setdefault(parent,[]).append(pk)
    found,waiting=set(),[page.pk]
    while waiting:
        for pk in under.get(waiting.pop(),[]):
            if pk not in found:
                found.add(pk)
                waiting.append(pk)
    return found

def menu(project,current):
    """The tree as nested links, for the unordered_list filter."""
    top=[]
    levels=[top]
    for page,depth,_ in tree(project):
        del levels[depth+1:]
        level=levels[depth]
        level.append(format_html('<a href="{}"{}>{}</a>',reverse("knowledge_page",args=[project.pk,page.pk]),mark_safe(' aria-current="page"') if page.pk==current else "",page.title))
        children=[]
        level.append(children)
        levels.append(children)
    return top

def parents(project,page):
    """Where a page can go: anywhere but under itself."""
    barred=(below(project,page)|{page.pk}) if page.pk else set()
    return [("","Top level")]+[(p.pk,"\u2003"*depth+p.title) for p,depth,_ in tree(project) if p.pk not in barred]

def path(page):
    """The pages above this one, from the top."""
    above,seen=[],{page.pk}
    while page.parent_id and page.parent_id not in seen:
        page=page.parent
        seen.add(page.pk)
        above.insert(0,page)
    return above

class PageForm(forms.Form):
    title=forms.CharField(max_length=200)
    parent=forms.TypedChoiceField(label="Inside",required=False,coerce=int,empty_value=None)
    body=forms.CharField(label="Text",required=False,strip=False,widget=forms.Textarea(attrs={"rows":20}))
    def clean_body(self):
        body=self.cleaned_data["body"].replace("\r\n","\n")
        if len(body)>BODY_LIMIT: raise forms.ValidationError("Document exceeds 100,000 characters.")
        return body

def store(page,author,note=""):
    """Save a page. Each change of its words becomes a version that never changes again."""
    if page.pk:
        old=KnowledgePage.objects.only("title","body").get(pk=page.pk)
        if (old.title,old.body)==(page.title,page.body):
            page.save()
            return
        page.version+=1
    page.save()
    KnowledgeRevision.objects.create(page=page,version=page.version,title=page.title,body=page.body,author=author,note=note)

def lock(project):
    """One change at a time to a project's tree, so two moves can't make a loop."""
    Project.objects.select_for_update().get(pk=project.pk)

@login_required
def index(request,pk):
    project=get_object_or_404(projects(request.user),pk=pk)
    q=request.GET.get("q","").strip()
    rows=[(p,0,p.parent) for p in project.pages.filter(Q(title__icontains=q)|Q(body__icontains=q),archived__isnull=True).select_related("parent").order_by("title","pk")] if q else tree(project)
    return render(request,"knowledge_list.html",{"project":project,"rows":rows,"write":writable(request.user,project),"query":q,"archived_pages":project.pages.filter(archived__isnull=False).order_by("title","pk").defer("body")})

@login_required
@require_GET
def read(request,pk,page_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    page=get_object_or_404(project.pages.select_related("project"),pk=page_id)
    if request.GET.get("format")=="md":
        response=HttpResponse(page.body,content_type="text/markdown; charset=utf-8")
        response["Content-Disposition"]=f'attachment; filename="{slugify(page.title) or "page"}.md"'
        response["X-Content-Type-Options"]="nosniff"
        return response
    write=writable(request.user,project)
    change=write and not page.archived
    versions=list(page.revisions.order_by("-version").defer("body"))
    return render(request,"knowledge_page.html",{"project":project,"page":page,"write":write,"change":change,"html":markdown(page.body,project,change,page.title),
        "path":path(page),"menu":menu(project,page.pk),"versions":versions,"latest":versions[0] if versions else None,
        "linked":page.tasks.order_by("pk"),"backlinks":pages_naming_page(page),
        "other_tasks":project.task_set.exclude(pages=page).order_by("-pk").only("pk","title") if change else []})

@login_required
@require_http_methods(["GET","POST"])
def edit(request,pk,page_id=None):
    project=get_object_or_404(projects(request.user),pk=pk)
    page=get_object_or_404(project.pages,pk=page_id) if page_id else KnowledgePage(project=project)
    if not writable(request.user,project) or page.archived: return HttpResponseForbidden()
    context={"project":project,"page":page,"write":True,"version":page.version}
    first={"title":page.title,"body":page.body,"parent":page.parent_id} if page_id else {"title":request.GET.get("title","")[:200],"parent":request.GET.get("parent","")}
    with transaction.atomic():
        if request.method=="POST": lock(project)
        form=PageForm(request.POST or None,initial=first)
        form.fields["parent"].choices=parents(project,page)
        if request.method=="POST" and form.is_valid():
            if page_id:
                page=project.pages.select_for_update().get(pk=page_id)
                # The old number stays in the form, so saving again can't replace the newer version.
                if request.POST.get("version")!=str(page.version): return render(request,"knowledge_edit.html",{**context,"form":form,"conflict":True,"version":request.POST.get("version","")},status=409)
                if page.archived: return HttpResponseForbidden()
            page.title,page.body,page.parent_id=(form.cleaned_data[k] for k in ("title","body","parent"))
            store(page,request.user.username)
            return redirect("knowledge_page",pk=pk,page_id=page.pk)
    return render(request,"knowledge_edit.html",{**context,"form":form})

@login_required
@require_POST
def preview(request,pk):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    return HttpResponse(markdown(request.POST.get("body","")[:BODY_LIMIT],project,True,request.POST.get("title","")))

@login_required
@require_http_methods(["GET","POST"])
def version(request,pk,page_id,version):
    """Read an earlier version, see what changed since, and bring it back as a new version."""
    project=get_object_or_404(projects(request.user),pk=pk)
    page=get_object_or_404(project.pages,pk=page_id)
    old=get_object_or_404(page.revisions,version=version)
    change=writable(request.user,project) and not page.archived
    if request.method=="POST":
        if not change: return HttpResponseForbidden()
        with transaction.atomic():
            page=project.pages.select_for_update().get(pk=page_id)
            if request.POST.get("version")!=str(page.version):
                messages.error(request,"Someone saved a newer version first. Check the changes below and try again.")
                return redirect("knowledge_version",pk=pk,page_id=page_id,version=version)
            page.title,page.body=old.title,old.body
            store(page,request.user.username,f"Restored version {old.version}")
        messages.success(request,f"Version {old.version} is back. The version it replaced is still in the list.")
        return redirect("knowledge_page",pk=pk,page_id=page_id)
    lines=[]
    if old.version!=page.version:
        for line in list(difflib.unified_diff(old.body.splitlines(),page.body.splitlines(),lineterm="",n=2))[2:]:
            lines.append(({"+":"added","-":"removed","@":"gap"}.get(line[:1],"same"),"" if line[:1]=="@" else line[1:]))
    return render(request,"knowledge_version.html",{"project":project,"page":page,"old":old,"write":change,"lines":lines,"html":markdown(old.body,project,False,old.title)})

@login_required
@require_POST
def archive(request,pk,page_id):
    """Archive a page with the pages under it, or bring back the ones that went with it."""
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    with transaction.atomic():
        lock(project)
        page=get_object_or_404(project.pages,pk=page_id)
        group=project.pages.filter(pk__in=below(project,page)|{page.pk})
        if request.POST.get("archive")=="1":
            if not page.archived: group.filter(archived__isnull=True).update(archived=timezone.now())
            messages.success(request,f"“{page.title}” is archived.")
            return redirect("knowledge_index",pk=pk)
        if page.archived:
            # With its parent still archived, it would have nowhere to show.
            if page.parent and page.parent.archived: project.pages.filter(pk=page.pk).update(parent=None)
            group.filter(archived=page.archived).update(archived=None)
    return redirect("knowledge_page",pk=pk,page_id=page_id)

@login_required
@require_POST
def link(request,pk):
    """Link or unlink one task and one page of the same project."""
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    number=lambda key:int(request.POST[key]) if request.POST.get(key,"").isdecimal() and len(request.POST[key])<19 else 0
    page=get_object_or_404(project.pages,pk=number("page"),archived__isnull=True)
    task=get_object_or_404(project.task_set,pk=number("task"))
    remove=request.POST.get("remove")=="1"
    if page.tasks.filter(pk=task.pk).exists()==remove:
        with transaction.atomic():
            (page.tasks.remove if remove else page.tasks.add)(task)
            TaskEvent.objects.create(task=task,actor=request.user,action=f"{'Unlinked' if remove else 'Linked'} page “{page.title}”"[:200])
    return redirect("edit",pk=pk,task_id=task.pk) if request.POST.get("back")=="task" else redirect("knowledge_page",pk=pk,page_id=page.pk)

def serialize(page):
    return {"id":str(page.pk),"project_id":str(page.project_id),"title":page.title,"body":page.body,"version":page.version,"updated_at":page.updated.isoformat(),
        "parent_id":str(page.parent_id) if page.parent_id else None,"task_ids":sorted((str(t.pk) for t in page.tasks.all()),key=int),"archived":bool(page.archived)}

def whole(value):
    """An ID sent as a string or a number, or 0."""
    text=str(value) if isinstance(value,(str,int)) and not isinstance(value,bool) else ""
    return int(text) if text.isascii() and text.isdecimal() and len(text)<19 else 0

@csrf_exempt
@require_http_methods(["GET","POST","PATCH"])
def api(request,pk,page_id=None):
    token=authenticate(request,"knowledge:read" if request.method=="GET" else "knowledge:write")
    if isinstance(token,JsonResponse):
        token["Retry-After"]="60"
        return token
    if not token: return error("Unauthorized",401)
    project=Project.objects.filter(pk=pk,space=token.space).first()
    if not project: return error("Project not found",404)
    if request.method=="GET":
        if page_id:
            page=project.pages.filter(pk=page_id).first()
            return JsonResponse({"item":serialize(page)}) if page else error("Page not found",404)
        try:
            after=int(request.GET.get("after",0))
            if after<0: raise ValueError()
        except ValueError: return error("Invalid cursor")
        rows=list(project.pages.filter(pk__gt=after,archived__isnull=True).prefetch_related("tasks").order_by("pk")[:51])
        return JsonResponse({"items":[serialize(p) for p in rows[:50]],"next_after":str(rows[49].pk) if len(rows)>50 else None})
    if project.read_only: return error(ARCHIVED,403)
    if (request.method=="PATCH") != bool(page_id): return error("Invalid method",405)
    if len(request.body)>262144: return error("Request too large",413)
    try: data=json.loads(request.body)
    except (ValueError,UnicodeDecodeError): return error("Invalid JSON")
    if not isinstance(data,dict) or set(data)-{"title","body","version","parent_id","task_ids"}: return error("Invalid fields")
    with transaction.atomic():
        lock(project)
        page=project.pages.select_for_update().filter(pk=page_id).first() if page_id else KnowledgePage(project=project)
        if not page: return error("Page not found",404)
        if page.archived: return error("This page is archived",403)
        if page_id and data.get("version")!=page.version: return error("Version conflict",409)
        title=data.get("title",page.title)
        body=data.get("body",page.body)
        if not isinstance(title,str) or not 0<len(title.strip())<=200 or not isinstance(body,str) or len(body)>BODY_LIMIT or "\x00" in title+body: return error("Invalid document")
        if data.get("parent_id") is not None:
            parent=project.pages.filter(pk=whole(data["parent_id"]),archived__isnull=True).first()
            if not parent or (page.pk and parent.pk in below(project,page)|{page.pk}): return error("Invalid parent page")
            page.parent=parent
        elif "parent_id" in data: page.parent=None
        tasks=None
        if "task_ids" in data:
            wanted={whole(t) for t in data["task_ids"]} if isinstance(data["task_ids"],list) and len(data["task_ids"])<=100 else {0}
            tasks=list(project.task_set.filter(pk__in=wanted))
            if len(tasks)!=len(wanted): return error("Invalid tasks")
        page.title=title.strip()
        page.body=body
        store(page,"Integration: "+token.name)
        if tasks is not None: page.tasks.set(tasks)
    return JsonResponse({"item":serialize(page)},status=200 if page_id else 201)
