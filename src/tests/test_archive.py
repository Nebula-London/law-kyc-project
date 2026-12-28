import csv
import io
import zipfile

import pytest

from clients.models import Matter
from clients.services import close_matter, reopen_matter
from cloud.backends import CloudError, FolderBackend
from core.models import AuditEvent
from documents import services as documents
from documents.models import CaseArchive, StoredFile
from documents.tasks import process_archives

from .conftest import jpeg, pdf, submit


@pytest.fixture
def busy(matter, commit, solicitor):
    """Two versions of one document, one of another, and a file the client never submitted."""
    passport = matter.documents.get(name="Passport - Main Applicant")
    with commit():
        documents.stage_file(passport, jpeg(seed=1), "=first.jpg")
        first = submit(passport)
    with commit():
        documents.review(first, solicitor, False, "Blurry")
        documents.stage_file(passport, jpeg(seed=2), "second.jpg")
        documents.stage_file(matter.documents.get(name="Marriage Certificate"), pdf(2), "marriage.pdf")
        documents.submit_all(matter, "priya@example.com")
    documents.stage_file(matter.documents.get(name="Employer Letter"), jpeg(seed=3), "never-sent.jpg")
    return matter


def fresh(matter):
    return Matter.objects.get(pk=matter.pk)


def on_disk(tmp_path):
    root = tmp_path / "dropbox-demo"
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_closing_zips_everything_and_removes_the_separate_copies(busy, commit, solicitor, tmp_path):
    originals = {f.sha256 for f in busy.files.exclude(sync="staged")}
    before = on_disk(tmp_path)
    assert len(before) == 3
    with commit():
        close_matter(fresh(busy), solicitor)
    archive = CaseArchive.objects.get()
    left = on_disk(tmp_path)
    assert archive.state == "ready" and archive.file_count == 3 and len(left) == 1
    assert left[0].startswith("Clients/CL-00001_Priya-Sharma/IMM-1_Priya-Sharma_Case-Archive_") and left[0].endswith(".zip")
    with zipfile.ZipFile(tmp_path / "dropbox-demo" / left[0]) as bundle:
        names = [n for n in bundle.namelist() if not n.endswith(".csv")]
        assert {f"Clients/CL-00001_Priya-Sharma/IMM-1/{n}" for n in names} == set(before), "same folders and names inside"
        import hashlib
        assert {hashlib.sha256(bundle.read(n)).hexdigest() for n in names} == originals
        table = list(csv.DictReader(io.StringIO(bundle.read("Contents of this archive.csv").decode("utf-8-sig"))))
    row = next(r for r in table if r["Version"] == "1" and r["Reason"])
    assert row["Decision"] == "Rejected" and row["Reason"] == "Blurry" and row["Name the client gave it"] == "'=first.jpg"
    assert "never-sent.jpg" not in str(table)
    assert not list((tmp_path / "files").glob("*.enc")) or len(list((tmp_path / "files").glob("*.enc"))) == 1, "only the unsubmitted file remains"
    assert not list((tmp_path / "working").iterdir()), "no readable copies left behind"


def test_reopening_puts_every_file_back(busy, commit, solicitor, tmp_path):
    before = on_disk(tmp_path)
    contents = {f.pk: documents.read_file(f)[0] for f in busy.files.exclude(sync="staged")}
    with commit():
        close_matter(fresh(busy), solicitor)
    stored = StoredFile.objects.get(pk=next(iter(contents)))
    with pytest.raises(CloudError, match="inside the case archive"):
        documents.read_file(stored)
    with commit():
        reopen_matter(fresh(busy), solicitor)
    assert [f for f in on_disk(tmp_path) if not f.endswith(".zip")] == before
    assert {pk: documents.read_file(StoredFile.objects.get(pk=pk))[0] for pk in contents} == contents
    # Closing again replaces the old ZIP rather than collecting them.
    CaseArchive.objects.update(requested_at=busy.created_at)
    with commit():
        close_matter(fresh(busy), solicitor)
    assert len(on_disk(tmp_path)) == 1 and CaseArchive.objects.get().state == "ready"


