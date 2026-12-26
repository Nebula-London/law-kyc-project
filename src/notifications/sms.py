"""Text messages for staff sign-in codes."""
import logging

import requests
from django.conf import settings
from django.core.mail import send_mail

log = logging.getLogger(__name__)


class SmsError(Exception):
    pass


def send_sms(to, text, email=None):
    if settings.SMS_BACKEND == "twilio":
        return _twilio(to, text)
    if settings.SMS_BACKEND == "none":
        # SMS is optional: fall back to the staff member's email address.
        if not email:
            raise SmsError("Text messages are not configured on this server.")
        try:
            return send_mail("Your sign-in code", text, settings.DEFAULT_FROM_EMAIL, [email])
        except Exception as exc:
            raise SmsError("The sign-in code email could not be sent.") from exc
    if settings.SMS_BACKEND == "email":
        # Demo only (production refuses this setting): shows the text in Mailpit.
        send_mail(f"SMS to {to}", text, "sms-gateway@demo.example", [f"{to.lstrip('+')}@sms.demo.example"])
        return None
    raise SmsError("SMS_BACKEND must be twilio, none or email.")


def _twilio(to, text):
    sid = settings.TWILIO_ACCOUNT_SID
    payload = {"To": to, "Body": text}
    key = "MessagingServiceSid" if settings.TWILIO_FROM.startswith("MG") else "From"
    payload[key] = settings.TWILIO_FROM
    try:
        reply = requests.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            data=payload, auth=(sid, settings.TWILIO_AUTH_TOKEN), timeout=10,
        )
    except requests.RequestException as exc:
        raise SmsError("The text message service did not respond.") from exc
    if reply.status_code >= 400:
        log.error("Twilio refused a message: HTTP %s %s", reply.status_code, reply.text[:300])
        raise SmsError("The text message could not be sent.")
