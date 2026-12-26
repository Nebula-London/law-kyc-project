from functools import wraps
from urllib.parse import quote

from django.conf import settings
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render


def staff_required(view):
    """Signed in with both password and text message. Only finish_staff_challenge
    creates such a session, so being authenticated here means both were checked."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.session.get("auth_at"):
            if request.headers.get("X-Requested-With") == "fetch":
                return JsonResponse({"error": "signed_out"}, status=401)
            return redirect(f"/staff/login/?next={quote(request.get_full_path())}")
        return view(request, *args, **kwargs)

    return wrapped


def admin_required(view):
    @staff_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_firm_admin:
            return render(request, "errors/403.html", status=403)
        return view(request, *args, **kwargs)

    return wrapped


def module_required(number):
    def decorator(view):
        @staff_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if number not in settings.OPTIONAL_MODULES:
                raise Http404
            return view(request, *args, **kwargs)

        return wrapped

    return decorator
