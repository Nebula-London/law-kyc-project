from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.encoding import force_bytes, force_str
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.http import require_POST

from accounts import services
from accounts.models import User
from core import audit, ratelimit
from notifications.services import queue_email
from notifications.sms import SmsError

from .forms import CodeForm, LoginForm


def login(request):
    if request.user.is_authenticated:
        return redirect("staff:dashboard")
    form = LoginForm(request, request.POST or None)
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if request.method == "POST":
        username = request.POST.get("username", "").strip().lower()[:150]
        by_name, by_ip = f"pw:{username}", f"pw-ip:{request.client_ip}"
        if ratelimit.blocked(by_name, 8) or ratelimit.blocked(by_ip, 40):
            form.errors.clear()
            messages.error(request, "Too many attempts. Please wait 15 minutes, or reset your password.")
        elif form.is_valid():
            user = form.get_user()
            if settings.SMS_BACKEND == "twilio" and not user.mobile:
                messages.error(request, "Your account has no mobile number, so we cannot send a sign-in code. Ask an administrator to add one.")
            else:
                try:
                    services.start_staff_challenge(request, user)
                except (services.TooManyCodes, SmsError) as exc:
                    messages.error(request, str(exc))
                else:
                    ratelimit.clear(by_name)
                    request.session["staff_next"] = next_url
                    return redirect("staff:code")
        else:
            ratelimit.hit(by_name, 8, 900)
            ratelimit.hit(by_ip, 40, 900)
            audit.record("staff.sign_in_failed", f"Failed sign-in for username '{username}'", request=request)
    return render(request, "staff/login.html", {"form": form, "next": next_url})


def code(request):
    pending = request.session.get("staff_pending")
    user = User.objects.filter(pk=pending["user"]).first() if pending else None
    if user is None:
        return redirect("staff:login")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        next_url = request.session.get("staff_next", "")
        if services.finish_staff_challenge(request, form.cleaned_data["code"]):
            request.session.pop("staff_next", None)
            if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure()):
                next_url = reverse("staff:dashboard")
            return HttpResponseRedirect(next_url)
        audit.record("staff.code_failed", f"Wrong or expired code for {user.username}", request=request)
        form.add_error("code", "That code is wrong or has expired. Check it, or send a new one.")
    by_text = settings.SMS_BACKEND == "twilio"
    return render(request, "staff/code.html", {
        "form": form, "by_text": by_text,
        "masked": user.masked_mobile if by_text else user.email,
    })


@require_POST
def resend(request):
    pending = request.session.get("staff_pending")
    user = User.objects.filter(pk=pending["user"], is_active=True).first() if pending else None
    if user is None:
        return redirect("staff:login")
    try:
        services.start_staff_challenge(request, user)
        messages.success(request, "A new code is on its way. The old one no longer works.")
    except (services.TooManyCodes, SmsError) as exc:
        messages.error(request, str(exc))
    return redirect("staff:code")


@require_POST
def logout(request):
    if request.user.is_authenticated:
        audit.record("staff.signed_out", f"{request.user.display_name} signed out", request=request)
    auth_logout(request)
    return redirect("staff:login")


def password_link(user):
    from django.conf import settings

    path = reverse("staff:password_set", args=[urlsafe_base64_encode(force_bytes(user.pk)), default_token_generator.make_token(user)])
    return settings.SITE_URL + path


def forgot(request):
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        if ratelimit.hit(f"reset:{request.client_ip}", 10, 3600) and ratelimit.hit(f"reset:{email}", 3, 3600):
            user = User.objects.filter(email__iexact=email, is_active=True).first()
            if user:
                queue_email("staff_password", user.email, {"name": user.first_name, "url": password_link(user)}, secret=True)
        return render(request, "staff/forgot.html", {"sent": True})
    return render(request, "staff/forgot.html")


def password_set(request, uid, token):
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(uid)), is_active=True)
    except (User.DoesNotExist, ValueError, TypeError, OverflowError):
        user = None
    if user is None or not default_token_generator.check_token(user, token):
        return render(request, "staff/password_set.html", {"invalid": True}, status=400)
    form = SetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record("staff.password_changed", f"{user.display_name} set a new password", request=request, user=user)
        messages.success(request, "Your password is set. Sign in to continue.")
        return redirect("staff:login")
    return render(request, "staff/password_set.html", {"form": form, "account": user})