def test_originals_survive_any_failure_while_zipping(busy, commit, solicitor, tmp_path, monkeypatch):
    before = on_disk(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(FolderBackend, "upload_file", lambda *a: (_ for _ in ()).throw(CloudError("Dropbox is down")))
        with commit():
            close_matter(fresh(busy), solicitor)
        archive = CaseArchive.objects.get()
        assert archive.state == "zipping" and "Dropbox is down" in archive.error and on_disk(tmp_path) == before
    process_archives()
    assert CaseArchive.objects.get().state == "ready" and len(on_disk(tmp_path)) == 1


def test_interrupted_clean_up_carries_on(busy, commit, solicitor, tmp_path, monkeypatch):
    real, calls = FolderBackend.delete, []

    def flaky(self, path):
        calls.append(path)
        if len(calls) == 3:
            raise CloudError("connection lost")
        real(self, path)

    with monkeypatch.context() as patch:
        patch.setattr(FolderBackend, "delete", flaky)
        with commit():
            close_matter(fresh(busy), solicitor)
        assert CaseArchive.objects.get().state == "cleaning"
    process_archives()
    assert CaseArchive.objects.get().state == "ready" and len(on_disk(tmp_path)) == 1


def test_damaged_archive_is_never_restored_from(busy, commit, solicitor, tmp_path):
    with commit():
        close_matter(fresh(busy), solicitor)
    (tmp_path / "dropbox-demo" / on_disk(tmp_path)[0]).write_bytes(b"tampered")
    with commit():
        reopen_matter(fresh(busy), solicitor)
    archive = CaseArchive.objects.get()
    assert archive.state == "restoring" and "not the one that was saved" in archive.error


def test_purge_needs_the_case_reference_typed_out(busy, commit, solicitor, assistant, staff_browser, tmp_path):
    url = f"/staff/matters/{busy.pk}/close/"
    helper = staff_browser(assistant)
    assert helper.post(url, {"files": "purge", "confirm": "IMM-1"}).status_code == 404
    assert fresh(busy).status == "open", "not their client"
    browser = staff_browser(solicitor)
    browser.post(url, {"files": "purge", "confirm": "IMM-2"})
    assert fresh(busy).status == "open" and len(on_disk(tmp_path)) == 3, "wrong reference"
    with commit():
        browser.post(url, {"files": "purge", "confirm": "IMM-1"})
    assert fresh(busy).status == "closed" and CaseArchive.objects.get().state == "purged"
    assert on_disk(tmp_path) == [] and not list((tmp_path / "files").glob("*.enc"))
    # The record of what happened outlives the files.
    assert busy.documents.exists() and AuditEvent.objects.filter(action="case.purged", user=solicitor).exists()
    page = browser.get(f"/staff/matters/{busy.pk}/").content.decode()
    assert "permanently deleted" in page and solicitor.display_name in page


def test_archive_then_purge_later(busy, commit, solicitor, staff_browser, tmp_path):
    browser = staff_browser(solicitor)
    with commit():
        browser.post(f"/staff/matters/{busy.pk}/close/", {"files": "archive"})
    reply = browser.get(f"/staff/matters/{busy.pk}/archive/")
    body = b"".join(reply.streaming_content)
    assert int(reply["Content-Length"]) == len(body) and zipfile.is_zipfile(io.BytesIO(body))
    with commit():
        browser.post(f"/staff/matters/{busy.pk}/close/", {"files": "purge", "confirm": "IMM-1"})
    assert on_disk(tmp_path) == [] and browser.get(f"/staff/matters/{busy.pk}/archive/").status_code == 404


def test_a_file_staff_added_by_hand_is_never_deleted(busy, commit, solicitor, tmp_path):
    folder = tmp_path / "dropbox-demo/Clients/CL-00001_Priya-Sharma/IMM-1"
    (folder / "Proof of Identity" / "notes.txt").write_text("by hand")
    with commit():
        close_matter(fresh(busy), solicitor, purge=True)
    assert on_disk(tmp_path) == ["Clients/CL-00001_Priya-Sharma/IMM-1/Proof of Identity/notes.txt"]


def test_a_running_job_is_not_started_twice_or_overtaken(busy, commit, solicitor):
    from django.utils import timezone

    from documents.tasks import process_archive

    CaseArchive.objects.create(matter=busy, state="zipping", requested_at=timezone.now(), claimed_at=timezone.now(), requested_by=solicitor)
    process_archive(str(CaseArchive.objects.get().pk))
    assert CaseArchive.objects.get().state == "zipping"
    with pytest.raises(documents.WorkflowError, match="try again"):
        close_matter(fresh(busy), solicitor, purge=True)


def test_case_without_files_just_closes(matter, solicitor):
    close_matter(matter, solicitor)
    assert not CaseArchive.objects.exists()
