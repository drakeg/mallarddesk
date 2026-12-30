"""A project's own fields on its tasks or requests. A value is kept on the task under the field's key, and left out when empty."""
import re
from datetime import date
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_POST
from .models import CustomField, Project

MOST=20
KEY=re.compile(r"f\d{1,18}")
YES_NO=[("yes","Yes"),("no","No")]

def choices(field):
    """What a filter or a form can offer, as (value, name)."""
    return YES_NO if field.kind=="check" else [(o,o) for o in field.options]

def form_field(field,required=False,now=None):
    common={"label":field.name,"required":required}
    if field.kind=="number": return forms.DecimalField(max_digits=15,decimal_places=4,widget=forms.NumberInput(attrs={"step":"any"}),**common)
    if field.kind=="date": return forms.DateField(widget=forms.DateInput(format="%Y-%m-%d",attrs={"type":"date"}),**common)
    if field.kind=="text": return forms.CharField(max_length=300,**common)
    offered=choices(field)
    # A choice that was taken off the list stays where it is already used.
    if field.kind=="choice" and now and now not in field.options: offered=[*offered,(now,now)]
    return forms.ChoiceField(choices=[("",""),*offered],**common)

def to_form(field,value):
    """A kept value as its form field shows it."""
    if value is None: return None
    if field.kind=="number": return Decimal(str(value))
    if field.kind=="date": return date.fromisoformat(value)
    return ("yes" if value else "no") if field.kind=="check" else value

def to_keep(field,value):
    """A cleaned form value as it is kept, or None for nothing."""
    if value in (None,""): return None
    if field.kind=="number": return int(value) if value==value.to_integral_value() else float(value)
    if field.kind=="date": return value.isoformat()
    return value=="yes" if field.kind=="check" else value

def in_words(field,value):
    if value is None: return ""
    if field.kind=="date": return date_format(date.fromisoformat(value),"j M Y")
    return ("Yes" if value else "No") if field.kind=="check" else str(value)

def rows(task):
    """Every field of the project with its value, in order."""
    kept=task.custom or {}
    return [(f,kept.get(f.key)) for f in task.project.custom_fields.all()]

def shown(task,only=lambda field:True):
    return [(f.name,in_words(f,v)) for f,v in rows(task) if v is not None and only(f)]

def put(task,values):
    """Change some values, {field: value}, and keep the rest."""
    kept=dict(task.custom or {})
    for field,value in values.items():
        if value is None: kept.pop(field.key,None)
        else: kept[field.key]=value
    task.custom=kept

class OwnFields:
    """For a form about a task: adds the project's own fields, and puts what was typed on the task."""
    def add_own(self,project,task):
        self.own=[]
        for field,value in rows(task):
            self.fields[field.key]=form_field(field,now=value)
            self.initial[field.key]=to_form(field,value)
            self.own.append(field)
    def keep_own(self):
        put(self.instance,{f:to_keep(f,self.cleaned_data[f.key]) for f in self.own if f.key in self.cleaned_data})

def from_api(project,values):
    """Returns ({field: value}, problem) for {"Browser": "Safari"} as a connected app sends it."""
    if not isinstance(values,dict): return {},"Fields must be an object of names and values"
    known={f.name.lower():f for f in project.custom_fields.all()}
    found={}
    for name,value in values.items():
        field=known.get(name.strip().lower())
        if not field: return {},f"This project has no field “{name[:40]}”"
        if value is None: found[field]=None; continue
        fits={"number":isinstance(value,(int,float)) and not isinstance(value,bool),"check":isinstance(value,bool)}.get(field.kind,isinstance(value,str))
        text=("yes" if value else "no") if value is True or value is False else str(value)
        try:
            if not fits: raise forms.ValidationError("")
            found[field]=to_keep(field,form_field(field).clean(text))
        except forms.ValidationError: return {},f"Invalid value for “{field.name}”"
    return found,""

def read(post):
    """The rows of the settings form, in order. A row without a name is left out."""
    found=[]
    for i in range(MOST+1):
        name=" ".join(post.get(f"name_{i}","").split())
        options=list(dict.fromkeys(o for o in (" ".join(part.split()) for part in post.get(f"options_{i}","").split(",")) if o))
        if name: found.append({"i":str(i),"id":post.get(f"id_{i}",""),"name":name,"kind":post.get(f"kind_{i}",""),"options":options,"ask":post.get(f"ask_{i}","")})
    return found

def problem(found):
    if len(found)>MOST: return f"A project can have up to {MOST} fields of its own."
    if any(len(r["name"])>40 for r in found): return "Field names can have up to 40 characters."
    if len({r["name"].lower() for r in found})<len(found): return "Give each field its own name."
    if any(r["kind"] not in dict(CustomField.KINDS) or r["ask"] not in dict(CustomField.ASK) for r in found): return "Choose a type for each field."
    if any(r["kind"]=="choice" and not r["options"] for r in found): return "Type the choices, with commas between them."
    if any(len(r["options"])>50 or any(len(o)>80 for o in r["options"]) for r in found): return "A field can have up to 50 choices of up to 80 characters."
    return ""

@login_required
@require_POST
def save(request,pk):
    from .manage import manages
    from .views import projects
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not manages(request.user,project.space_id) or project.read_only: return HttpResponseForbidden()
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=pk)
        old={str(f.pk):f for f in project.custom_fields.all()}
        found=[r for r in read(request.POST) if r["i"]!=request.POST.get("remove")]
        # A field keeps its type, because its values were typed for it.
        for row in found:
            if row["id"] in old: row["kind"]=old[row["id"]].kind
        at=next((n for n,r in enumerate(found) if r["i"]==request.POST.get("up")),0)
        if at: found[at-1],found[at]=found[at],found[at-1]
        wrong=problem(found)
        if wrong:
            messages.error(request,wrong)
            return redirect("project_settings",pk=pk)
        # Only the button deletes a field. One that is missing from the form for another reason stays, at the end.
        gone=old.pop(request.POST.get(f"id_{request.POST['remove']}",""),None) if "remove" in request.POST else None
        for n,row in enumerate(found):
            field=old.pop(row["id"],None) or CustomField(project=project)
            field.name,field.kind,field.options,field.ask,field.position=row["name"],row["kind"],row["options"] if row["kind"]=="choice" else [],row["ask"] if project.desk else "",n
            field.save()
        for n,field in enumerate(old.values(),len(found)):
            field.position=n
            field.save(update_fields=["position"])
        if gone:
            for task in project.task_set.select_for_update().filter(custom__has_key=gone.key).only("pk","custom"):
                task.custom.pop(gone.key,None)
                type(task).objects.filter(pk=task.pk).update(custom=task.custom,updated=timezone.now())
            gone.delete()
        messages.success(request,"Saved.")
    return redirect("project_settings",pk=pk)
