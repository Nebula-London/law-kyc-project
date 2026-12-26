import pytest
from django.core import mail
from django.db import connection, transaction
from django.db.utils import ProgrammingError

from cloud.backends import CloudError, FolderBackend
from cloud.tasks import sync_file, sync_pending
from core.models import AuditEvent, FirmSettings
from documents import localstore, naming
from documents import services as documents
from documents.models import DocumentType, MatterDocument, StoredFile, Submission

from .conftest import jpeg, pdf


def passport(matter):
    return matter.documents.get(name="Passport - Main Applicant")


def send(document, commit, *files):
    with commit():
        for data, name in files or [(jpeg(), "image_123.jpg")]:
            documents.stage_file(document, data, name)
        return documents.submit_document(document, "priya@example.com")


def cloud_files(tmp_path):
    root = tmp_path / "dropbox-demo"
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_new_matter_gets_its_folder_tree(matter, tmp_path):
    folder = tmp_path / "dropbox-demo/Clients/CL-00001_Priya-Sharma/IMM-1"
    assert (folder / "Proof of Identity").is_dir() and (folder / "Financial Records").is_dir()
    matter.refresh_from_db()
    assert matter.folder == "/Clients/CL-00001_Priya-Sharma/IMM-1" and matter.folder_ready_at


def test_upload_is_renamed_and_filed(matter, commit, tmp_path):
    submission = send(passport(matter), commit)
    stored = submission.files.get()
    assert stored.file_name.startswith("CL-00001_Passport-Main-Applicant_20") and stored.file_name.endswith("_v1.jpg")
    assert stored.sync == "synced" and stored.original_name == "image_123.jpg"
    assert cloud_files(tmp_path) == [f"Clients/CL-00001_Priya-Sharma/IMM-1/Proof of Identity/{stored.file_name}"]
    assert passport(matter).status == "under_review"


def test_several_pages_are_one_version(matter, commit):
    submission = send(passport(matter), commit, (jpeg(seed=1), "a.jpg"), (jpeg(seed=2), "b.jpg"), (pdf(2), "c.pdf"))
    names = [f.file_name.split("_v1")[1] for f in submission.files.all()]
    assert names == ["_p1of3.jpg", "_p2of3.jpg", "_p3of3.pdf"]


def test_reupload_archives_the_earlier_version(matter, commit, solicitor, tmp_path):
    first = send(passport(matter), commit)
    with commit():
        documents.review(first, solicitor, False, "Page 2 is blurry")
    assert passport(matter).status == "rejected"
    second = send(passport(matter), commit, (jpeg(seed=9), "again.jpg"))
    assert second.version == 2
    files = cloud_files(tmp_path)
    assert len(files) == 2
    assert any("/Archive/" in f and f.endswith("_v1.jpg") for f in files) and any("/Archive/" not in f and f.endswith("_v2.jpg") for f in files)
    first.refresh_from_db()
    assert first.decision == "rejected" and first.reason == "Page 2 is blurry", "history is kept"


def test_client_can_replace_before_review(matter, commit, solicitor):
    first = send(passport(matter), commit)
    send(passport(matter), commit, (jpeg(seed=4), "better.jpg"))
    first.refresh_from_db()
    assert first.decision == "replaced"
    with pytest.raises(documents.WorkflowError, match="newer version"):
        documents.review(first, solicitor, True)


def test_rejection_needs_a_reason(matter, commit, solicitor):
    submission = send(passport(matter), commit)
    with pytest.raises(documents.WorkflowError):
        documents.review(submission, solicitor, False, "   ")
    assert passport(matter).status == "under_review"


def test_approved_document_is_locked(matter, commit, solicitor):
    documents.review(send(passport(matter), commit), solicitor, True)
    with pytest.raises(documents.WorkflowError, match="already been approved"):
        documents.stage_file(passport(matter), jpeg(seed=5), "x.jpg")


def test_nothing_is_sent_until_the_client_submits(matter, commit, tmp_path, staff_browser, solicitor):
    stored = documents.stage_file(passport(matter), jpeg(), "x.jpg")
    with commit():
        sync_file(str(stored.pk))
    assert cloud_files(tmp_path) == [] and passport(matter).status == "pending"
    assert staff_browser(solicitor).get(f"/staff/files/{stored.pk}/").status_code == 404


def test_working_copies_are_encrypted_on_disk(matter):
    data = jpeg()
    stored = documents.stage_file(passport(matter), data, "x.jpg")
    raw = (localstore._folder() / stored.local_name).read_bytes()
    assert data[:200] not in raw and b"JFIF" not in raw
    assert localstore.read(stored.local_name) == data


def test_failed_sync_is_retried_and_nothing_is_lost(matter, commit, monkeypatch, tmp_path):
    def broken(self, path, data):
        raise CloudError("Dropbox is down")

    with monkeypatch.context() as patch:
        patch.setattr(FolderBackend, "upload", broken)
        stored = send(passport(matter), commit).files.get()
        assert stored.sync == "failed" and stored.sync_attempts == 1
    sync_pending()
    stored.refresh_from_db()
    assert stored.sync == "synced" and len(cloud_files(tmp_path)) == 1


def test_sync_is_safe_to_repeat(matter, commit, tmp_path):
    stored = send(passport(matter), commit).files.get()
    StoredFile.objects.filter(pk=stored.pk).update(sync="pending", cloud_path="")  # as if the reply was lost
    sync_file(str(stored.pk))
    assert len(cloud_files(tmp_path)) == 1


