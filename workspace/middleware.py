from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from django.utils import timezone
from django.conf import settings
from django.shortcuts import redirect
from django.db.utils import DatabaseError
class FirstRunMiddleware:
    def __init__(self,get_response):
        self.get_response=get_response
    def __call__(self,request):
        if request.path not in ("/health/","/installation/") and not request.path.startswith("/static/"):
            if settings.MISSING_SETTINGS:
                return redirect("/installation/")
            from .views import setup_required
            try:
                required=setup_required()
            except DatabaseError:
                return redirect("/installation/")
            if required and request.path != "/setup/":
                return redirect("/setup/")
        return self.get_response(request)

class TimezoneMiddleware:
    """Show times, and decide what is due, in the timezone chosen in Settings."""
    def __init__(self,get_response):
        self.get_response=get_response
    def __call__(self,request):
        # Machine calls and most signed-out pages show no local times, so they skip the query.
        if request.path.startswith(("/api/","/static/","/health/","/installation/")) or not (request.path.startswith("/help/") or request.user.is_authenticated):
            return self.get_response(request)
        from .models import SiteConfiguration
        name=SiteConfiguration.objects.filter(pk=1).values_list("timezone",flat=True).first()
        with timezone.override(zone(name)):
            return self.get_response(request)

def zone(name):
    try: return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError,ValueError): return ZoneInfo("UTC")
