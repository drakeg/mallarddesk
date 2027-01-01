"""Settings pages: rename, archive and restore, and your own account."""
from django import forms
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.urls import reverse
from .desk import TargetsForm
from . import post
from .backup import file_name
from .models import CustomField, MailChoice, Membership, Task
from .views import ProjectForm, SpaceForm, projects, space_membership

def manages(user,space_id):
    return Membership.objects.filter(user=user,space_id=space_id,role__in=("owner","admin")).exists()

def archive(item,wanted):
    item.archived=(item.archived or timezone.now()) if wanted else None
    item.save(update_fields=["archived"])

@login_required
def project_settings(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not manages(request.user,project.space_id): return HttpResponseForbidden()
    name=project.name
    form=ProjectForm(request.POST or None,instance=project)
    if request.method=="POST" and form.is_valid():
        form.save()
        messages.success(request,"Saved.")
        return redirect("project_settings",pk=pk)
    project.name=name
    return render(request,"project_settings.html",{"project":project,"form":form,"columns":[(i,c) for i,c in enumerate(project.board_columns)],"own_columns":project.columns.exists(),"fields":[(i,f,", ".join(f.options)) for i,f in enumerate(project.custom_fields.all())],"field_kinds":CustomField.KINDS,"asks":CustomField.ASK,"kinds":Task.DESK_STATES if project.desk else Task.STATES,"mailbox":project.desk and getattr(project,"mailbox",None),"targets_form":TargetsForm(project=project) if project.desk else None,"portal_url":request.build_absolute_uri(reverse("help",args=[project.portal])) if project.portal else ""})

@login_required
@require_POST
def project_archive(request,pk):
    project=get_object_or_404(projects(request.user).select_related("space"),pk=pk)
    if not manages(request.user,project.space_id) or project.space.archived: return HttpResponseForbidden()
    archive(project,request.POST.get("archive")=="1")
    return redirect("space",pk=project.space_id) if project.archived else redirect("board",pk=pk)

@login_required
def space_settings(request,pk):
    membership=space_membership(request,pk)
    if membership.role not in ("owner","admin"): return HttpResponseForbidden()
    space,name=membership.space,membership.space.name
    form=SpaceForm(request.POST or None,instance=space)
    if request.method=="POST" and form.is_valid():
        form.save()
        messages.success(request,"Saved.")
        return redirect("space_settings",pk=pk)
    space.name=name
    return render(request,"space_settings.html",{"space":space,"membership":membership,"can_manage":True,"form":form,"backup_name":file_name(space),"all_projects":space.project_set.order_by("archived","name")})

@login_required
@require_POST
def space_archive(request,pk):
    membership=space_membership(request,pk)
    if membership.role!="owner": return HttpResponseForbidden()
    archive(membership.space,request.POST.get("archive")=="1")
    return redirect("home") if membership.space.archived else redirect("space",pk=pk)

class EmailForm(forms.ModelForm):
    class Meta:
        model=get_user_model()
        fields=["first_name","last_name","email"]
    current=forms.CharField(label="Your password",required=False,strip=False,help_text="Only needed to change your email address.",widget=forms.PasswordInput(attrs={"autocomplete":"current-password"}))
    def clean(self):
        """A new password can be sent to this address, so an open screen alone must not be enough to change it."""
        data=super().clean()
        if "email" in self.changed_data and self.instance.has_usable_password() and not self.instance.check_password(data.get("current") or ""): self.add_error("current","Type your password to change your email address.")
        return data

@login_required
def account(request):
    changing=request.method=="POST" and request.POST.get("form")=="password"
    details=EmailForm(request.POST if request.method=="POST" and not changing else None,instance=request.user)
    password=PasswordChangeForm(request.user,request.POST if changing else None)
    password.fields["new_password1"].help_text="At least 12 characters."
    password.fields["new_password2"].help_text=""
    password.fields["old_password"].widget.attrs.pop("autofocus",None)
    if request.method=="POST" and request.POST.get("form")=="email":
        choice=post.ChoiceForm(request.POST)
        if choice.is_valid():
            post.choose(request.user,choice.cleaned_data["how"])
            messages.success(request,"Saved.")
        return redirect("account")
    form=password if changing else details
    if request.method=="POST" and form.is_valid():
        user=form.save()
        # Other devices are signed out by a new password; this one stays.
        if changing: update_session_auth_hash(request,user)
        messages.success(request,"Password changed." if changing else "Saved.")
        return redirect("account")
    return render(request,"account.html",{"mail_choice":MailChoice.objects.filter(user=request.user).first(),"choice":post.ChoiceForm(instance=MailChoice.objects.filter(user=request.user).first()) if post.turned_on() else None,"details":details,"password":password,"memberships":Membership.objects.filter(user=request.user,space__archived__isnull=True).select_related("space").order_by("space__name")})
