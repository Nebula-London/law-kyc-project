"""Turns a closed case into one ZIP, puts it back if the case reopens, or deletes the files.

The order matters. A ZIP is built, read back and compared with every original,
stored, and checked again before any original is removed.
"""
import csv
import hashlib
import io
import shutil
import uuid
import zipfile
from contextlib import contextmanager

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from cloud.backends import get_backend
from core import audit

from . import localstore, naming
from .models import CaseArchive, StoredFile
from .services import read_file

State = CaseArchive.State
Sync = StoredFile.Sync
MANIFEST = "Contents of this archive.csv"


class ArchiveError(Exception):
    pass


@contextmanager
def _workspace():
    folder = settings.DATA_DIR / "working" / uuid.uuid4().hex
    folder.mkdir(parents=True, mode=0o700)
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def clear_abandoned_workspaces():
    """Only a crash leaves one behind. They hold readable copies, so they must not linger."""
    root = settings.DATA_DIR / "working"
    cutoff = timezone.now().timestamp() - 86400
    for folder in root.iterdir() if root.is_dir() else []:
        if folder.stat().st_mtime < cutoff:
            shutil.rmtree(folder, ignore_errors=True)


def _held(matter):
    """Every file on the case except ones the client saved but never submitted."""
    return matter.files.exclude(sync__in=[Sync.STAGED, Sync.PURGED]).select_related(
        "submission__reviewed_by", "document__category").order_by("target_path", "pk")


def _safe(cell):
    return f"'{cell}" if isinstance(cell, str) and cell[:1] in "=+-@\t\r" else cell


def _manifest(matter, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["File", "Document", "Document ID", "Version", "Decision", "Reason", "Submitted", "Reviewed by", "Reviewed",
                     "Name the client gave it", "SHA-256", "Matches what the client sent"])
    for name, stored, digest in rows:
        s, d = stored.submission, stored.document
        writer.writerow([_safe(c) for c in (
            name, d.name if d else "", d.doc_id if d else "", s.version if s else "", s.get_decision_display() if s else "",
            s.reason if s else "", f"{timezone.localtime(s.submitted_at):%Y-%m-%d %H:%M}" if s else "",
            s.reviewed_by.display_name if s and s.reviewed_by else "", f"{timezone.localtime(s.reviewed_at):%Y-%m-%d %H:%M}" if s and s.reviewed_at else "",
            stored.original_name, digest, "Yes" if digest == stored.sha256 else "No, it was changed afterwards")])
    return "\ufeff" + out.getvalue()


def _inside(matter, stored, taken):
    """Keeps the folder layout of the case inside the ZIP."""
    path = stored.cloud_path or stored.target_path
    name = path.removeprefix(matter.folder).strip("/") or stored.file_name
    stem, dot, extension = name.rpartition(".")
    candidate, n = name, 1
    while candidate.lower() in taken:
        candidate, n = f"{stem} ({n}){dot}{extension}", n + 1
    taken.add(candidate.lower())
    return candidate


def zip_case(archive):
    matter = archive.matter
    backend = get_backend()
    with _workspace() as folder:
        local = folder / "case.zip"
        rows, taken = [], {MANIFEST.lower()}
        with zipfile.ZipFile(local, "w", zipfile.ZIP_DEFLATED) as bundle:
            for stored in _held(matter):
                data, _ = read_file(stored)
                name = _inside(matter, stored, taken)
                bundle.writestr(name, data)
                rows.append((name, stored, hashlib.sha256(data).hexdigest()))
            bundle.writestr(MANIFEST, _manifest(matter, rows))
        with zipfile.ZipFile(local) as bundle:
            for name, _, digest in rows:
                if hashlib.sha256(bundle.read(name)).hexdigest() != digest:
                    raise ArchiveError(f"{name} did not survive being zipped.")
        # Noted before the upload, so a copy left by an interrupted attempt is always known about.
        archive.cloud_path = f"{matter.client.folder}/{naming.archive_file_name(matter, archive.requested_at)}"
        archive.save(update_fields=["cloud_path"])
        backend.delete(archive.cloud_path)
        path = backend.upload_file(archive.cloud_path, local)
        whole = hashlib.sha256()
        with open(local, "rb") as handle:
            while block := handle.read(1024 * 1024):
                whole.update(block)
        size = local.stat().st_size
    with transaction.atomic():
        for name, stored, _ in rows:
            StoredFile.objects.filter(pk=stored.pk).update(archive_name=name, sync=Sync.ARCHIVED, sync_error="")
        archive.cloud_path, archive.size, archive.sha256, archive.file_count = path, size, whole.hexdigest(), len(rows)
        archive.state = State.CLEANING
        archive.save()
        audit.record("case.archived", f"{len(rows)} files zipped into {path}", matter=matter, sha256=archive.sha256)


