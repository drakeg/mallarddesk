"""Help desk: queues for the team, and a form and a private page for customers without an account."""
import secrets
from datetime import timedelta
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe
from . import custom, files
from .models import Attachment, Comment, Project, SavedReply, Task, TaskEvent
from .views import projects, writable

# Per help desk and hour, so a flood of made-up requests stays small.
HOURLY_REQUESTS=40
HOURLY_REPLIES=30

def is_late():
    now=timezone.now()
    return Q(responded__isnull=True,respond_due__lt=now)|Q(waiting__isnull=True,resolve_due__lt=now)

def queue(request,project):
    everything=project.task_set.select_related("assignee")
    unsolved=everything.exclude(status="done")
    queues=[("open","All open",unsolved),("mine","Mine",unsolved.filter(assignee=request.user)),("unassigned","Unassigned",unsolved.filter(assignee=None)),
        ("late","Late",unsolved.filter(is_late())),("waiting","Waiting for customer",unsolved.filter(waiting__isnull=False)),("resolved","Resolved",everything.filter(status="done"))]
    chosen=request.GET.get("queue") if request.GET.get("queue") in [k for k,_,_ in queues] else "open"
    items=next(found for key,_,found in queues if key==chosen)
    q=request.GET.get("q","").strip()
    if q: items=items.filter(Q(title__icontains=q)|Q(description__icontains=q)|Q(customer__icontains=q)|Q(customer_email__icontains=q)|Q(comments__body__icontains=q)).distinct()
    from . import filters
    from .mail import Mailbox
    return render(request,"desk.html",{"mailbox":Mailbox.objects.filter(project=project).first(),**filters.context(request,project),"project":project,"write":writable(request.user,project),"queues":[(k,name,found.count()) for k,name,found in queues],"chosen":chosen,"query":q,
        "items":items.order_by("-completed" if chosen=="resolved" else "resolve_due","pk")[:200]})

class TargetsForm(forms.Form):
    """Hours until a first reply and a solution are due."""
    def __init__(self,*args,project,**kwargs):
        super().__init__(*args,**kwargs)
        for level,name in (("high","High"),("normal","Normal"),("low","Low")):
            for i,what in enumerate(("first reply","solution")):
                self.fields[f"{level}_{i}"]=forms.IntegerField(label=f"{name} priority: {what}",min_value=1,max_value=2000,initial=(project.targets or {}).get(level,[4,24])[i])
    def targets(self): return {level:[self.cleaned_data[f"{level}_0"],self.cleaned_data[f"{level}_1"]] for level in ("high","normal","low")}

@login_required
@require_POST
def settings(request,pk):
    from .manage import manages
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk,kind="desk")
    if not manages(request.user,project.space_id) or project.read_only: return HttpResponseForbidden()
    if "portal" in request.POST:
        project.portal="" if request.POST["portal"]=="off" else secrets.token_urlsafe(9)
        project.save(update_fields=["portal"])
        messages.success(request,"The request form is on." if project.portal else "The request form is off. Its old link no longer works.")
        return redirect("project_settings",pk=pk)
    form=TargetsForm(request.POST,project=project)
    if form.is_valid():
        project.targets=form.targets()
        project.save(update_fields=["targets"])
        messages.success(request,"Saved. New requests use these times.")
    else: messages.error(request,"Use whole hours from 1 to 2000.")
    return redirect("project_settings",pk=pk)

class RequestForm(forms.Form):
    customer=forms.CharField(label="Your name",max_length=120)
    customer_email=forms.EmailField(label="Your email")
    title=forms.CharField(label="What do you need help with?",max_length=200)
    description=forms.CharField(label="Details",max_length=20000,widget=forms.Textarea(attrs={"rows":7}))
    priority=forms.ChoiceField(label="How urgent is it?",choices=[("normal","I can keep working"),("high","I can't work"),("low","It can wait")])
    # People don't see this field, but programs that fill in every field do.
    website=forms.CharField(required=False)
    def __init__(self,*args,project,**kwargs):
        super().__init__(*args,**kwargs)
        self.own=[f for f in project.custom_fields.all() if f.ask]
        for field in self.own: self.fields[field.key]=custom.form_field(field,field.ask=="required")
        self.order_fields(["customer","customer_email","title","description",*(f.key for f in self.own),"priority"])

