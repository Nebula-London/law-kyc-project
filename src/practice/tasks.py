import imaplib
import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from clients.models import Matter
from core.models import FirmSettings

from . import services
from .models import Deadline

log = logging.getLogger(__name__)


@shared_task
def send_deadline_alerts():
    firm = FirmSettings.load()
    # Nobody wants a deadline email at 3 am.
    if not services.enabled(3) or timezone.localtime().hour < firm.reminder_hour:
        return
    steps = services.alert_steps(firm)
    rows = Deadline.objects.filter(done_at=None, date__gte=timezone.localdate()).exclude(
        matter__status=Matter.Status.CLOSED).select_related("matter__client", "matter__responsible")
    for deadline in rows:
        step = services.due_step(deadline, steps)
        if step is not None and not deadline.alerts.filter(days_before__lte=step).exists():
            services.alert_deadline(deadline, step)


@shared_task
def schedule_file_reviews():
    if services.enabled(3):
        firm = FirmSettings.load()
        for matter in Matter.objects.open():
            services.ensure_review(matter, firm)


@shared_task
def poll_inbox():
    if not services.enabled(4) or not settings.IMAP_HOST:
        return 0
    factory = imaplib.IMAP4_SSL if settings.IMAP_USE_SSL else imaplib.IMAP4
    count = 0
    try:
        with factory(settings.IMAP_HOST, settings.IMAP_PORT, timeout=30) as box:
            box.login(settings.IMAP_USER, settings.IMAP_PASSWORD)
            box.select(settings.IMAP_FOLDER)
            _, found = box.search(None, "UNSEEN")
            for number in found[0].split()[:100]:
                # PEEK leaves the message unread until it is safely stored.
                _, parts = box.fetch(number, "(BODY.PEEK[])")
                try:
                    services.record_inbound(parts[0][1])
                except Exception:
                    log.exception("Could not file inbound message %s", number)
                    continue
                box.store(number, "+FLAGS", "\\Seen")
                count += 1
    except (OSError, imaplib.IMAP4.error) as exc:
        log.warning("Inbox check failed: %s", exc)
    return count
