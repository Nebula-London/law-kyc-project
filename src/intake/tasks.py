import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from core import audit
from core.models import FirmSettings
from documents import naming
from documents.models import StoredFile

from .models import Docket

log = logging.getLogger(__name__)


@shared_task
def build_docket(pk):
    """Compiles the PDF, files it in Dropbox and archives the version before it."""
    from cloud.tasks import sync_file

    from .pdf import docket_pdf
    from documents.services import store_generated_pdf
    from practice.services import on_form_submitted

    with transaction.atomic():
        docket = (
            Docket.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("questionnaire__matter__client", "questionnaire__route").filter(pk=pk, file=None).first()
        )
        if docket is None:
            return
        matter = docket.questionnaire.matter
        firm = FirmSettings.load()
        folder = f"{matter.folder}/{naming.safe_segment(firm.docket_folder, spaces=' ')}"
        name = naming.docket_file_name(matter, docket.version, firm)
        docket.file = store_generated_pdf(matter, docket_pdf(docket), folder, name)
        docket.save(update_fields=["file"])
        for older in docket.questionnaire.dockets.filter(version__lt=docket.version, file__isnull=False).select_related("file"):
            if "/Archive/" not in older.file.target_path:
                older.file.target_path = f"{folder}/Archive/{older.file.file_name}"
                older.file.sync = StoredFile.Sync.PENDING
                older.file.save(update_fields=["target_path", "sync"])
                transaction.on_commit(lambda f=older.file_id: sync_file.delay(str(f)), robust=True)
        on_form_submitted(matter)
        audit.record("form.pdf_created", f"{name} created", matter=matter, sha256=docket.file.sha256)


@shared_task
def build_missing_dockets():
    cutoff = timezone.now() - timedelta(minutes=2)
    for pk in Docket.objects.filter(file=None, submitted_at__lt=cutoff).values_list("pk", flat=True)[:20]:
        build_docket.delay(str(pk))
