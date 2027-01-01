"""Tenant-scoped, optional machine API for independent ecosystem clients."""
import hashlib
import json
import secrets
from datetime import date, timedelta
from django.db import models, transaction, IntegrityError
from django.db.models import Q, F
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from .models import Space, Membership, Project, Task, TaskEvent

class IntegrationToken(models.Model):
    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="integration_tokens")
    name = models.CharField(max_length=100)
    token_hash = models.CharField(max_length=64, unique=True)
    scopes = models.CharField(max_length=255, default="tasks:read")
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    # Connected apps stay connected while they are in use.
    renews = models.BooleanField(default=False)
    window_started = models.DateTimeField(null=True, blank=True)
    window_count = models.PositiveIntegerField(default=0)

class ExternalReference(models.Model):
    """No cross-app credentials or implicit shared tenant identifiers."""
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="external_references")
    provider = models.CharField(max_length=30)
    external_id = models.CharField(max_length=160)
    external_url = models.URLField(blank=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["task", "provider", "external_id"], name="unique_task_external_reference")]

TOKEN_LIFETIME = timedelta(days=90)
ARCHIVED = "This is archived in MallardDesk. Restore it there first"

def create_integration_token(space, name, scopes, created_by, renews=False):
    raw = "ws_" + secrets.token_urlsafe(36)
    token = IntegrationToken.objects.create(space=space, name=name, scopes=",".join(sorted(set(scopes))),
                                            created_by=created_by, renews=renews, expires_at=timezone.now()+TOKEN_LIFETIME, token_hash=hashlib.sha256(raw.encode()).hexdigest())
    return token, raw

def error(message, status=400):
    return JsonResponse({"error": message}, status=status)

def authenticate(request, scope):
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    raw = header.removeprefix("Bearer ")
    if not raw or len(raw) > 256:
        return None
    digest = hashlib.sha256(raw.encode()).hexdigest()
    token = IntegrationToken.objects.select_related("space").filter(token_hash=digest, revoked_at__isnull=True).first()
    if not token or scope not in token.scopes.split(","):
        return None
    now=timezone.now()
    with transaction.atomic():
        token=IntegrationToken.objects.select_for_update().get(pk=token.pk)
        if token.revoked_at or (token.expires_at and token.expires_at <= now):
            return None
        if not token.window_started or token.window_started <= now-timedelta(minutes=1):
            token.window_started=now
            token.window_count=0
        if token.window_count >= 120:
            return error("Rate limit exceeded",429)
        token.window_count+=1
        token.last_used_at=now
        if token.renews and token.expires_at:
            token.expires_at=now+TOKEN_LIFETIME
        token.save(update_fields=["window_started","window_count","last_used_at","expires_at"])
    from .webhooks import running
    state=running.get()
    # An app's regular calls also give undelivered events another try.
    if state: state.update(token=token.pk,due=True)
    return token

def read(request, limit=262144):
    """The JSON that was sent, or the answer that says what is wrong with it."""
    if len(request.body) > limit: return None, error("Request too large", 413)
    try:
        return json.loads(request.body), None
    except (ValueError, UnicodeDecodeError):
        return None, error("Invalid JSON")

def whole(value):
    """An ID sent as a string or a number, or 0."""
    text = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    return int(text) if text.isascii() and text.isdecimal() and len(text) < 19 else 0

PROVIDERS = ("paperclip", "tickets", "github")

def valid_reference(ref):
    external_id, url = ref.get("external_id"), ref.get("url")
    return (isinstance(external_id, str) and 0 < len(external_id) <= 160 and
            isinstance(url, str) and len(url) <= 200 and (not url or url.startswith("https://")))

def own_values(task):
    from .custom import rows
    return {field.name: value for field, value in rows(task)}

ORDER = {"before_id", "after_id"}
EXTRA = {"type", "points", "parent_id", "sprint_id", "fields", "assignee_id", "due"} | ORDER

