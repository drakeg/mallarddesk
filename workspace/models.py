import re
import secrets
from datetime import timedelta
from functools import cached_property
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.conf import settings
class Space(models.Model):
    name = models.CharField(max_length=120)
    archived = models.DateTimeField(null=True,blank=True)
    def __str__(self): return self.name
class Membership(models.Model):
    space = models.ForeignKey(Space,on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    role = models.CharField(max_length=10,choices=[("owner","Owner"),("admin","Admin"),("member","Member"),("viewer","Viewer")])
    class Meta:
        constraints = [models.UniqueConstraint(fields=["space","user"],name="unique_membership")]
def default_targets():
    """Hours to a first reply and to a solution, by priority."""
    return {"high":[1,8],"normal":[4,24],"low":[8,72]}
class Project(models.Model):
    KINDS = [("work","Project management"),("desk","Help desk")]
    space = models.ForeignKey(Space,on_delete=models.CASCADE)
    name = models.CharField(max_length=120)
    archived = models.DateTimeField(null=True,blank=True)
    kind = models.CharField(max_length=10,choices=KINDS,default="work",db_default="work")
    # The letters in MD-12, and the last number given out.
    key = models.CharField(max_length=10,blank=True,default="",db_default="")
    counter = models.PositiveBigIntegerField(default=0,db_default=0)
    # The secret part of the public request form's address. Empty while the form is off.
    portal = models.CharField(max_length=40,blank=True,default="",db_default="")
    targets = models.JSONField(default=default_targets,null=True)
    def __str__(self): return self.name
    @property
    def desk(self): return self.kind=="desk"
    @cached_property
    def board_columns(self):
        """The team's own columns, or the standard four."""
        return list(self.columns.all()) or [Column(name=name,category=key) for key,name in (Task.DESK_STATES if self.desk else Task.STATES)]
    @property
    def states(self): return [(c.key,c.name) for c in self.board_columns]
    def column(self,key):
        """The column with this key. A bare status, as the API sends it, stands for the first column that counts as it."""
        return next((c for c in self.board_columns if c.key==key),None) or (self.column_for(key) if key in dict(Task.STATES) else None)
    def column_for(self,status):
        """Where work with this status shows. Without a column of its own, that is the nearest one that means the same: open or done."""
        order=[k for k,_ in Task.STATES]
        return min((c for c in self.board_columns if (c.category=="done")==(status=="done")),key=lambda c:abs(order.index(c.category)-order.index(status)))
    def free_key(self):
        words=re.findall(r"[A-Z0-9]+",self.name.upper())
        base=("".join(w[0] for w in words)[:4] if len(words)>1 else "".join(words)[:4]).lstrip("0123456789")
        if len(base)<2: base="PRJ"
        taken=set(Project.objects.filter(space=self.space_id).exclude(pk=self.pk).values_list("key",flat=True))
        return next(k for k in (base+str(n or "") for n in range(len(taken)+2)) if k not in taken)
    def save(self,*args,**kwargs):
        if not self.key:
            self.key=self.free_key()
            if kwargs.get("update_fields") is not None: kwargs["update_fields"]=[*kwargs["update_fields"],"key"]
        super().save(*args,**kwargs)
    @property
    def read_only(self): return bool(self.archived or self.space.archived)
class Invitation(models.Model):
    """A link that lets one person join. Only its hash is kept, so it is shown once."""
    space = models.ForeignKey(Space,on_delete=models.CASCADE,related_name="invitations")
    role = models.CharField(max_length=10,choices=[("admin","Admin"),("member","Member"),("viewer","Viewer")],default="member")
    note = models.CharField(max_length=80,blank=True)
    token_hash = models.CharField(max_length=64,unique=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    expires_at = models.DateTimeField()
class Column(models.Model):
    """A board column. What it counts as is the status that reports, sprints, the API and connected apps go by."""
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="columns")
    name = models.CharField(max_length=40)
    category = models.CharField(max_length=10,choices=[("backlog","Backlog"),("todo","To do"),("doing","In progress"),("done","Done")])
    position = models.PositiveSmallIntegerField(default=0)
    limit = models.PositiveSmallIntegerField(null=True,blank=True)
    class Meta:
        ordering = ["position","pk"]
    @property
    def key(self): return str(self.pk) if self.pk else self.category
class CustomField(models.Model):
    """A field that a project adds to its own tasks or requests."""
    KINDS = [("text","Text"),("number","Number"),("date","Date"),("choice","Choice"),("check","Yes or no")]
    ASK = [("","Not asked"),("optional","Optional"),("required","Required")]
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="custom_fields")
    name = models.CharField(max_length=40)
    kind = models.CharField(max_length=10,choices=KINDS)
    options = models.JSONField(default=list,blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    # Whether customers fill it in on the request form.
    ask = models.CharField(max_length=10,choices=ASK,blank=True,default="")
    class Meta:
        ordering = ["position","pk"]
    @property
    def key(self): return f"f{self.pk}"
class Task(models.Model):
    STATES = [("backlog","Backlog"),("todo","To do"),("doing","In progress"),("done","Done")]
    DESK_STATES = [("backlog","New"),("todo","Open"),("doing","In progress"),("done","Resolved")]
    TYPES = [("epic","Epic"),("story","Story"),("task","Task"),("bug","Bug"),("subtask","Subtask"),("request","Request")]
    RATINGS = [("good","Good"),("bad","Not good")]
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=10,choices=STATES,default="backlog")
    priority = models.CharField(max_length=10,choices=[("low","Low"),("normal","Normal"),("high","High")],default="normal")
    due = models.DateField(null=True,blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True)
    labels = models.CharField(max_length=250,blank=True)
    sprint = models.ForeignKey("Sprint",on_delete=models.SET_NULL,null=True,blank=True,related_name="tasks")
    # When it joined that sprint, for the burndown.
    sprinted = models.DateTimeField(null=True,blank=True,editable=False)
    # Empty in a project with the standard columns, or for the first column of its status.
    column = models.ForeignKey(Column,on_delete=models.SET_NULL,null=True,blank=True,related_name="tasks")
    position = models.PositiveIntegerField(default=0)
    updated = models.DateTimeField(auto_now=True)
    number = models.PositiveBigIntegerField(default=0,db_default=0,editable=False)
    type = models.CharField(max_length=10,choices=TYPES,default="task",db_default="task")
    # A story's epic, or the work item that a subtask is part of.
    parent = models.ForeignKey("self",on_delete=models.SET_NULL,null=True,blank=True,related_name="children")
    points = models.PositiveSmallIntegerField(null=True,blank=True)
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True,related_name="reported")
    created = models.DateTimeField(default=timezone.now,null=True,editable=False)
    completed = models.DateTimeField(null=True,blank=True,editable=False)
    # Help desk requests only.
    customer = models.CharField(max_length=120,blank=True,default="",db_default="")
    customer_email = models.EmailField(blank=True,default="",db_default="")
    track = models.CharField(max_length=43,null=True,unique=True,editable=False)
    waiting = models.DateTimeField(null=True,blank=True,editable=False)
    respond_due = models.DateTimeField(null=True,editable=False)
    resolve_due = models.DateTimeField(null=True,editable=False)
    responded = models.DateTimeField(null=True,editable=False)
    # What the customer thought of it, asked once it is resolved.
    rating = models.CharField(max_length=4,choices=RATINGS,blank=True,default="",db_default="",editable=False)
    rating_note = models.TextField(blank=True,default="",db_default="",editable=False)
    rated = models.DateTimeField(null=True,editable=False)
    # Values of the project's own fields, as {"f12": value}. See custom.py.
    custom = models.JSONField(null=True,blank=True,default=dict,editable=False)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["project","number"],condition=Q(number__gt=0),name="unique_task_number")]
    @property
    def label(self): return f"{self.project.key}-{self.number}"
    def get_status_display(self):
        if self.waiting and self.status!="done": return "Waiting for customer"
        return self.place.name
    @property
    def place(self):
        """The column it is in."""
        own=next((c for c in self.project.board_columns if c.pk and c.pk==self.column_id and c.category==self.status),None)
        return own or self.project.column_for(self.status)
    def put(self,column): self.status,self.column=column.category,column if column.pk else None
    @classmethod
    def from_db(cls,db,names,values):
        task=super().from_db(db,names,values)
        task._sprint=task.__dict__.get("sprint_id")
        return task
    @property
    def late(self):
        """Why this request has missed a target, if it has."""
        now=timezone.now()
        if self.status=="done": return ""
        if not self.responded and self.respond_due and self.respond_due<now: return "First reply is late"
        return "Late" if not self.waiting and self.resolve_due and self.resolve_due<now else ""
    def save(self,*args,**kwargs):
        fields=kwargs.get("update_fields")
        if (self.status=="done")!=bool(self.completed):
            # Seen by mail.py, which tells the customer.
            self._solved=self.status=="done"
            self.completed=timezone.now() if self.status=="done" else None
            if fields is not None and "status" in fields: fields=[*fields,"completed"]
        if self.column_id and self.column.category!=self.status:
            self.column=None
            if fields is not None and "status" in fields: fields=[*fields,"column"]
        if "sprint_id" in self.__dict__ and self.sprint_id!=getattr(self,"_sprint",None):
            self.sprinted=timezone.now() if self.sprint_id else None
            self._sprint=self.sprint_id
            if fields is not None and "sprint" in fields: fields=[*fields,"sprinted"]
        if fields is not None: kwargs["update_fields"]=fields
        if self.number or fields is not None: return super().save(*args,**kwargs)
        with transaction.atomic():
            project=Project.objects.select_for_update().get(pk=self.project_id)
            Project.objects.filter(pk=project.pk).update(counter=F("counter")+1)
            self.number=project.counter+1
            self.position=self.position or self.number
            if project.desk:
                self.type="request"
                self.track=self.track or secrets.token_urlsafe(32)
                self.created=self.created or timezone.now()
                first,solve=(project.targets or default_targets())[self.priority]
                self.respond_due,self.resolve_due=self.created+timedelta(hours=first),self.created+timedelta(hours=solve)
            super().save(*args,**kwargs)

