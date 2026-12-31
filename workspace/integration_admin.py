"""Browser-owned integration credentials; secrets displayed only on creation."""
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from .models import Membership, Space
from .ecosystem import IntegrationToken, create_integration_token

SCOPES = ('projects:write', 'tasks:read', 'tasks:write', 'knowledge:read', 'knowledge:write')

def page(request, space, status=200, **more):
    apps = IntegrationToken.objects.filter(space=space).select_related('webhook').order_by('-pk')
    return render(request, 'integrations.html', {'space': space, 'credentials': apps,
        'webhooks': space.webhooks.filter(token=None).order_by('pk'), **more}, status=status)

@login_required
def credentials(request, space_id):
    membership = get_object_or_404(Membership, user=request.user, space_id=space_id)
    if membership.role not in ('owner','admin'):
        return HttpResponseForbidden()
    raw = None
    if request.method == 'POST':
        name = request.POST.get('name','').strip()
        scopes = request.POST.getlist('scopes')
        if name and len(name) <= 100 and scopes and set(scopes).issubset(SCOPES):
            _, raw = create_integration_token(membership.space, name, scopes, request.user)
        else:
            return page(request, membership.space, 400, error='Provide a name and select approved scopes.')
    return page(request, membership.space, new_secret=raw)

@login_required
@require_POST
def revoke(request, space_id, token_id):
    from django.utils import timezone
    membership = get_object_or_404(Membership, user=request.user, space_id=space_id)
    if membership.role not in ('owner','admin'):
        return HttpResponseForbidden()
    IntegrationToken.objects.filter(pk=token_id, space=membership.space, revoked_at__isnull=True).update(revoked_at=timezone.now())
    membership.space.webhooks.filter(token=token_id).delete()
    return redirect('integration_credentials', space_id=space_id)