def neighbor(body, project, task):
    """The task that this one goes in front of or behind, and what is wrong, if anything."""
    given = ORDER & set(body)
    if not given: return None, ""
    if len(given) > 1: return None, "Send before_id or after_id, not both"
    found = project.task_set.filter(pk=whole(body[given.pop()])).exclude(pk=task.pk).first()
    return found, "" if found else "There is no other task with that ID in this project"

def reorder(body, project, task, other):
    from .views import rank
    if "before_id" in body: rank(project, task, before=str(other.pk))
    else: rank(project, task, after=other)

def place(body, project, task):
    """Puts type, points, parent and the project's own fields on a task that isn't saved yet. Returns what is wrong, if anything."""
    from .custom import from_api, put
    from .views import misplaced
    if project.desk and (body.get("type", "request") != "request" or {"points", "parent_id", "sprint_id"} & set(body)):
        return "Requests have no type, points, parent or sprint"
    kind, parent = body.get("type", task.type), task.parent
    if not project.desk and (not isinstance(kind, str) or kind not in dict(Task.TYPES[:-1])):
        return "Invalid type"
    if "points" in body:
        points = body["points"]
        if points is not None and (type(points) is not int or not 0 <= points <= 999): return "Invalid points"
        task.points = points
    if "parent_id" in body:
        number, parent = body["parent_id"], None
        if number is not None:
            if type(number) not in (int, str) or not str(number).isascii() or not str(number).isdecimal() or len(str(number)) > 18: return "Invalid parent"
            parent = project.task_set.filter(pk=number).exclude(pk=task.pk).first()
            if not parent: return "Parent not found in this project"
    if not project.desk and {"type", "parent_id"} & set(body):
        wrong = misplaced(task, kind, parent)
        if wrong: return wrong
        task.type, task.parent = kind, parent
        # Epics are never in a sprint, and subtasks go with what they are part of.
        if kind == "epic": task.sprint = None
        elif kind == "subtask": task.sprint = parent.sprint
    if "sprint_id" in body:
        sprint = None
        if body["sprint_id"] is not None:
            if task.type in ("epic", "subtask"): return "Only stories, tasks and bugs go in a sprint"
            sprint = project.sprints.filter(pk=whole(body["sprint_id"])).first()
            if not sprint: return "Sprint not found in this project"
        # A completed sprint keeps what it had.
        if sprint != task.sprint and "closed" in (sprint and sprint.state, task.sprint and task.sprint.state): return "That sprint is completed"
        if task.type != "subtask": task.sprint = sprint
    if "assignee_id" in body:
        from .views import people
        person = None
        if body["assignee_id"] is not None:
            person = people(project).filter(pk=whole(body["assignee_id"])).first()
            if not person: return "That person isn't in this workspace. List its members to find the ID"
        task.assignee = person
    if "due" in body:
        day = body["due"]
        if day is not None:
            try: day = date.fromisoformat(day) if isinstance(day, str) and len(day) == 10 else None
            except ValueError: day = None
            if not day: return "Invalid due. Send a date such as 2027-01-15, or null"
        task.due = day
    if "fields" in body:
        values, wrong = from_api(project, body["fields"])
        if wrong: return wrong
        put(task, values)
    return ""

def serialize_task(task):
    return {"id": str(task.pk), "project_id": str(task.project_id), "title": task.title,
            "description": task.description, "status": task.status, "column": task.place.name, "priority": task.priority,
            "fields": own_values(task),
            "key": task.label, "type": task.type, "points": task.points, "parent_id": str(task.parent_id) if task.parent_id else None,
            "sprint_id": str(task.sprint_id) if task.sprint_id else None,
            "assignee_id": str(task.assignee_id) if task.assignee_id else None,
            "due": task.due.isoformat() if task.due else None, "position": task.position,
            "updated_at": task.updated.isoformat(),
            "references": [{"provider": r.provider, "external_id": r.external_id, "url": r.external_url} for r in task.external_references.all()]}