def test_version_archived_before_it_ever_synced(matter, commit, monkeypatch, tmp_path):
    with monkeypatch.context() as patch:
        patch.setattr(FolderBackend, "upload", lambda *a: (_ for _ in ()).throw(CloudError("down")))
        send(passport(matter), commit)
        send(passport(matter), commit, (jpeg(seed=3), "b.jpg"))
    sync_pending()
    files = cloud_files(tmp_path)
    assert len(files) == 2 and sum("/Archive/" in f for f in files) == 1


def test_file_read_back_from_cloud_after_local_copy_is_purged(matter, commit, settings, tmp_path):
    data = jpeg()
    stored = send(passport(matter), commit, (data, "x.jpg")).files.get()
    settings.LOCAL_COPY_DAYS = -1
    documents.purge_local_copies()
    stored.refresh_from_db()
    assert stored.local_name == "" and documents.read_file(stored) == (data, True)
    (tmp_path / "dropbox-demo" / stored.cloud_path.lstrip("/")).write_bytes(b"edited in Dropbox")
    assert documents.read_file(stored)[1] is False, "a changed file is reported"


def test_settings_changes_do_not_rewrite_what_a_client_was_asked(matter):
    kind = DocumentType.objects.get(name="Passport - Main Applicant")
    before = passport(matter).guidance
    kind.guidance, kind.is_archived = "Something else", True
    kind.save()
    assert passport(matter).guidance == before


def test_removing_a_started_request_keeps_its_history(matter, commit):
    send(passport(matter), commit)
    documents.set_requirements(matter, {})
    kept = MatterDocument.objects.filter(matter=matter)
    assert [d.name for d in kept] == ["Passport - Main Applicant"] and kept[0].is_withdrawn


def test_two_extras_with_one_name_get_different_files(matter):
    category = passport(matter).category
    documents.set_requirements(matter, {}, [{"name": "Letter", "category": category}, {"name": "Letter", "category": category}])
    assert set(matter.documents.values_list("file_label", flat=True)) == {"Letter", "Letter-2"}


def test_duplicate_page_is_refused(matter):
    documents.stage_file(passport(matter), jpeg(), "x.jpg")
    with pytest.raises(documents.WorkflowError, match="already added"):
        documents.stage_file(passport(matter), jpeg(), "x.jpg")


def test_database_refuses_a_rejection_without_a_reason(matter, commit):
    submission = send(passport(matter), commit)
    with pytest.raises(Exception, match="rejection_needs_reason"), transaction.atomic():
        Submission.objects.filter(pk=submission.pk).update(decision="rejected")


@pytest.mark.parametrize("sql", ["UPDATE core_auditevent SET summary = 'x'", "DELETE FROM core_auditevent"])
def test_audit_history_cannot_be_changed(matter, sql):
    assert AuditEvent.objects.exists()
    with pytest.raises(ProgrammingError, match="cannot be changed"), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql)


@pytest.mark.parametrize("name, expected", [
    ("Passport: Main/Applicant?", "Passport-Main-Applicant"), ("  ..hidden.. ", "hidden"), ("Zoë Müller-Łuk", "Zoë-Müller-Łuk"),
    ("../../etc/passwd", "etc-passwd"), ("😀", "Untitled"), ("a" * 200, "a" * 90), ("李 伟", "李-伟")])
def test_names_are_safe_for_dropbox(name, expected):
    assert naming.safe_segment(name) == expected


def test_naming_rules_are_configurable(matter, commit):
    firm = FirmSettings.load()
    firm.file_name_template = "{case_ref} {document_type} {version}"
    firm.save()
    assert send(passport(matter), commit).files.get().file_name == "IMM-1-Passport-Main-Applicant-1.jpg"


@pytest.mark.parametrize("field, value, message", [
    ("file_name_template", "{client_id}_{date}", "must contain"), ("file_name_template", "{document_type}_{version}_{secret}", "Unknown token"),
    ("file_name_template", "{document_type}_{version", "curly brackets"), ("file_name_template", "{version.__class__}{document_type}", "Unknown token"),
    ("client_folder_template", "/Clients/{client_name}", "must contain"), ("file_name_template", "a/{document_type}{version}", "cannot contain /")])
def test_bad_naming_rules_are_refused(field, value, message, reference):
    from staff.forms import NamingForm

    firm = FirmSettings.load()
    data = {n: getattr(firm, n) for n in NamingForm.Meta.fields} | {field: value}
    form = NamingForm(data, instance=firm)
    assert not form.is_valid() and message in str(form.errors[field])


def test_client_upload_through_the_browser(matter, client_browser, commit):
    from django.core.files.uploadedfile import SimpleUploadedFile

    browser = client_browser("priya@example.com")
    base = f"/portal/matters/{matter.pk}/documents/{passport(matter).pk}/"
    reply = browser.post(base + "upload/", {"file": SimpleUploadedFile("scan.pdf", pdf(2))})
    assert reply.status_code == 201 and reply.json()["file"]["pages"] == 2
    assert browser.post(base + "upload/", {"file": SimpleUploadedFile("virus.exe", b"MZ" + b"0" * 500)}).status_code == 422
    big = browser.post(base + "upload/", {"file": SimpleUploadedFile("big.jpg", b"\xff\xd8\xff" + b"0" * 5_100_000)})
    assert big.status_code == 413 and "5 MB" in big.json()["error"]
    with commit():
        assert browser.post(base + "submit/", {"note": "Both pages"}).status_code == 302
    assert Submission.objects.get().note == "Both pages"
    assert any("has sent 1 document" in m.subject for m in mail.outbox)
