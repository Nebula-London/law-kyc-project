"""Everything that changes a document's state goes through here."""
import hashlib
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from clients.models import Matter
from core import audit
from core.models import FirmSettings

from . import localstore, naming
from .inspection import check_upload
from .models import MatterDocument, StoredFile, Submission

Status = MatterDocument.Status
Decision = Submission.Decision


class WorkflowError(Exception):
    """The action no longer applies, for example two reviewers acting at once."""


# --- Choosing what to request ------------------------------------------------

def unique_label(matter, name, taken=None):
    taken = taken if taken is not None else set(matter.documents.values_list("file_label", flat=True))
    base = naming.safe_segment(name)[:52].rstrip("-")
    label, n = base, 2
    while label in taken:
        label, n = f"{base}-{n}", n + 1
    taken.add(label)
    return label


@transaction.atomic
def set_requirements(matter, choices, extras=(), request=None):
    """choices: {document_type: {"mandatory": bool, "guidance": str}}. Extras are
    one-off documents typed in for this case. Anything unticked is withdrawn, or
    deleted if the client has not touched it."""
    existing = {d.document_type_id: d for d in matter.documents.select_for_update() if d.document_type_id}
    taken = set(matter.documents.values_list("file_label", flat=True))
    added, removed = [], []
    for doc_type, options in choices.items():
        document = existing.pop(doc_type.pk, None)
        if document is None:
            document = MatterDocument(
                matter=matter, document_type=doc_type, category=doc_type.category, name=doc_type.name,
                file_label=unique_label(matter, doc_type.short_name or doc_type.name, taken),
                position=doc_type.position,
            )
            added.append(doc_type.name)
        elif document.is_withdrawn:
            document.is_withdrawn = False
            added.append(document.name)
        document.is_mandatory = options["mandatory"]
        document.guidance = options["guidance"]
        document.save()
    for document in existing.values():
        removed += _drop(document)
    for extra in extras:
        MatterDocument.objects.create(
            matter=matter, category=extra["category"], name=extra["name"], guidance=extra.get("guidance", ""),
            file_label=unique_label(matter, extra["name"], taken), is_mandatory=extra.get("mandatory", True),
            position=500,
        )
        added.append(extra["name"])
    if added or removed:
        parts = ([f"added {', '.join(added)}"] if added else []) + ([f"removed {', '.join(removed)}"] if removed else [])
        audit.record("documents.requirements_changed", f"Document list changed: {'; '.join(parts)}",
                     request=request, matter=matter)
    return added, removed


def _drop(document):
    if document.is_withdrawn:
        return []
    if document.files.exists() or document.submissions.exists():
        document.is_withdrawn = True
        document.save(update_fields=["is_withdrawn"])
    else:
        document.delete()
    return [document.name]


def withdraw(document, request=None):
    if _drop(document):
        audit.record("documents.withdrawn", f"No longer requesting {document.name}", request=request, matter=document.matter)


# --- Client side ---------------------------------------------------------------

@transaction.atomic
def stage_file(document, data, original_name, request=None):
    """Adds one checked file to the client's tray. Nothing is sent until they submit."""
    document = MatterDocument.objects.select_for_update().get(pk=document.pk)
    if not document.can_upload:
        raise WorkflowError("This document has already been approved, so nothing more is needed.")
    tray = document.files.filter(sync=StoredFile.Sync.STAGED)
    if tray.count() >= settings.MAX_FILES_PER_SUBMISSION:
        raise WorkflowError(f"You can send up to {settings.MAX_FILES_PER_SUBMISSION} files at a time.")
    checked = check_upload(data)
    if tray.filter(sha256=checked.sha256).exists():
        raise WorkflowError("You have already added that file.")
    return StoredFile.objects.create(
        matter=document.matter, document=document,
        position=(tray.aggregate(m=Max("position"))["m"] or 0) + 1,
        original_name=original_name[-255:], content_type=checked.content_type, size=len(checked.data),
        pages=checked.pages, sha256=checked.sha256, converted_from=checked.converted_from,
        local_name=localstore.write(checked.data),
    )


def unstage_file(stored):
    if stored.sync != StoredFile.Sync.STAGED:
        raise WorkflowError("That file has already been sent.")
    name = stored.local_name
    stored.delete()
    transaction.on_commit(lambda: localstore.delete(name), robust=True)


@transaction.atomic
def submit_document(document, submitted_by, note="", request=None):
    """Turns the tray into the next version, names the files and queues the sync."""
    firm = FirmSettings.load()
    document = MatterDocument.objects.select_for_update().select_related("matter__client", "category").get(pk=document.pk)
    if not document.can_upload:
        raise WorkflowError("This document has already been approved, so nothing more is needed.")
    files = list(document.files.filter(sync=StoredFile.Sync.STAGED).order_by("position"))
    if not files:
        raise WorkflowError("Add at least one photo or file first.")
    previous = document.latest
    if previous and previous.decision == Decision.WAITING:
        previous.decision = Decision.REPLACED
        previous.save(update_fields=["decision"])
    submission = Submission.objects.create(
        document=document, version=(previous.version if previous else 0) + 1, submitted_by=submitted_by, note=note[:500],
    )
    folder = naming.category_folder(document.matter, document.category)
    if previous:
        _archive_files(previous, folder)
    for position, stored in enumerate(files, 1):
        stored.position = position
        stored.submission = submission
        stored.file_name = naming.document_file_name(document, submission.version, stored, len(files), firm)
        stored.target_path = f"{folder}/{stored.file_name}"
        stored.sync = StoredFile.Sync.PENDING
        stored.save()
    document.status = Status.UNDER_REVIEW
    document.save(update_fields=["status"])
    _schedule_notice(document.matter, "submission_notice_at", firm.submission_notice_minutes)
    audit.record(
        "documents.submitted",
        f"{document.name} v{submission.version} submitted ({len(files)} file{'s' if len(files) != 1 else ''})",
        request=request, matter=document.matter, client=submitted_by,
        files=[{"name": f.file_name, "original": f.original_name, "sha256": f.sha256} for f in files],
    )
    _sync_after_commit([f.pk for f in files])
    return submission


