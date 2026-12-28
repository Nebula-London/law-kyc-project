import logging
import zipfile
from datetime import timedelta

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from cloud.backends import CloudError

from . import archive
from .models import CaseArchive

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=65)


@shared_task(time_limit=3600, soft_time_limit=3500)
def process_archive(pk):
    """Claims the case first, so the timer cannot start a second copy of a long job."""
    now = timezone.now()
    claimed = CaseArchive.objects.filter(pk=pk, state__in=CaseArchive.WORKING).filter(
        Q(claimed_at=None) | Q(claimed_at__lt=now - LEASE)).update(claimed_at=now)
    if not claimed:
        return
    row = CaseArchive.objects.select_related("matter__client", "requested_by").get(pk=pk)
    try:
        archive.run(row)
    except (archive.ArchiveError, CloudError, OSError, KeyError, zipfile.BadZipFile) as exc:
        log.warning("Archive work for %s will be retried: %s", row.matter.case_reference, exc)
        CaseArchive.objects.filter(pk=pk).update(error=str(exc)[:500])
    finally:
        CaseArchive.objects.filter(pk=pk).update(claimed_at=None)


@shared_task
def process_archives():
    """Carries on with anything interrupted by a restart or a storage outage."""
    for pk in CaseArchive.objects.filter(state__in=CaseArchive.WORKING).values_list("pk", flat=True):
        process_archive.delay(str(pk))