@csrf_exempt
@require_http_methods(["GET", "POST"])
def tasks_api(request):
    required = "tasks:write" if request.method == "POST" else "tasks:read"
    token = authenticate(request, required)
    if isinstance(token,JsonResponse):
        token["Retry-After"]="60"
        return token
    if not token:
        return error("Unauthorized", 401)
    if request.method == "GET":
        try:
            limit=int(request.GET.get("limit",100))
            # In backlog order the place to go on from is a position and an ID.
            spot,_,after=request.GET.get("after","0").rpartition(".")
            spot,after=int(spot or 0),int(after)
            if not 1 <= limit <= 100 or not 0 <= after < 10**18 or not 0 <= spot < 10**9: raise ValueError()
        except ValueError:
            return error("Invalid pagination")
        tasks=Task.objects.select_related("project").prefetch_related("project__columns","project__custom_fields").filter(project__space=token.space)
        ordered="order" in request.GET
        if ordered and (request.GET["order"]!="backlog" or "project_id" not in request.GET): return error("Use order=backlog together with project_id")
        tasks=tasks.filter(Q(position__gt=spot)|Q(position=spot,pk__gt=after)) if ordered else tasks.filter(pk__gt=after)
        if "assignee_id" in request.GET:
            wanted=request.GET["assignee_id"]
            if wanted!="none" and not whole(wanted): return error("Invalid assignee")
            tasks=tasks.filter(assignee=None if wanted=="none" else whole(wanted))
        if "status" in request.GET:
            status=request.GET["status"]
            if status not in dict(Task.STATES): return error("Invalid status")
            tasks=tasks.filter(status=status)
        if "project_id" in request.GET:
            try: tasks=tasks.filter(project_id=int(request.GET["project_id"]))
            except ValueError: return error("Invalid project")
        if "sprint_id" in request.GET:
            wanted=request.GET["sprint_id"]
            if wanted!="none" and not whole(wanted): return error("Invalid sprint")
            tasks=tasks.filter(sprint=None if wanted=="none" else whole(wanted))
        if "provider" in request.GET:
            linked=ExternalReference.objects.filter(provider=request.GET["provider"])
            if "external_id" in request.GET: linked=linked.filter(external_id=request.GET["external_id"])
            tasks=tasks.filter(pk__in=linked.values("task_id"))
        if "updated_since" in request.GET:
            try: since=parse_datetime(request.GET["updated_since"])
            except ValueError: since=None
            if not since or timezone.is_naive(since): return error("Invalid updated_since")
            tasks=tasks.filter(updated__gte=since)
        items=list(tasks.prefetch_related("external_references").order_by(*(["position"] if ordered else []),"pk")[:limit+1])
        last=items[limit-1] if len(items)>limit else None
        return JsonResponse({"version":"1","items":[serialize_task(t) for t in items[:limit]],"next_after":None if not last else f"{last.position}.{last.pk}" if ordered else str(last.pk)})
    if len(request.body)>262144: return error("Request too large",413)
    try:
        body = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return error("Invalid JSON")
    if not isinstance(body, dict) or set(body) - {"project_id", "title", "description", "status", "priority", "reference"} - EXTRA:
        return error("Unsupported fields")
    try:
        project = Project.objects.get(pk=body.get("project_id"), space=token.space)
    except (Project.DoesNotExist, ValueError, TypeError):
        return error("Task not found. List the project's tasks to find its number.", 404)
    if project.read_only:
        return error(ARCHIVED, 403)
    title = body.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        return error("Invalid title")
    status, priority = body.get("status", "backlog"), body.get("priority", "normal")
    description = body.get("description", "")
    if not isinstance(status,str) or status not in dict(Task.STATES) or priority not in ("low", "normal", "high") or not isinstance(description, str) or len(description) > 100000:
        return error("Invalid task fields")
    ref = body.get("reference")
    if ref is not None and (not isinstance(ref, dict) or set(ref) != {"provider", "external_id", "url"} or
                            ref.get("provider") not in PROVIDERS or not valid_reference(ref)):
        return error("Invalid reference")
    task = Task(project=project, title=title.strip(), description=description, status=status, priority=priority)
    with transaction.atomic():
        if ref or {"sprint_id", *ORDER} & set(body):
            Project.objects.select_for_update().get(pk=project.pk)
        wrong = place(body, project, task)
        other, lost = neighbor(body, project, task)
        wrong = wrong or lost
        if wrong:
            return error(wrong)
        if ref:
            existing = Task.objects.filter(project=project, external_references__provider=ref["provider"],
                                           external_references__external_id=ref["external_id"]).first()
            if existing:
                return JsonResponse({"version": "1", "item": serialize_task(existing), "replayed": True})
        task.save()
        if other: reorder(body, project, task, other)
        if task.assignee: told(task, token)
        if ref:
            ExternalReference.objects.create(task=task, provider=ref["provider"], external_id=ref["external_id"], external_url=ref["url"])
        TaskEvent.objects.create(task=task, action=f"Created via {token.name}")
    return JsonResponse({"version": "1", "item": serialize_task(task)}, status=201)

