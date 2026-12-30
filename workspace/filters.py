"""Searches and filters on a board, kept under a name for one person or for everyone in the project."""
from urllib.parse import urlencode
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponseForbidden, QueryDict
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST
from .custom import KEY
from .models import Membership, SavedFilter
from .views import projects, writable

KEYS=("assignee","due","epic","label","priority","q","scope","type","view")
MOST=30

def tidy(query):
    """Only what the board understands, always in the same order, so equal filters are equal text."""
    return urlencode([(k,query[k].strip()) for k in (*KEYS,*sorted(k for k in query if KEY.fullmatch(k))) if query.get(k,"").strip()])

def mine(user,project): return project.saved_filters.filter(Q(shared=True)|Q(user=user))

def may_delete(user,project,item):
    return item.user_id==user.pk or (item.shared and Membership.objects.filter(user=user,space=project.space_id,role__in=("owner","admin")).exists())

def context(request,project):
    now=tidy(request.GET)
    saved=list(mine(request.user,project))
    current=next((f for f in saved if f.query==now),None)
    return {"saved_filters":saved,"current_filter":current,"filter_query":now,"filter_deletable":bool(current) and not project.read_only and may_delete(request.user,project,current)}

@login_required
@require_POST
def save(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if project.read_only: return HttpResponseForbidden()
    write=writable(request.user,project)
    if request.POST.get("delete"):
        number=request.POST["delete"]
        item=get_object_or_404(mine(request.user,project),pk=number if number.isdecimal() and len(number)<19 else 0)
        if not may_delete(request.user,project,item): return HttpResponseForbidden()
        item.delete()
        messages.success(request,f"The filter “{item.name}” is deleted.")
        return redirect(reverse("board",args=[pk])+("?view=board" if project.desk else ""))
    query,name=tidy(QueryDict(request.POST.get("query","")[:1000])),request.POST.get("name","").strip()
    back=redirect(reverse("board",args=[pk])+"?"+query)
    shared=request.POST.get("shared")=="1"
    if shared and not write: return HttpResponseForbidden()
    if not 0<len(name)<=60 or len(query)>600: messages.error(request,"Type a name of up to 60 characters.")
    elif project.saved_filters.filter(user=request.user).count()>=MOST: messages.error(request,f"You have {MOST} filters here. Delete one first.")
    else: SavedFilter.objects.create(project=project,user=request.user,name=name,query=query,shared=shared)
    return back