def team(project):
    return list(get_user_model().objects.filter(membership__space=project.space_id,membership__role__in=("owner","admin","member"),is_active=True))

def open_desk(code):
    project=Project.objects.select_related("space").filter(kind="desk",portal=code).exclude(portal="").first()
    if not project or project.read_only: raise Http404()
    return project

def articles(project): return project.pages.filter(public=True,archived__isnull=True)

@require_safe
def article(request,code,page_id):
    """A documentation page as customers read it: its words and files, and nothing about the team or its other pages."""
    from .markup import render as markdown
    project=open_desk(code)
    page=get_object_or_404(articles(project),pk=page_id)
    return render(request,"help_article.html",{"desk":project,"article":page,"html":markdown(page.body,project,False,page.title,public=code),
        "files":page.files.exclude(pk__in=files.used(page.body)).defer("data").order_by("name","pk")})

@require_safe
def article_file(request,code,file_id):
    project=open_desk(code)
    return files.serve(get_object_or_404(project.files,pk=file_id,page__in=articles(project)))

@never_cache
def portal(request,code):
    project=open_desk(code)
    q=request.GET.get("q","").strip()[:200]
    found=articles(project)
    context={"desk":project,"query":q,"has_articles":found.exists(),"articles":found.filter(Q(title__icontains=q)|Q(body__icontains=q)).order_by("title","pk").only("pk","title")[:50]}
    form=RequestForm(request.POST or None,project=project)
    if request.method=="POST" and form.is_valid():
        data=form.cleaned_data
        if data.pop("website"): return render(request,"help_form.html",{"desk":project,"sent":True})
        try: return receive(request,project,data,form,context)
        except files.FileProblem as problem: form.add_error(None,str(problem))
    return render(request,"help_form.html",{**context,"form":form})

def receive(request,project,data,form,context):
    from .mail import queue
    from .work import notify
    uploads=request.FILES.getlist("files")
    own={f:custom.to_keep(f,data.pop(f.key)) for f in form.own}
    with transaction.atomic():
        files.reserve(project,uploads,customer=True)
        Project.objects.select_for_update().get(pk=project.pk)
        if project.task_set.filter(reporter=None,created__gt=timezone.now()-timedelta(hours=1)).count()>=HOURLY_REQUESTS:
            form.add_error(None,"There are too many new requests right now. Please try again in an hour.")
            return render(request,"help_form.html",{**context,"form":form},status=429)
        task=Task(project=project,**data)
        custom.put(task,own)
        task.save()
        files.attach(uploads,task)
        TaskEvent.objects.create(task=task,action="Sent through the request form")
        queue(task,"received")
        notify(team(project),None,f"New request {task.label} {task.title}",task)
    return redirect(reverse("help_track",args=[task.track])+"?new=1")

def shown_files(task):
    """What the customer sent, and what was sent to them."""
    return task.files.filter(Q(comment=None)|Q(comment__public=True))

@require_safe
def track_file(request,code,file_id):
    task=get_object_or_404(Task,track=code,project__kind="desk")
    return files.serve(get_object_or_404(shown_files(task),pk=file_id))

@never_cache
def track(request,code):
    """What the customer sees: their own words, the replies sent to them and the status. Nothing internal."""
    task=get_object_or_404(Task.objects.select_related("project__space","assignee"),track=code,project__kind="desk")
    open_=not task.project.read_only
    typed=""
    if request.method=="POST":
        body=request.POST.get("body","").strip()
        if not open_: return HttpResponseForbidden()
        if "rating" in request.POST: return rate(task,request)
        uploads=request.FILES.getlist("files")
        if not (body or uploads) or len(body)>20000: messages.error(request,"Write a message of up to 20,000 characters.")
        else:
            try: return answer(task,body,uploads,request)
            except files.FileProblem as problem:
                messages.error(request,str(problem))
                typed=body
        if not typed: return redirect("help_track",code=code)
    return render(request,"help_track.html",{"desk":task.project,"request_item":task,"typed":typed,"ratings":Task.RATINGS,"answers":custom.shown(task,lambda field:field.ask),"files":task.files.filter(comment=None).defer("data").order_by("pk"),
        "comments":task.comments.filter(public=True).select_related("author").prefetch_related(Prefetch("files",Attachment.objects.defer("data").order_by("pk"))),"open":open_,"new":"new" in request.GET})

