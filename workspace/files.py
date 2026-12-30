"""Files on pages, tasks and requests. They are kept in the database, so no storage service is needed."""
import re
from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST
from .models import Attachment, Space, TaskEvent
from .views import projects, writable

# Vercel refuses requests and responses above 4.5 MB.
FILE_LIMIT=4*1024*1024
SPACE_LIMIT=200*1024*1024
# What people without an account can add. The rest of the space stays free for the team.
CUSTOMER_LIMIT=100*1024*1024
CUSTOMER_HOURLY=25*1024*1024
COUNT_LIMIT=5
USED=re.compile(r"/knowledge/files/(\d{1,18})/")
# Only these open in the browser. Anything else, SVG and HTML included, is a download.
IMAGES=((b"\x89PNG\r\n\x1a\n","image/png"),(b"\xff\xd8\xff","image/jpeg"),(b"GIF87a","image/gif"),(b"GIF89a","image/gif"))

def image_type(data):
    """The type by the file's own first bytes. Its name and the browser's word don't count."""
    if data[:4]==b"RIFF" and data[8:12]==b"WEBP": return "image/webp"
    return next((kind for start,kind in IMAGES if data.startswith(start)),"")

def used(text): return {int(n) for n in USED.findall(text)}

def claim(page,user):
    """Files added while writing a new page move to it when it is published."""
    page.project.files.filter(page=None,author=user,pk__in=used(page.body)).update(page=page)

def tidy(project):
    """Drop day-old files of pages that were never published and that no draft uses."""
    old=project.files.filter(page=None,task=None,created__lt=timezone.now()-timedelta(days=1))
    if old.exists():
        kept=set()
        for body in project.drafts.values_list("body",flat=True): kept|=used(body)
        old.exclude(pk__in=kept).delete()

class FileProblem(Exception):
    """Says in a sentence why the files can't be kept."""

def clean_name(upload): return "".join(c for c in upload.name if c.isprintable()).strip()[-150:] or "file"

def reserve(project,uploads,customer=False):
    """Check the files that come with one message. Call it first in the transaction: it holds the workspace until the end."""
    if not uploads: return
    if len(uploads)>COUNT_LIMIT: raise FileProblem("Add up to 5 files at a time.")
    if any(not u.size for u in uploads): raise FileProblem("One of those files is empty.")
    size=sum(u.size for u in uploads)
    if size>FILE_LIMIT: raise FileProblem("Files can be up to 4 MB together. Send larger ones in separate messages.")
    Space.objects.select_for_update().get(pk=project.space_id)
    total=lambda items:items.aggregate(n=Sum("size"))["n"] or 0
    everything=Attachment.objects.filter(project__space=project.space_id)
    if total(everything)+size>SPACE_LIMIT: raise FileProblem("There is no room for more files right now." if customer else "This workspace has used its 200 MB for files. Delete some first.")
    if customer:
        theirs=everything.filter(task__isnull=False).filter(Q(comment=None)|Q(comment__from_customer=True))
        if total(theirs)+size>CUSTOMER_LIMIT or total(theirs.filter(created__gt=timezone.now()-timedelta(hours=1)))+size>CUSTOMER_HOURLY: raise FileProblem("There is no room for more files right now. You can send your message without them.")

def attach(uploads,task,comment=None,user=None):
    for upload in uploads:
        data=upload.read()
        Attachment.objects.create(project=task.project,task=task,comment=comment,author=user,name=clean_name(upload),kind=image_type(data),size=len(data),data=data)

def serve(item):
    response=HttpResponse(bytes(item.data),content_type=item.kind or "application/octet-stream")
    response["Content-Disposition"]=content_disposition_header(not item.kind,item.name)
    response["X-Content-Type-Options"]="nosniff"
    response["Content-Security-Policy"]="default-src 'none'; sandbox"
    response["Cache-Control"]="private, max-age=3600"
    return response

def save(project,page,user,upload):
    """Returns the new file, or a sentence that says why there is none."""
    if not upload: return "Choose a file first."
    if upload.size>FILE_LIMIT: return "That file is larger than 4 MB."
    if not upload.size: return "That file is empty."
    name=clean_name(upload)
    data=upload.read()
    with transaction.atomic():
        Space.objects.select_for_update().get(pk=project.space_id)
        tidy(project)
        if (Attachment.objects.filter(project__space=project.space_id).aggregate(n=Sum("size"))["n"] or 0)+len(data)>SPACE_LIMIT: return "This workspace has used its 200 MB for files. Delete some first."
        return Attachment.objects.create(project=project,page=page,author=user,name=name,kind=image_type(data),size=len(data),data=data)

@login_required
@require_POST
def add(request,pk):
    project=get_object_or_404(projects(request.user),pk=pk)
    if not writable(request.user,project): return HttpResponseForbidden()
    number=request.POST.get("page","")
    page=get_object_or_404(project.pages,pk=number if number.isdecimal() and len(number)<19 else 0,archived__isnull=True) if number else None
    result=save(project,page,request.user,request.FILES.get("file"))
    if request.GET.get("format")=="json":
        if isinstance(result,str): return JsonResponse({"error":result},status=400)
        return JsonResponse({"name":result.name,"image":bool(result.kind),"url":reverse("knowledge_file",args=[pk,result.pk])})
    if isinstance(result,str): messages.error(request,result)
    return redirect("knowledge_page",pk=pk,page_id=page.pk) if page else redirect("knowledge_index",pk=pk)

@login_required
@require_GET
def show(request,pk,file_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    # Until its page is published, a file belongs to the person who added it.
    item=project.files.filter(Q(page__isnull=False)|Q(task__isnull=False)|Q(author=request.user),pk=file_id).first()
    if not item: raise Http404()
    return serve(item)

@login_required
@require_POST
def remove(request,pk,file_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    item=get_object_or_404(project.files.defer("data").exclude(page=None,task=None),pk=file_id)
    if not writable(request.user,project) or (item.page and item.page.archived): return HttpResponseForbidden()
    if item.task_id:
        from .manage import manages
        # Anyone can take back their own file. Someone else's, a customer's too, takes an owner or admin.
        if item.author_id!=request.user.pk and not manages(request.user,project.space_id): return HttpResponseForbidden()
        TaskEvent.objects.create(task_id=item.task_id,actor=request.user,action=f"Deleted the file “{item.name}”"[:200])
    item.delete()
    messages.success(request,f"“{item.name}” is deleted.")
    if item.task_id: return redirect("edit",pk=pk,task_id=item.task_id)
    return redirect("knowledge_page",pk=pk,page_id=item.page_id)
