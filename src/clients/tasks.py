from celery import shared_task
from django.db import transaction
from django.utils import timezone

from core.models import FirmSettings
from notifications import notices

from .models import Matter


@shared_task
def send_due_reminders():
    firm = FirmSettings.load()
    now = timezone.now()
    if not firm.reminders_enabled:
        return
    due = Matter.objects.filter(status=Matter.Status.OPEN, auto_reminders=True, next_reminder_at__lte=now)
    for pk in due.values_list("pk", flat=True):
        with transaction.atomic():
            matter = (
                Matter.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("client", "responsible").filter(pk=pk, next_reminder_at__lte=now).first()
            )
            if matter is None:
                continue
            sent = matter.reminders_sent < firm.reminder_max and notices.send_reminder(matter)
            if not sent:
                # Nothing to chase, or the limit is reached. A rejection starts the clock again.
                matter.next_reminder_at = None
                matter.save(update_fields=["next_reminder_at"])