def told(task, token):
    from .work import notify
    notify([task.assignee], None, f"{token.name} assigned you {task.label} {task.title}", task)

@csrf_exempt
@require_http_methods(["GET"])
def members_api(request):
    """Who can be assigned work. Email addresses stay private."""
    token = authenticate(request, "tasks:read")
    if isinstance(token, JsonResponse):
        token["Retry-After"] = "60"
        return token
    if not token:
        return error("Unauthorized", 401)
    after = request.GET.get("after", "0")
    if not after.isascii() or not after.isdecimal() or len(after) > 18: return error("Invalid cursor")
    found = list(Membership.objects.filter(space=token.space, user__is_active=True, user__gt=after).select_related("user").order_by("user")[:101])
    return JsonResponse({"version": "1", "items": [{"id": str(m.user_id), "username": m.user.username, "name": m.user.get_full_name(), "role": m.role} for m in found[:100]],
                         "next_after": str(found[99].user_id) if len(found) > 100 else None})

@csrf_exempt
@require_http_methods(["GET", "PATCH"])
def task_api(request, task_id):
    token = authenticate(request, "tasks:write" if request.method == "PATCH" else "tasks:read")
    if isinstance(token,JsonResponse):
        token["Retry-After"]="60"
        return token
    if not token:
        return error("Unauthorized", 401)
    task = Task.objects.filter(pk=task_id, project__space=token.space).prefetch_related("external_references").first()
    if not task:
        return error("Task not found. List the project's tasks to find its number.", 404)
    if request.method == "GET":
        return JsonResponse({"version": "1", "item": serialize_task(task)})
    if len(request.body)>262144: return error("Request too large",413)
    try:
        body=json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return error("Invalid JSON")
    if not isinstance(body, dict) or not body or set(body) - {"status", "title", "description", "priority"} - EXTRA:
        return error("Unsupported fields")
    if "status" in body and (not isinstance(body["status"],str) or body["status"] not in dict(Task.STATES)):
        return error("Invalid status")
    if "priority" in body and body["priority"] not in ("low", "normal", "high"):
        return error("Invalid priority")
    if "title" in body and (not isinstance(body["title"], str) or not 0 < len(body["title"].strip()) <= 200):
        return error("Invalid title")
    if "description" in body and (not isinstance(body["description"], str) or len(body["description"]) > 100000):
        return error("Invalid description")
    with transaction.atomic():
        # Held first, as planning does, so that a sprint can't be completed meanwhile.
        if {"sprint_id", *ORDER} & set(body): Project.objects.select_for_update().get(pk=task.project_id)
        task=Task.objects.select_for_update().get(pk=task.pk)
        expected=request.headers.get("If-Unmodified-Since-Version")
        if expected and expected != task.updated.isoformat():
            return error("Task changed; reload before updating",409)
        assigned=task.assignee_id
        wrong=place(body,task.project,task)
        other,lost=neighbor(body,task.project,task)
        wrong=wrong or lost
        if wrong: return error(wrong)
        if other: reorder(body,task.project,task,other)
        # As in the app, a new place in the order alone is not a change to the task.
        if set(body)<=ORDER: return JsonResponse({"version": "1", "item": serialize_task(task)})
        plain=[k for k in body if k not in EXTRA]
        for k in plain:
            setattr(task,k,body[k].strip() if k=="title" else body[k])
        task.save(update_fields=[*plain,"type","points","parent","sprint","custom","assignee","due","updated"])
        if {"type","parent_id","sprint_id"} & set(body): task.children.filter(type="subtask").update(sprint=task.sprint)
        if task.assignee_id and task.assignee_id!=assigned: told(task,token)
        TaskEvent.objects.create(task=task,action=f"Updated via {token.name}")
    return JsonResponse({"version": "1", "item": serialize_task(task)})

