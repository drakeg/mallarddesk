"""What people see when a form can no longer be trusted. Nothing it sent is ever used."""
from urllib.parse import urlencode
from django.conf import settings
from django.contrib import messages
from django.middleware.csrf import REASON_NO_CSRF_COOKIE
from django.shortcuts import redirect, render

def expired(request,reason=""):
    """Every sign-in replaces the form key, so a form opened earlier or sent twice is refused."""
    cookie=reason!=REASON_NO_CSRF_COOKIE
    if request.path==settings.LOGIN_URL and cookie and settings.CSRF_COOKIE_NAME in request.COOKIES:
        # The sign-in page checks the address, and sends on anyone who is already signed in.
        if not request.user.is_authenticated: messages.info(request,"That sign-in page was out of date. Please sign in again.")
        target=request.POST.get("next") or request.GET.get("next")
        return redirect(settings.LOGIN_URL+("?"+urlencode({"next":target}) if target else ""))
    return render(request,"expired.html",{"cookie":cookie},status=403)
