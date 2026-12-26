import time
from importlib import import_module

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils.cache import patch_vary_headers
from django.utils.http import http_date

REALMS = {
    "staff": {"prefix": "/staff/", "cookie": "cls_staff"},
    "portal": {"prefix": "/portal/", "cookie": "cls_portal"},
}


class ClientAddressMiddleware:
    """The proxy is the only way in, so the last X-Forwarded-For hop is the one it wrote."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        request.client_ip = (forwarded.split(",")[-1].strip() if forwarded else None) or request.META.get("REMOTE_ADDR")
        return self.get_response(request)


class RealmSessionMiddleware:
    """Session middleware with one cookie per realm, scoped to that realm's path."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.store = import_module(settings.SESSION_ENGINE).SessionStore

    def __call__(self, request):
        realm = next((r for r, c in REALMS.items() if request.path_info.startswith(c["prefix"])), None)
        request.realm = realm
        cookie = REALMS[realm]["cookie"] if realm else None
        request.session = self.store(request.COOKIES.get(cookie) if cookie else None)
        response = self.get_response(request)
        if realm:
            self._persist(request, response, cookie, REALMS[realm]["prefix"])
        return response

    def _persist(self, request, response, cookie, path):
        session = request.session
        if cookie in request.COOKIES and session.is_empty():
            response.delete_cookie(cookie, path=path, samesite=settings.SESSION_COOKIE_SAMESITE)
            patch_vary_headers(response, ("Cookie",))
            return
        if session.accessed:
            patch_vary_headers(response, ("Cookie",))
        if session.is_empty() or response.status_code >= 500:
            return
        # Background polling reads the session without extending it.
        if getattr(request, "passive", False) and not session.modified:
            return
        try:
            session.save()
        except UpdateError as exc:
            raise SessionInterrupted("The session was ended while this request was running.") from exc
        max_age = session.get_expiry_age()
        response.set_cookie(
            cookie, session.session_key, max_age=max_age, expires=http_date(time.time() + max_age),
            path=path, secure=settings.SESSION_COOKIE_SECURE, httponly=True,
            samesite=settings.SESSION_COOKIE_SAMESITE,
        )


class SessionLimitMiddleware:
    """Ends sessions after an absolute limit, however active they have been."""

    LIMITS = {"staff": "STAFF_MAX_HOURS", "portal": "CLIENT_MAX_HOURS"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        realm = getattr(request, "realm", None)
        started = request.session.get("auth_at") if realm else None
        if started and time.time() - started > getattr(settings, self.LIMITS[realm]) * 3600:
            logout(request) if realm == "staff" else request.session.flush()
            target = "staff:login" if realm == "staff" else "portal:login"
            if request.headers.get("X-Requested-With") == "fetch":
                return JsonResponse({"error": "signed_out"}, status=401)
            return redirect(target)
        return self.get_response(request)


class SecurityHeadersMiddleware:
    # wasm-unsafe-eval lets the bundled pdf.js decode JPEG 2000 scans. It does not allow eval().
    CSP = "; ".join([
        "default-src 'none'",
        "script-src 'self' 'wasm-unsafe-eval'",
        "worker-src 'self' blob:",
        "style-src 'self'",
        "img-src 'self' blob: data:",
        "font-src 'self' data:",
        "connect-src 'self' blob:",
        "form-action 'self' https://www.dropbox.com",
        "frame-src 'self'",
        "manifest-src 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ])

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", self.CSP)
        response.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=(), payment=()")
        if getattr(request, "realm", None):
            response.setdefault("Cache-Control", "no-store, private")
        return response