def _archive_files(submission, folder):
    """Earlier versions are kept, in an Archive folder next to the current one."""
    moved = []
    for stored in submission.files.all():
        stored.target_path = f"{folder}/Archive/{stored.file_name}"
        stored.sync = StoredFile.Sync.PENDING
        stored.save(update_fields=["target_path", "sync"])
        moved.append(stored.pk)
    _sync_after_commit(moved)


def _sync_after_commit(ids):
    from cloud.tasks import sync_file

    for pk in ids:
        transaction.on_commit(lambda pk=pk: sync_file.delay(str(pk)), robust=True)


# --- Review -----------------------------------------------------------------------

@transaction.atomic
def review(submission, user, approve, reason="", request=None):
    firm = FirmSettings.load()
    document = MatterDocument.objects.select_for_update().select_related("matter").get(pk=submission.document_id)
    submission = Submission.objects.select_for_update().get(pk=submission.pk)
    if document.latest.pk != submission.pk:
        raise WorkflowError("The client has sent a newer version of this document. Please review that one.")
    if submission.decision == Decision.REPLACED:
        raise WorkflowError("This version was replaced by the client.")
    reason = reason.strip()
    if not approve and not reason:
        raise WorkflowError("Give a reason, so the client knows what to fix.")
    already_told = submission.client_told_at is not None
    submission.decision = Decision.APPROVED if approve else Decision.REJECTED
    submission.reason = "" if approve else reason
    submission.reviewed_by = user
    submission.reviewed_at = timezone.now()
    submission.client_told_at = None
    submission.save()
    document.status = Status.APPROVED if approve else Status.REJECTED
    document.save(update_fields=["status"])
    matter = document.matter
    if not approve:
        _schedule_notice(matter, "rejection_notice_at", firm.rejection_notice_minutes)
        if matter.next_reminder_at is None and matter.auto_reminders and matter.status == Matter.Status.OPEN:
            matter.plan_next_reminder(firm)
            matter.save(update_fields=["next_reminder_at"])
    audit.record(
        "documents.approved" if approve else "documents.rejected",
        f"{document.name} v{submission.version} " + ("approved" if approve else f"rejected: {reason}"),
        request=request, user=user, matter=matter, client_already_emailed=already_told,
    )
    return submission


def _schedule_notice(matter, field, minutes):
    """The first event opens the window and later ones join it."""
    from notifications.tasks import send_due_notices

    now = timezone.now()
    row = Matter.objects.select_for_update().get(pk=matter.pk)
    if getattr(row, field) is None:
        setattr(row, field, now + timedelta(minutes=minutes))
        row.save(update_fields=[field])
    setattr(matter, field, getattr(row, field))
    if minutes == 0:
        transaction.on_commit(lambda: send_due_notices.delay(), robust=True)


# --- Reading files ------------------------------------------------------------------

def read_file(stored):
    """Returns (bytes, unchanged). unchanged is False when the Dropbox copy no
    longer matches what the client sent."""
    from cloud.backends import get_backend

    if localstore.exists(stored.local_name):
        return localstore.read(stored.local_name), True
    data = get_backend().download(stored.cloud_path)
    return data, hashlib.sha256(data).hexdigest() == stored.sha256


# --- Housekeeping -------------------------------------------------------------------

def purge_stale_staged():
    cutoff = timezone.now() - timedelta(days=settings.STAGED_UPLOAD_DAYS)
    for stored in StoredFile.objects.filter(sync=StoredFile.Sync.STAGED, created_at__lt=cutoff):
        localstore.delete(stored.local_name)
        stored.delete()


def purge_local_copies():
    cutoff = timezone.now() - timedelta(days=settings.LOCAL_COPY_DAYS)
    rows = StoredFile.objects.filter(sync=StoredFile.Sync.SYNCED, synced_at__lt=cutoff).exclude(local_name="")
    for stored in rows:
        localstore.delete(stored.local_name)
        stored.local_name = ""
        stored.save(update_fields=["local_name"])


def store_generated_pdf(matter, data, folder, name):
    """Files a PDF the system made itself: the information form, letters, matter opening form."""
    stored = StoredFile.objects.create(
        matter=matter, original_name=name, file_name=name, content_type="application/pdf", size=len(data),
        sha256=hashlib.sha256(data).hexdigest(), local_name=localstore.write(data),
        target_path=f"{folder}/{name}", sync=StoredFile.Sync.PENDING,
    )
    _sync_after_commit([stored.pk])
    return stored
