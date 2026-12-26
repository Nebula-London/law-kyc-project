from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from core import audit
from core.models import FirmSettings
from documents import naming
from notifications import notices

from .models import Client, Matter


class NotReady(Exception):
    pass


@transaction.atomic
def open_matter(*, client, case_reference, title, responsible, user, request=None):
    """Creates the matter and starts building its Dropbox folder straight away."""
    from cloud.tasks import provision_folders

    firm = FirmSettings.load()
    if not client.folder:
        client.folder = naming.client_folder(client, firm)
        client.save(update_fields=["folder"])
    matter = Matter(client=client, case_reference=case_reference.strip(), title=title, responsible=responsible,
                    auto_reminders=firm.reminders_enabled)
    matter.folder = naming.matter_folder(matter, firm)
    matter.save()
    audit.record("matter.created", f"Matter {matter.case_reference} created for {client.full_name} ({client.code})",
                 request=request, user=user, matter=matter)
    transaction.on_commit(lambda: provision_folders.delay(str(matter.pk)), robust=True)
    return matter


@transaction.atomic
def register_client(*, first_name, last_name, email, phone, user):
    return Client.objects.create(first_name=first_name.strip(), last_name=last_name.strip(), email=email, phone=phone,
                                 created_by=user)


@transaction.atomic
def send_invitation(matter, user, request=None):
    """First send opens the matter to the client. Sending again repeats the email."""
    firm = FirmSettings.load()
    if matter.status == Matter.Status.CLOSED:
        raise NotReady("This matter is closed.")
    form = getattr(matter, "questionnaire", None)
    if not matter.documents.active().exists() and form is None:
        raise NotReady("Choose at least one document or an information form before sending.")
    first = matter.invited_at is None
    now = timezone.now()
    if first:
        matter.status = Matter.Status.OPEN
        matter.invited_at = now
        matter.due_on = timezone.localdate() + timedelta(days=firm.sla_days)
        if matter.auto_reminders:
            matter.plan_next_reminder(firm)
        matter.save()
    row = notices.send_invitation(matter, user)
    if first:
        from practice.services import on_first_invitation

        on_first_invitation(matter, user)
    audit.record("client.invited" if first else "client.invited_again",
                 f"Invitation {'sent' if first else 'sent again'} to {matter.client.email}",
                 request=request, user=user, matter=matter)
    return row


@transaction.atomic
def close_matter(matter, user, request=None):
    matter.status = Matter.Status.CLOSED
    matter.closed_at = timezone.now()
    matter.next_reminder_at = matter.submission_notice_at = matter.rejection_notice_at = None
    matter.save()
    audit.record("matter.closed", f"Matter {matter.case_reference} closed", request=request, user=user, matter=matter)


@transaction.atomic
def reopen_matter(matter, user, request=None):
    matter.status = Matter.Status.OPEN if matter.invited_at else Matter.Status.DRAFT
    matter.closed_at = None
    if matter.invited_at and matter.auto_reminders:
        matter.plan_next_reminder()
    matter.save()
    audit.record("matter.reopened", f"Matter {matter.case_reference} reopened", request=request, user=user, matter=matter)