class Installation(models.Model):
    initialized = models.BooleanField(default=False)

class SiteConfiguration(models.Model):
    name = models.CharField(max_length=120,default="MallardDesk")
    organization = models.CharField(max_length=120,blank=True)
    timezone = models.CharField(max_length=64,default="UTC")
    contact_email = models.EmailField(blank=True)
    private_webhooks = models.BooleanField(default=False,db_default=False)
    def __str__(self):
        return self.name

class TaskEvent(models.Model):
    task = models.ForeignKey(Task,on_delete=models.CASCADE,related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True)
    action = models.CharField(max_length=200)
    created = models.DateTimeField(auto_now_add=True)

# Integration models are defined separately to keep public API logic isolated.
from .ecosystem import IntegrationToken, ExternalReference
from .connect import ConnectCode

class KnowledgePage(models.Model):
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="pages")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    updated = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)
    parent = models.ForeignKey("self",on_delete=models.SET_NULL,null=True,blank=True,related_name="children")
    # Archiving a page takes the pages under it along, all with the same time.
    archived = models.DateTimeField(null=True,blank=True)
    tasks = models.ManyToManyField(Task,blank=True,related_name="pages")
    template = models.BooleanField(default=False,db_default=False)
    # In the help center: anyone with the help desk's link can read it.
    public = models.BooleanField(default=False,db_default=False)

