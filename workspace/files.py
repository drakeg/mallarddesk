"""Files on documentation pages. They are kept in the database, so no storage service is needed."""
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
from .models import Attachment, Space
from .views import projects, writable

# Vercel refuses requests and responses above 4.5 MB.
FILE_LIMIT=4*1024*1024
SPACE_LIMIT=200*1024*1024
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
    old=project.files.filter(page=None,created__lt=timezone.now()-timedelta(days=1))
    if old.exists():
        kept=set()
        for body in project.drafts.values_list("body",flat=True): kept|=used(body)
        old.exclude(pk__in=kept).delete()

def save(project,page,user,upload):
    """Returns the new file, or a sentence that says why there is none."""
    if not upload: return "Choose a file first."
    if upload.size>FILE_LIMIT: return "That file is larger than 4 MB."
    if not upload.size: return "That file is empty."
    name="".join(c for c in upload.name if c.isprintable()).strip()[-150:] or "file"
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
    item=project.files.filter(Q(page__isnull=False)|Q(author=request.user),pk=file_id).first()
    if not item: raise Http404()
    response=HttpResponse(bytes(item.data),content_type=item.kind or "application/octet-stream")
    response["Content-Disposition"]=content_disposition_header(not item.kind,item.name)
    response["X-Content-Type-Options"]="nosniff"
    response["Content-Security-Policy"]="default-src 'none'; sandbox"
    response["Cache-Control"]="private, max-age=3600"
    return response

@login_required
@require_POST
def remove(request,pk,file_id):
    project=get_object_or_404(projects(request.user),pk=pk)
    item=get_object_or_404(project.files.defer("data"),pk=file_id,page__isnull=False)
    if not writable(request.user,project) or item.page.archived: return HttpResponseForbidden()
    item.delete()
    messages.success(request,f"“{item.name}” is deleted.")
    return redirect("knowledge_page",pk=pk,page_id=item.page_id)
