from .models import Membership, Space, Project
def navigation(request):
    if not request.user.is_authenticated:
        return {}
    return {"unread":request.user.notifications.filter(read=False).count(),"nav_spaces":Space.objects.filter(membership__user=request.user,archived__isnull=True).order_by("name"),
        "nav_projects":Project.objects.filter(space__membership__user=request.user,archived__isnull=True,space__archived__isnull=True).select_related("space").order_by("space__name","name"),
        "managed_spaces":Membership.objects.filter(user=request.user,role__in=("owner","admin")).values_list("space_id",flat=True)}
