"""Sign-in flows for staff (password, then text message) and clients (emailed code)."""
import logging
import time

from django.conf import settings
from django.contrib.auth import login
from django.core import signing

from core import audit, ratelimit
from notifications.services import queue_email
from notifications.sms import send_sms

from .models import OneTimeCode, User

log = logging.getLogger(__name__)

LINK_SALT = "portal-link"


class TooManyCodes(Exception):
    pass


def _check_code_limits(identity):
    if not ratelimit.hit(f"otp-wait:{identity}", 1, settings.OTP_RESEND_SECONDS):
        raise TooManyCodes(f"Please wait {settings.OTP_RESEND_SECONDS} seconds before asking for another code.")
    if not ratelimit.hit(f"otp-hour:{identity}", settings.OTP_MAX_PER_HOUR, 3600):
        raise TooManyCodes("Too many codes have been requested. Please try again in an hour.")


def _code_was_used(identity):
    """The short wait is there to stop unused codes piling up. The hourly limit stays."""
    ratelimit.clear(f"otp-wait:{identity}")


# --- Staff ------------------------------------------------------------------

def start_staff_challenge(request, user):
    _check_code_limits(f"user:{user.pk}")
    row, code = OneTimeCode.issue(user=user)
    if settings.ECHO_OTP:
        log.warning("ECHO_OTP staff sign-in code for %s (%s): %s", user.username, user.email, code)
    send_sms(user.mobile, f"{code} is your Example Legal Services sign-in code. It expires in "
                          f"{settings.OTP_LIFETIME_MINUTES} minutes. Never share it.", email=user.email)
    request.session["staff_pending"] = {"user": user.pk, "code": row.pk, "at": time.time()}


def finish_staff_challenge(request, code):
    pending = request.session.get("staff_pending")
    if not pending or time.time() - pending["at"] > 1800:
        return None
    row = OneTimeCode.verify(pending["code"], code)
    if row is None or row.user_id != pending["user"]:
        return None
    user = User.objects.filter(pk=row.user_id, is_active=True).first()
    if user is None:
        return None
    _code_was_used(f"user:{user.pk}")
    del request.session["staff_pending"]
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session["auth_at"] = time.time()
    request.session.set_expiry(settings.STAFF_IDLE_MINUTES * 60)
    audit.record("staff.signed_in", f"{user.display_name} signed in", request=request, user=user)
    return user


# --- Clients ----------------------------------------------------------------

def make_portal_link(matter, target=""):
    """The one-click link. It says who is signing in; the emailed code proves it."""
    token = signing.dumps(
        {"m": str(matter.pk), "v": matter.client.link_version, "t": target}, salt=LINK_SALT, compress=True
    )
    return f"{settings.SITE_URL}/portal/open/{token}/"


def read_portal_link(token):
    from clients.models import Matter

    try:
        data = signing.loads(token, salt=LINK_SALT, max_age=settings.MAGIC_LINK_DAYS * 86400)
    except signing.BadSignature:
        return None, ""
    matter = Matter.objects.visible_to_clients().select_related("client").filter(pk=data["m"]).first()
    if matter is None or matter.client.link_version != data["v"]:
        return None, ""
    return matter, data.get("t", "")


def start_client_challenge(request, email):
    """Emails a code when the address belongs to a client. The caller must show
    the same message either way, so the form cannot be used to find clients."""
    from clients.models import Matter

    email = email.strip().lower()
    _check_code_limits(f"client:{email}")
    matter = Matter.objects.visible_to_clients().filter(client__email__iexact=email).select_related("client").first()
    row, code = OneTimeCode.issue(email=email)
    if matter:
        if settings.ECHO_OTP:
            log.warning("ECHO_OTP client sign-in code for %s: %s", email, code)
        queue_email(
            "login_code", email, {"code": code, "minutes": settings.OTP_LIFETIME_MINUTES,
                                  "first_name": matter.client.first_name},
            secret=True,
        )
    else:
        row.used_at = row.expires_at
        row.save(update_fields=["used_at"])
    pending = request.session.get("portal_pending") or {}
    request.session["portal_pending"] = {**pending, "email": email, "code": row.pk, "at": time.time()}


def finish_client_challenge(request, code):
    """Returns the path to continue to, or None when the code is wrong."""
    pending = request.session.get("portal_pending")
    if not pending or "code" not in pending or time.time() - pending["at"] > 1800:
        return None
    row = OneTimeCode.verify(pending["code"], code)
    if row is None or row.email != pending["email"]:
        return None
    _code_was_used(f"client:{row.email}")
    target = pending.get("target", "")
    request.session.flush()  # new session id on privilege change
    request.session["portal_email"] = row.email
    request.session["auth_at"] = time.time()
    request.session.set_expiry(settings.CLIENT_IDLE_MINUTES * 60)
    audit.record("client.signed_in", "Client signed in to the portal", request=request, client=row.email)
    return target
