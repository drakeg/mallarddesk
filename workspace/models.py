from django.db import models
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
class Project(models.Model):
    space = models.ForeignKey(Space,on_delete=models.CASCADE)
    name = models.CharField(max_length=120)
    archived = models.DateTimeField(null=True,blank=True)
    def __str__(self): return self.name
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
class Task(models.Model):
    STATES = [("backlog","Backlog"),("todo","To do"),("doing","In progress"),("done","Done")]
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=10,choices=STATES,default="backlog")
    priority = models.CharField(max_length=10,choices=[("low","Low"),("normal","Normal"),("high","High")],default="normal")
    due = models.DateField(null=True,blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True)
    labels = models.CharField(max_length=250,blank=True)
    sprint = models.ForeignKey("Sprint",on_delete=models.SET_NULL,null=True,blank=True,related_name="tasks")
    position = models.PositiveIntegerField(default=0)
    updated = models.DateTimeField(auto_now=True)

class Installation(models.Model):
    initialized = models.BooleanField(default=False)

class SiteConfiguration(models.Model):
    name = models.CharField(max_length=120,default="MallardDesk")
    organization = models.CharField(max_length=120,blank=True)
    timezone = models.CharField(max_length=64,default="UTC")
    contact_email = models.EmailField(blank=True)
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
    # Empty while the page it was added to has not been published.
    page = models.ForeignKey(KnowledgePage,on_delete=models.CASCADE,null=True,blank=True,related_name="files")
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True)
    name = models.CharField(max_length=150)
    kind = models.CharField(max_length=20,blank=True)
    size = models.PositiveIntegerField()
    data = models.BinaryField()
    created = models.DateTimeField(auto_now_add=True)
