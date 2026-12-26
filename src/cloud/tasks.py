import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from clients.models import Matter
from core import audit
from documents import localstore, naming
from documents.models import StoredFile

from .backends import CloudError, NotConnected, get_backend

log = logging.getLogger(__name__)
MAX_BACKOFF_MINUTES = 60


@shared_task
def sync_file(pk):
    """Brings one file's Dropbox location into line with target_path."""
    with transaction.atomic():
        stored = (
            StoredFile.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(pk=pk).exclude(sync=StoredFile.Sync.STAGED).first()
        )
        if stored is None or not stored.target_path:
            return
        if stored.sync == StoredFile.Sync.SYNCED:
            return
        try:
            backend = get_backend()
            if stored.cloud_path:
                stored.cloud_path = backend.move(stored.cloud_path, stored.target_path)
            else:
                stored.cloud_path = backend.upload(stored.target_path, localstore.read(stored.local_name))
        except NotConnected as exc:
            stored.sync_error = str(exc)
            stored.save(update_fields=["sync_error"])
            return
        except (CloudError, OSError) as exc:
            stored.sync = StoredFile.Sync.FAILED
            stored.sync_attempts += 1
            stored.sync_error = str(exc)[:500]
            stored.save()
            log.warning("Sync failed for %s (attempt %s): %s", stored.pk, stored.sync_attempts, exc)
            return
        # Dropbox may have added a suffix. Accept that path as final.
        stored.target_path = stored.cloud_path
        stored.sync = StoredFile.Sync.SYNCED
        stored.synced_at = timezone.now()
        stored.sync_error = ""
        stored.sync_attempts = 0
        stored.save()
        audit.record("files.synced", f"{stored.file_name} saved to {stored.cloud_path}", matter=stored.matter)


@shared_task
def sync_pending():
    """Safety net: retries failures with growing gaps and picks up anything missed."""
    now = timezone.now()
    for stored in StoredFile.objects.filter(sync__in=[StoredFile.Sync.PENDING, StoredFile.Sync.FAILED])[:200]:
        wait = min(2 ** min(stored.sync_attempts, 6), MAX_BACKOFF_MINUTES)
        if stored.sync == StoredFile.Sync.FAILED and stored.sync_attempts > 3 and now.minute % wait >= 2:
            continue
        sync_file.delay(str(stored.pk))
    stale = Matter.objects.filter(folder_ready_at=None, created_at__lt=now - timedelta(minutes=1)).exclude(folder="")
    for matter in stale[:50]:
        provision_folders.delay(str(matter.pk))


@shared_task
def provision_folders(matter_pk):
    """Creates the client folder, the matter folder and one sub-folder per category in use."""
    matter = Matter.objects.select_related("client").get(pk=matter_pk)
    try:
        backend = get_backend()
        parts = matter.folder.strip("/").split("/")
        for depth in range(1, len(parts) + 1):
            backend.ensure_folder("/" + "/".join(parts[:depth]))
        categories = {d.category for d in matter.documents.active().select_related("category")}
        for category in sorted(categories, key=lambda c: (c.position, c.name)):
            backend.ensure_folder(naming.category_folder(matter, category))
    except CloudError as exc:
        log.warning("Folder set-up failed for %s: %s", matter.case_reference, exc)
        return
    if matter.folder_ready_at is None:
        Matter.objects.filter(pk=matter.pk).update(folder_ready_at=timezone.now())
        audit.record("files.folder_created", f"Folder {matter.folder} created", matter=matter)