class KnowledgeRevision(models.Model):
    page = models.ForeignKey(KnowledgePage,on_delete=models.CASCADE,related_name="revisions")
    version = models.PositiveIntegerField()
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    author = models.CharField(max_length=150)
    # The database default lets the previous release keep saving while a new one is deployed.
    note = models.CharField(max_length=100,blank=True,default="",db_default="")
    created = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["page","version"],name="unique_knowledge_revision")]

class Sprint(models.Model):
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="sprints")
    name = models.CharField(max_length=120)
    goal = models.TextField(blank=True)
    starts = models.DateField()
    ends = models.DateField()
    state = models.CharField(max_length=10,choices=[("planned","Planned"),("active","Active"),("closed","Closed")],default="planned")
    started = models.DateTimeField(null=True,blank=True,editable=False)
    closed = models.DateTimeField(null=True,blank=True,editable=False)
    # What was planned when it started, as {"points":…,"items":…}.
    committed = models.JSONField(null=True,blank=True,editable=False)
    # Kept when it is completed, because unfinished work then moves on: [points, joined, finished] for each item.
    record = models.JSONField(null=True,blank=True,editable=False)
    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(ends__gte=models.F("starts")),name="sprint_valid_dates")]

class KnowledgeDraft(models.Model):
    """Unpublished words that only their author sees. Each person has at most one per page."""
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="drafts")
    page = models.ForeignKey(KnowledgePage,on_delete=models.CASCADE,null=True,blank=True,related_name="drafts")
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    parent = models.ForeignKey(KnowledgePage,on_delete=models.SET_NULL,null=True,blank=True,related_name="+")
    # The version of the page that the draft was written against.
    version = models.PositiveIntegerField(default=1)
    updated = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["page","author"],name="one_draft_each")]

