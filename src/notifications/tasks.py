import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from clients.models import Matter

from .models import OutboundEmail
from .services import MAX_ATTEMPTS, deliver

log = logging.getLogger(__name__)


@shared_task
def send_email(pk):
    with transaction.atomic():
        row = OutboundEmail.objects.select_for_update(skip_locked=True).filter(
            pk=pk, status=OutboundEmail.Status.QUEUED
        ).first()
        if row is None:
            return
        try:
            deliver(row)
        except OSError as exc:  # smtplib errors are OSErrors too
            row.attempts += 1
            row.error = str(exc)[:500]
            if row.attempts >= MAX_ATTEMPTS:
                row.status = OutboundEmail.Status.FAILED
            row.save()
            log.warning("Email %s to be retried (attempt %s): %s", row.kind, row.attempts, exc)


@shared_task
def retry_queued_emails():
    now = timezone.now()
    for row in OutboundEmail.objects.filter(status=OutboundEmail.Status.QUEUED, created_at__lt=now - timedelta(minutes=1)):
        # A code that arrives after it has expired only confuses people.
        if row.is_secret and row.created_at < now - timedelta(minutes=10):
            row.status, row.context = OutboundEmail.Status.FAILED, None
            row.save()
            continue
        if now > row.created_at + timedelta(minutes=2 ** row.attempts - 1):
            send_email.delay(str(row.pk))


@shared_task
def send_due_notices():
    """Sends the grouped alerts: uploads to the legal team, rejections to the client."""
    from . import notices

    now = timezone.now()
    due = Matter.objects.filter(Q(submission_notice_at__lte=now) | Q(rejection_notice_at__lte=now))
    for pk in due.values_list("pk", flat=True):
        with transaction.atomic():
            matter = Matter.objects.select_for_update(skip_locked=True, of=("self",)).select_related(
                "client", "responsible"
            ).filter(pk=pk).first()
            if matter is None:
                continue
            if matter.submission_notice_at and matter.submission_notice_at <= now:
                notices.tell_staff_about_submissions(matter)
                matter.submission_notice_at = None
            if matter.rejection_notice_at and matter.rejection_notice_at <= now:
                notices.tell_client_about_rejections(matter)
                matter.rejection_notice_at = None
            matter.save(update_fields=["submission_notice_at", "rejection_notice_at"])