def _forget(backend, stored):
    """Removes the separate copies of one file. Safe to repeat."""
    if stored.cloud_path:
        backend.delete(stored.cloud_path)
    localstore.delete(stored.local_name)
    StoredFile.objects.filter(pk=stored.pk).update(cloud_path="", local_name="")


def _tidy_folders(backend, matter, paths):
    folders = {matter.folder}
    for path in paths:
        while (path := path.rpartition("/")[0]).startswith(f"{matter.folder}/"):
            folders.add(path)
    for folder in sorted(folders, key=len, reverse=True):
        backend.remove_if_empty(folder)


def clean_up(archive):
    backend, matter = get_backend(), archive.matter
    files = list(matter.files.filter(sync=Sync.ARCHIVED))
    for stored in files:
        _forget(backend, stored)
    if archive.replaces_path and archive.replaces_path != archive.cloud_path:
        backend.delete(archive.replaces_path)
    _tidy_folders(backend, matter, [f.target_path for f in files])
    _finish(archive, State.READY, replaces_path="")


def restore_case(archive):
    """Unpacks into the encrypted working store, then the normal sync puts each file back in its folder."""
    from cloud.tasks import sync_file

    matter = archive.matter
    files = list(matter.files.filter(sync=Sync.ARCHIVED))
    if not files:  # reopened before the zipping had begun
        return _finish(archive, State.RESTORED)
    with _workspace() as folder:
        local, whole = folder / "case.zip", hashlib.sha256()
        with open(local, "wb") as handle:
            for block in get_backend().chunks(archive.cloud_path):
                whole.update(block)
                handle.write(block)
        if whole.hexdigest() != archive.sha256:
            raise ArchiveError("The archive in storage is not the one that was saved, so nothing was restored.")
        with zipfile.ZipFile(local) as bundle:
            for stored in files:
                name = localstore.write(bundle.read(stored.archive_name))
                StoredFile.objects.filter(pk=stored.pk).update(local_name=name, cloud_path="", sync=Sync.PENDING, sync_attempts=0)
    # The ZIP stays where it is until the case is closed again and a new one replaces it.
    _finish(archive, State.RESTORED)
    audit.record("case.restored", f"{len(files)} files restored from the case archive", matter=matter)
    for stored in files:
        sync_file.delay(str(stored.pk))
    return None


def purge_case(archive):
    """Deletes every file on the case. The record of what was asked for, sent and decided stays."""
    backend, matter = get_backend(), archive.matter
    files = list(matter.files.exclude(sync=Sync.PURGED))
    for stored in files:
        _forget(backend, stored)
        StoredFile.objects.filter(pk=stored.pk).update(sync=Sync.PURGED)
    for path in {archive.cloud_path, archive.replaces_path} - {""}:
        backend.delete(path)
    _tidy_folders(backend, matter, [f.target_path for f in files])
    _finish(archive, State.PURGED, cloud_path="", replaces_path="", size=0)
    audit.record("case.purged", f"{len(files)} files permanently deleted", matter=matter, user=archive.requested_by)


def _finish(archive, state, **values):
    archive.state, archive.finished_at, archive.error = state, timezone.now(), ""
    for name, value in values.items():
        setattr(archive, name, value)
    archive.save()


STEPS = {State.ZIPPING: zip_case, State.CLEANING: clean_up, State.RESTORING: restore_case, State.PURGING: purge_case}


def run(archive):
    while archive.state in STEPS:
        STEPS[archive.state](archive)