def rate(task,request):
    """The customer says how it went. They can change it while the request is resolved."""
    from .work import notify
    back=redirect(reverse("help_track",args=[task.track])+"#rating")
    rating,note=request.POST["rating"],request.POST.get("note","").strip()[:2000]
    if rating not in dict(Task.RATINGS):
        messages.error(request,"Choose Good or Not good.")
        return back
    with transaction.atomic():
        task=Task.objects.select_for_update(of=("self",)).select_related("project__space","assignee").get(pk=task.pk)
        if task.status!="done": messages.error(request,"You can rate this once it is resolved.")
        elif task.events.filter(action__startswith="Rated ",created__gt=timezone.now()-timedelta(hours=1)).count()>=5: messages.error(request,"You changed this a few times already. Please wait a little.")
        elif (rating,note)!=(task.rating,task.rating_note):
            task.rating,task.rating_note,task.rated=rating,note,timezone.now()
            task.save(update_fields=["rating","rating_note","rated","updated"])
            name=task.get_rating_display()
            TaskEvent.objects.create(task=task,action=f"Rated {name} by the customer")
            notify([task.assignee] if task.assignee else team(task.project),None,f"{task.customer or 'The customer'} rated {task.label} {name}",task)
    return back

def hear(task,body,uploads):
    """Adds what the customer wrote, on their page or by email. The task is locked and the files are checked."""
    from .work import notify
    said=Comment.objects.create(task=task,body=body,public=True,from_customer=True)
    files.attach(uploads,task,said)
    if task.waiting:
        # Time spent waiting for the customer doesn't count against the team.
        if task.resolve_due: task.resolve_due+=timezone.now()-task.waiting
        task.waiting=None
    if task.status=="done":
        task.status="todo"
        TaskEvent.objects.create(task=task,action="Opened again by the customer")
    task.save()
    notify([task.assignee] if task.assignee else team(task.project),None,f"{task.customer or 'The customer'} replied on {task.label} {task.title}",task)
    return said

def answer(task,body,uploads,request):
    code=task.track
    with transaction.atomic():
        files.reserve(task.project,uploads,customer=True)
        task=Task.objects.select_for_update(of=("self",)).select_related("project__space","assignee").get(pk=task.pk)
        if task.comments.filter(from_customer=True,created__gt=timezone.now()-timedelta(hours=1)).count()>=HOURLY_REPLIES:
            messages.error(request,"That's a lot of messages in one hour. Please wait a little.")
            return redirect("help_track",code=code)
        hear(task,body,uploads)
    return redirect("help_track",code=code)

class ReplyForm(forms.ModelForm):
    class Meta:
        model=SavedReply
        fields=["title","body"]
        labels={"title":"Name","body":"Text"}
        help_texts={"body":"{name}, {number} and {title} are filled in from the request."}
        widgets={"body":forms.Textarea(attrs={"rows":5,"maxlength":5000})}
    def clean_body(self):
        body=self.cleaned_data["body"]
        if len(body)>5000: raise forms.ValidationError("Use up to 5,000 characters.")
        return body

@login_required
def replies(request,pk):
    """The help desk's saved replies. Everyone who can answer can change them."""
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk,kind="desk")
    write=writable(request.user,project)
    form,wrong=ReplyForm(),None
    if request.method=="POST":
        if not write: return HttpResponseForbidden()
        number=request.POST.get("reply","")
        reply=get_object_or_404(project.replies,pk=number if number.isdecimal() and len(number)<19 else 0) if number else SavedReply(project=project)
        if "delete" in request.POST and reply.pk:
            reply.delete()
            messages.success(request,"Deleted.")
            return redirect("replies",pk=pk)
        sent=ReplyForm(request.POST,instance=reply)
        if sent.is_valid():
            sent.save()
            messages.success(request,"Saved.")
            return redirect("replies",pk=pk)
        if reply.pk: wrong=sent
        else: form=sent
    rows=[(r,wrong if wrong and wrong.instance.pk==r.pk else ReplyForm(instance=r,auto_id=f"r{r.pk}_%s")) for r in project.replies.all()]
    return render(request,"replies.html",{"project":project,"write":write,"form":form,"rows":rows,"wrong":wrong.instance.pk if wrong else None})