@csrf_exempt
@require_http_methods(["PUT", "DELETE"])
def task_reference_api(request, task_id, provider):
    """Link a task to one record in another service, or remove that link."""
    token = authenticate(request, "tasks:write")
    if isinstance(token, JsonResponse):
        token["Retry-After"] = "60"
        return token
    if not token:
        return error("Unauthorized", 401)
    if provider not in PROVIDERS:
        return error("Unknown provider", 404)
    ref = None
    if request.method == "PUT":
        if len(request.body) > 4096: return error("Request too large", 413)
        try:
            ref = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            return error("Invalid JSON")
        if not isinstance(ref, dict) or set(ref) != {"external_id", "url"} or not valid_reference(ref):
            return error("Invalid reference")
    with transaction.atomic():
        # Lock the workspace so two requests can't link the same record twice.
        Space.objects.select_for_update().get(pk=token.space.pk)
        task = Task.objects.select_for_update().filter(pk=task_id, project__space=token.space).first()
        if not task:
            return error("Task not found. List the project's tasks to find its number.", 404)
        links = ExternalReference.objects.filter(provider=provider)
        if ref and links.filter(task__project__space=token.space, external_id=ref["external_id"]).exclude(task=task).exists():
            return error("Already linked to another task", 409)
        links.filter(task=task).delete()
        if ref:
            ExternalReference.objects.create(task=task, provider=provider, external_id=ref["external_id"], external_url=ref["url"])
        task.save(update_fields=["updated"])
        TaskEvent.objects.create(task=task, action=(f"Linked to {ref['external_id']} via {token.name}" if ref else f"Unlinked from {provider} via {token.name}")[:200])
    return JsonResponse({"version": "1", "item": serialize_task(task)})

def serialize_comment(comment):
    return {"id": str(comment.pk), "task_id": str(comment.task_id), "body": comment.body, "author": comment.author.username if comment.author else None,
            "app": comment.app or None, "external_id": comment.external_id or None, "public": comment.public, "from_customer": comment.from_customer,
            "created_at": comment.created.isoformat(), "files": [{"id": str(f.pk), "name": f.name, "size": f.size} for f in comment.files.all()]}

