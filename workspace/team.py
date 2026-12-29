"""Who is in a workspace: invitation links and roles."""
import hashlib
import secrets
from datetime import timedelta
from django import forms
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from .models import Invitation, Membership
from .views import AccountForm, assignable_roles, space_membership

LIFETIME=timedelta(days=7)
MANAGERS=("owner","admin")

class InvitationForm(forms.ModelForm):
    class Meta:
        model=Invitation
        fields=["note","role"]
        labels={"note":"Who is it for?"}
        help_texts={"note":"Optional. Only your team sees this."}
    def __init__(self,*args,roles,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["role"].choices=roles

class JoinForm(AccountForm):
    class Meta(UserCreationForm.Meta):
        model=get_user_model()
        fields=("username","email")

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

@login_required
@require_http_methods(["GET","POST"])
def invite(request,pk):
    membership=space_membership(request,pk)
    roles=assignable_roles(membership)
    if not roles: return HttpResponseForbidden()
    form=InvitationForm(request.POST or None,roles=roles,initial={"role":"member"})
    link=None
    if request.method=="POST" and form.is_valid():
        token=secrets.token_urlsafe(32)
        invitation=form.save(commit=False)
        invitation.space,invitation.created_by=membership.space,request.user
        invitation.token_hash,invitation.expires_at=digest(token),timezone.now()+LIFETIME
        invitation.save()
        link=request.build_absolute_uri(reverse("join",args=[token]))
        form=InvitationForm(roles=roles,initial={"role":"member"})
    Invitation.objects.filter(space_id=pk,expires_at__lte=timezone.now()).delete()
    response=render(request,"invite.html",{"space":membership.space,"can_manage":True,"form":form,"link":link,"invitations":Invitation.objects.filter(space_id=pk).select_related("created_by").order_by("-pk")})
    response["Cache-Control"]="no-store"
    return response

@login_required
@require_POST
def invite_cancel(request,pk,invitation_id):
    membership=space_membership(request,pk)
    if membership.role not in MANAGERS: return HttpResponseForbidden()
    invitation=get_object_or_404(Invitation,space_id=pk,pk=invitation_id)
    if membership.role!="owner" and invitation.role=="admin": return HttpResponseForbidden()
    invitation.delete()
    return redirect("invite",pk=pk)

def usable(token,lock=False):
    """The invitation behind a link, while the person who made it could still make it."""
    rows=Invitation.objects.select_for_update() if lock else Invitation.objects.select_related("space")
    invitation=rows.filter(token_hash=digest(token),expires_at__gt=timezone.now()).first()
    if not invitation: return None
    inviter=Membership.objects.select_related("space").filter(space_id=invitation.space_id,user=invitation.created_by,user__is_active=True).first()
    return invitation if inviter and invitation.role in dict(assignable_roles(inviter)) else None

@require_http_methods(["GET","POST"])
def join(request,token):
    invitation=usable(token)
    if not invitation: return render(request,"join.html",{"expired":True},status=404)
    signed_in=request.user.is_authenticated
    if signed_in and Membership.objects.filter(space=invitation.space,user=request.user).exists():
        return redirect("space",pk=invitation.space_id)
    form=None if signed_in else JoinForm(request.POST or None)
    if request.method=="POST" and (signed_in or form.is_valid()):
        with transaction.atomic():
            # Taking the row first means a link opened twice at once lets one person in.
            invitation=usable(token,lock=True)
            if not invitation: return render(request,"join.html",{"expired":True},status=404)
            user=request.user if signed_in else form.save(commit=False)
            if not signed_in:
                user.email=form.cleaned_data["email"]
                user.save()
            Membership.objects.get_or_create(space_id=invitation.space_id,user=user,defaults={"role":invitation.role})
            space_id=invitation.space_id
            invitation.delete()
        if not signed_in: login(request,user)
        return redirect("space",pk=space_id)
    response=render(request,"join.html",{"invitation":invitation,"form":form})
    response["Cache-Control"]="no-store"
    return response

@login_required
@require_POST
def member_role(request,pk,member_id):
    with transaction.atomic():
        roles=dict(assignable_roles(space_membership(request,pk)))
        target=get_object_or_404(Membership.objects.select_for_update(),space_id=pk,pk=member_id)
        role=request.POST.get("role")
        # The current role has to be one you may hand out too, so an admin can't demote an admin.
        if target.role not in roles or role not in roles: return HttpResponseForbidden()
        target.role=role
        target.save(update_fields=["role"])
    return redirect("space",pk=pk)