class Attachment(models.Model):
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="files")
    # On a task or request, a file came with a comment, or with the request itself.
    task = models.ForeignKey(Task,on_delete=models.CASCADE,null=True,blank=True,related_name="files")
    comment = models.ForeignKey("Comment",on_delete=models.CASCADE,null=True,blank=True,related_name="files")
    # Empty on those, and while the page it was added to has not been published.
    page = models.ForeignKey(KnowledgePage,on_delete=models.CASCADE,null=True,blank=True,related_name="files")
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True)
    name = models.CharField(max_length=150)
    kind = models.CharField(max_length=20,blank=True)
    size = models.PositiveIntegerField()
    data = models.BinaryField()
    created = models.DateTimeField(auto_now_add=True)

class TaskLink(models.Model):
    KINDS = [("blocks","blocks"),("relates","relates to"),("duplicates","duplicates")]
    source = models.ForeignKey(Task,on_delete=models.CASCADE,related_name="links_out")
    target = models.ForeignKey(Task,on_delete=models.CASCADE,related_name="links_in")
    kind = models.CharField(max_length=10,choices=KINDS)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["source","target","kind"],name="unique_task_link")]

class Comment(models.Model):
    """On a work item, a request or a page."""
    task = models.ForeignKey(Task,on_delete=models.CASCADE,null=True,blank=True,related_name="comments")
    page = models.ForeignKey(KnowledgePage,on_delete=models.CASCADE,null=True,blank=True,related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True)
    body = models.TextField()
    # On a request, a comment is a note for the team unless it was sent to the customer or came from them.
    public = models.BooleanField(default=False)
    from_customer = models.BooleanField(default=False)
    # The connected app that wrote it, and that app's own number for it, so a repeated call adds nothing.
    app = models.CharField(max_length=100,blank=True,default="",db_default="")
    external_id = models.CharField(max_length=160,blank=True,default="",db_default="")
    created = models.DateTimeField(auto_now_add=True)
    @property
    def post(self):
        """How it travelled by email, if it did, for the line above it."""
        mail=next(iter(self.mails.all()),None)
        if not mail: return ""
        if mail.kind=="in": return "By email"
        return "Email not delivered" if mail.problem and mail.ended else "Emailed" if mail.sent else "Email waiting"
    class Meta:
        ordering = ["created","pk"]
        constraints = [models.CheckConstraint(condition=Q(task__isnull=False,page__isnull=True)|Q(task__isnull=True,page__isnull=False),name="comment_on_one_thing")]

class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE,related_name="notifications")
    text = models.CharField(max_length=300)
    url = models.CharField(max_length=200)
    read = models.BooleanField(default=False)
    # Sent by email too, or given up on.
    emailed = models.BooleanField(default=False,db_default=False)
    created = models.DateTimeField(auto_now_add=True)

class SavedFilter(models.Model):
    """A search and filters on a project's board, under a name."""
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="saved_filters")
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    name = models.CharField(max_length=60)
    query = models.CharField(max_length=600)
    shared = models.BooleanField(default=False)
    class Meta:
        ordering = ["name","pk"]

class SavedReply(models.Model):
    """Words a help desk uses often."""
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name="replies")
    title = models.CharField(max_length=80)
    body = models.TextField()
    class Meta:
        ordering = ["title","pk"]

from .webhooks import Webhook, WebhookEvent
from .mail import Mailbox, Mail
from .post import Postbox, MailChoice, ResetRequest
from .backup import Restore