@csrf_exempt
@require_http_methods(["GET", "POST"])
def comments_api(request, task_id):
    """The comments on a task, or the conversation of a request."""
    from .models import Attachment, Comment
    from .work import COMMENT_LIMIT, spread_word
    token = authenticate(request, "tasks:write" if request.method == "POST" else "tasks:read")
    if isinstance(token, JsonResponse):
        token["Retry-After"] = "60"
        return token
    if not token:
        return error("Unauthorized", 401)
    task = Task.objects.select_related("project__space").filter(pk=task_id, project__space=token.space).first()
    if not task:
        return error("Task not found", 404)
    if request.method == "GET":
        after = request.GET.get("after", "0")
        if not after.isascii() or not after.isdecimal() or len(after) > 18: return error("Invalid cursor")
        files = models.Prefetch("files", Attachment.objects.defer("data").order_by("pk"))
        found = list(task.comments.filter(pk__gt=after).select_related("author").prefetch_related(files).order_by("pk")[:101])
        return JsonResponse({"version": "1", "items": [serialize_comment(c) for c in found[:100]], "next_after": str(found[99].pk) if len(found) > 100 else None})
    if task.project.read_only:
        return error(ARCHIVED, 403)
    if len(request.body) > 262144: return error("Request too large", 413)
    try:
        body = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return error("Invalid JSON")
    if not isinstance(body, dict) or set(body) - {"body", "public", "external_id"}:
        return error("Unsupported fields")
    text, public, external_id = body.get("body"), body.get("public", False), body.get("external_id", "")
    if not isinstance(text, str) or not 0 < len(text.strip()) <= COMMENT_LIMIT:
        return error("Invalid body")
    if not isinstance(external_id, str) or len(external_id) > 160:
        return error("Invalid external_id")
    if not isinstance(public, bool) or (public and not task.project.desk):
        return error("Only a reply on a request can be public")
    with transaction.atomic():
        task = Task.objects.select_for_update(of=("self",)).select_related("project__space").get(pk=task.pk)
        before = task.comments.filter(app=token.name, external_id=external_id).first() if external_id else None
        if before:
            return JsonResponse({"version": "1", "item": serialize_comment(before), "replayed": True})
        made = Comment.objects.create(task=task, app=token.name, body=text.strip(), public=public, external_id=external_id)
        if public:
            task.responded = task.responded or timezone.now()
            if task.status == "backlog": task.status = "todo"
            task.save()
        spread_word(task, None, token.name, made.body)
    return JsonResponse({"version": "1", "item": serialize_comment(made)}, status=201)

def serialize_project(project):
    return {"id": str(project.pk), "name": project.name, "key": project.key, "kind": project.kind, "pages": project.page_count,
            "fields": [{"name": f.name, "type": f.kind, "options": f.options} for f in project.custom_fields.all()],
            "tasks": {state: getattr(project, "count_"+state) for state, _ in Task.STATES}}

def counted_projects(space):
    counts = {"count_"+state: models.Count("task", filter=Q(task__status=state), distinct=True) for state, _ in Task.STATES}
    return Project.objects.filter(space=space).annotate(page_count=models.Count("pages", filter=models.Q(pages__archived__isnull=True), distinct=True), **counts).prefetch_related("custom_fields")

@csrf_exempt
@require_http_methods(["GET", "POST"])
def projects_api(request):
    token = authenticate(request, "projects:write" if request.method == "POST" else "tasks:read")
    if isinstance(token, JsonResponse):
        token["Retry-After"] = "60"
        return token
    if not token:
        return error("Unauthorized", 401)
    if request.method == "GET":
        try:
            after = int(request.GET.get("after", 0))
            if after < 0: raise ValueError()
        except ValueError:
            return error("Invalid cursor")
        rows = list(counted_projects(token.space).filter(pk__gt=after, archived__isnull=True).order_by("pk")[:101])
        return JsonResponse({"version": "1", "space": {"id": str(token.space.pk), "name": token.space.name},
                             "items": [serialize_project(p) for p in rows[:100]], "next_after": str(rows[99].pk) if len(rows) > 100 else None})
    if len(request.body) > 262144: return error("Request too large", 413)
    try:
        body = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return error("Invalid JSON")
    if not isinstance(body, dict) or set(body) != {"name"}:
        return error("Unsupported fields")
    if token.space.archived:
        return error(ARCHIVED, 403)
    name = body["name"]
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 120:
        return error("Invalid name")
    with transaction.atomic():
        # Lock the workspace so a retried request returns the project it already made.
        Space.objects.select_for_update().get(pk=token.space.pk)
        existing = Project.objects.filter(space=token.space, name=name.strip(), archived__isnull=True).order_by("pk").first()
        project = existing or Project.objects.create(space=token.space, name=name.strip())
    item = serialize_project(counted_projects(token.space).get(pk=project.pk))
    return JsonResponse({"version": "1", "item": item, "replayed": bool(existing)}, status=200 if existing else 201)
