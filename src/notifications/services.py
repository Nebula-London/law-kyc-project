import re
from email.utils import make_msgid

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from core.models import FirmSettings

from .models import OutboundEmail

MAX_ATTEMPTS = 8

SUBJECTS = {
    "login_code": "Your Example Legal Services access code",
    "documents_requested": "Please send your documents and information ({case_reference})",
    "documents_reviewed": "We have checked your documents: {summary} ({case_reference})",
    "client_submitted": "{client_name} has sent {count_label} ({case_reference})",
    "reminder": "Reminder: we are still waiting for {outstanding_label} ({case_reference})",
    "form_flagged": "We have a question about your information form ({case_reference})",
    "form_submitted": "{client_name} has completed the information form ({case_reference})",
    "staff_invite": "Your Example Legal Services portal account",
    "staff_password": "Reset your Example Legal Services portal password",
    "letter_ready": "A letter for you to read: {letter_title} ({case_reference})",
    "deadline_alert": "{deadline_label}: {date_label} ({case_reference})",
    "matter_open": "Matter opening form ready: {client_name} ({case_reference})",
    "message": "{subject}",
}


def queue_email(kind, to, context, *, matter=None, created_by=None, secret=False, reply_to=""):
    """Saves the email with the caller's transaction and sends it after commit.
    If the worker is down, the row stays queued and a scheduled task picks it up."""
    from .tasks import send_email

    subject = " ".join(SUBJECTS[kind].format(**context).split())
    if matter is not None and kind == "message" and matter.case_reference not in subject:
        subject = f"{subject} ({matter.case_reference})"
    if matter is not None and not reply_to and to == matter.client.email:
        reply_to = client_reply_address(matter)
    row = OutboundEmail.objects.create(
        kind=kind, to=to, subject=subject[:250], context=context, matter=matter, created_by=created_by,
        is_secret=secret, reply_to=reply_to,
    )
    transaction.on_commit(lambda: send_email.delay(str(row.pk)), robust=True)
    return row


def client_reply_address(matter):
    """Replies reach a person, or the shared mailbox that files them on the matter."""
    if 4 in settings.OPTIONAL_MODULES and settings.IMAP_HOST and "@" in settings.IMAP_USER:
        return settings.IMAP_USER
    return matter.responsible.email


def render(row):
    from accounts.services import make_portal_link

    context = {**(row.context or {}), "firm": FirmSettings.load(), "site_url": settings.SITE_URL, "matter": row.matter,
               "subject": row.subject}
    # Links are made at send time and never stored.
    if "link_target" in context and row.matter:
        context["link"] = make_portal_link(row.matter, context["link_target"])
    html = render_to_string(f"email/{row.kind}.html", context)
    text = render_to_string(f"email/{row.kind}.txt", context)
    text = re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
    return html, text


def deliver(row):
    html, text = render(row)
    domain = settings.DEFAULT_FROM_EMAIL.split("@")[-1].strip("> ")
    row.message_id = row.message_id or make_msgid(domain=domain)
    message = EmailMultiAlternatives(
        row.subject, text, settings.DEFAULT_FROM_EMAIL, [row.to],
        headers={"Message-ID": row.message_id, "Auto-Submitted": "no" if row.kind == "message" else "auto-generated"},
        reply_to=[row.reply_to] if row.reply_to else None,
    )
    message.attach_alternative(html, "text/html")
    message.send()
    row.status = OutboundEmail.Status.SENT
    row.sent_at = timezone.now()
    row.error = ""
    row.context = None
    row.body = "" if row.is_secret else re.sub(r"https?://\S+/portal/open/\S+", "[secure link]", text)
    row.save()
