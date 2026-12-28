"""Drives the real Dropbox SDK against an in-memory imitation of the Dropbox API.

This checks our calls, error handling and retries at the HTTP level. It does not
replace the live connection test in Settings, which needs a real account.
"""
import inspect
import json

import dropbox
import pytest
import requests

from cloud import tasks
from cloud.backends import CloudError, DropboxBackend, NotConnected, content_hash, get_backend
from cloud.models import DropboxConnection
from documents import services as documents
from documents.models import StoredFile

from .conftest import jpeg, submit


class FakeDropbox(requests.Session):
    def __init__(self):
        super().__init__()
        self.files, self.folders, self.calls, self.fail_next = {}, set(), [], []

    def reply(self, status, body=None, headers=None, content=None):
        response = requests.Response()
        response.status_code = status
        response._content = content if content is not None else json.dumps(body).encode()
        response._content_consumed = True
        response.headers.update({"Content-Type": "application/json", "x-dropbox-request-id": "test", **(headers or {})})
        return response

    def meta(self, path):
        data = self.files[path]
        return {"name": path.rsplit("/", 1)[1], "id": "id:" + "a" * 22, "client_modified": "2026-01-01T00:00:00Z", "server_modified": "2026-01-01T00:00:00Z",
                "rev": "0123456789abc", "size": len(data), "path_lower": path.lower(), "path_display": path, "content_hash": content_hash(data), "is_downloadable": True}

    def free(self, path):
        stem, dot, ext = path.rpartition(".")
        n = 1
        while f"{stem} ({n}){dot}{ext}" in self.files:
            n += 1
        return f"{stem} ({n}){dot}{ext}"

    def post(self, url, data=None, headers=None, **kwargs):
        route = url.split("/2/")[-1] if "/2/" in url else url
        if url.endswith("oauth2/token"):
            return self.reply(200, {"access_token": "sl.test", "expires_in": 14400, "token_type": "bearer"})
        if self.fail_next:
            return self.fail_next.pop(0)
        arg = json.loads((headers or {}).get("Dropbox-API-Arg") or data)
        self.calls.append((route, arg))
        if route == "files/create_folder_v2":
            if arg["path"] in self.folders:
                return self.reply(409, {"error_summary": "path/conflict/folder/", "error": {".tag": "path", "path": {".tag": "conflict", "conflict": {".tag": "folder"}}}})
            self.folders.add(arg["path"])
            return self.reply(200, {"metadata": {"name": arg["path"].rsplit("/", 1)[1], "id": "id:" + "b" * 22, "path_lower": arg["path"].lower(), "path_display": arg["path"]}})
        if route == "files/upload":
            path = arg["path"]
            if path in self.files and self.files[path] != data:
                path = self.free(path)
            self.files[path] = data
            return self.reply(200, self.meta(path))
        if route == "files/move_v2":
            if arg["from_path"] not in self.files:
                return self.reply(409, {"error_summary": "from_lookup/not_found/", "error": {".tag": "from_lookup", "from_lookup": {".tag": "not_found"}}})
            self.files[arg["to_path"]] = self.files.pop(arg["from_path"])
            return self.reply(200, {"metadata": {".tag": "file", **self.meta(arg["to_path"])}})
        if route == "files/upload_session/start":
            self.session = data
            return self.reply(200, {"session_id": "s1"})
        if route == "files/upload_session/append_v2":
            assert arg["cursor"]["offset"] == len(self.session)
            self.session += data
            return self.reply(200, {})
        if route == "files/upload_session/finish":
            assert arg["cursor"]["offset"] == len(self.session)
            self.files[arg["commit"]["path"]] = self.session
            return self.reply(200, self.meta(arg["commit"]["path"]))
        if route == "files/delete_v2":
            path = arg["path"]
            if path in self.folders:
                self.folders.discard(path)
                return self.reply(200, {"metadata": {".tag": "folder", "name": "x", "id": "id:" + "b" * 22, "path_lower": path.lower(), "path_display": path}})
            if path not in self.files:
                return self.reply(409, {"error_summary": "path_lookup/not_found/", "error": {".tag": "path_lookup", "path_lookup": {".tag": "not_found"}}})
            meta = self.meta(path)
            del self.files[path]
            return self.reply(200, {"metadata": {".tag": "file", **meta}})
        if route == "files/list_folder":
            path = arg["path"]
            inside = [f for f in self.files if f.startswith(path + "/")] + [f for f in self.folders if f.startswith(path + "/")]
            if path not in self.folders and not inside:
                return self.reply(409, {"error_summary": "path/not_found/", "error": {".tag": "path", "path": {".tag": "not_found"}}})
            entries = [{".tag": "folder", "name": f.rsplit("/", 1)[1], "id": "id:" + "b" * 22, "path_lower": f.lower(), "path_display": f} for f in inside[:1]]
            return self.reply(200, {"entries": entries, "cursor": "c", "has_more": False})
        if route == "files/get_metadata":
            if arg["path"] in self.files:
                return self.reply(200, {".tag": "file", **self.meta(arg["path"])})
            return self.reply(409, {"error_summary": "path/not_found/", "error": {".tag": "path", "path": {".tag": "not_found"}}})
        if route == "files/download":
            return self.reply(200, headers={"dropbox-api-result": json.dumps(self.meta(arg["path"]))}, content=self.files[arg["path"]])
        raise AssertionError(f"Unexpected call {route}")


@pytest.fixture
def fake(monkeypatch, settings):
    server = FakeDropbox()
    settings.CLOUD_BACKEND = "dropbox"
    settings.DROPBOX_APP_KEY, settings.DROPBOX_APP_SECRET, settings.DROPBOX_REFRESH_TOKEN = "key", "secret", "refresh"
    original = dropbox.Dropbox.__init__
    signature = inspect.signature(original)

    def start(self, *args, **kwargs):
        bound = signature.bind(self, *args, **kwargs)
        bound.arguments.update(session=server, max_retries_on_error=0, max_retries_on_rate_limit=0)
        original(*bound.args, **bound.kwargs)

    monkeypatch.setattr(dropbox.Dropbox, "__init__", start)
    return server


def test_content_hash_matches_dropbox_rules():
    # Two blocks: the digest of the joined block digests.
    import hashlib
    data = b"x" * (4 * 1024 * 1024 + 5)
    parts = hashlib.sha256(data[:4 * 1024 * 1024]).digest() + hashlib.sha256(data[4 * 1024 * 1024:]).digest()
    assert content_hash(data) == hashlib.sha256(parts).hexdigest()


def test_upload_never_overwrites(fake, db):
    backend = get_backend()
    assert backend.upload("/a/b.pdf", b"one") == "/a/b.pdf"
    assert backend.upload("/a/b.pdf", b"one") == "/a/b.pdf", "the same file again is fine"
    assert backend.upload("/a/b.pdf", b"two") == "/a/b (1).pdf"
    assert fake.files["/a/b.pdf"] == b"one"
    assert backend.download("/a/b.pdf") == b"one"


def test_existing_folder_is_not_an_error(fake, db):
    backend = get_backend()
    backend.ensure_folder("/Clients")
    backend.ensure_folder("/Clients")


def test_move_that_already_happened_is_accepted(fake, db):
    fake.files["/x/Archive/a.jpg"] = b"1"
    assert get_backend().move("/x/a.jpg", "/x/Archive/a.jpg") == "/x/Archive/a.jpg"
    with pytest.raises(CloudError):
        get_backend().move("/x/missing.jpg", "/x/Archive/missing.jpg")


def test_corrupted_upload_is_noticed(fake, db, monkeypatch):
    monkeypatch.setattr("cloud.backends.content_hash", lambda data: "0" * 64)
    with pytest.raises(CloudError, match="different file"):
        get_backend().upload("/a.pdf", b"one")


def test_whole_workflow_on_dropbox(fake, make_matter, commit, solicitor):
    matter = make_matter()
    assert "/Clients/CL-00001_Priya-Sharma/IMM-1/Proof of Identity" in fake.folders
    document = matter.documents.get(name="Passport - Main Applicant")
    for seed in (1, 2):
        with commit():
            documents.stage_file(document, jpeg(seed=seed), "x.jpg")
            submission = submit(document)
        with commit():
            documents.review(submission, solicitor, False, "Blurry")
    assert len(fake.files) == 2 and len([f for f in fake.files if "/Archive/" in f and "_v1" in f]) == 1


@pytest.mark.parametrize("status, body", [
    (429, {"error_summary": "too_many_write_operations/", "error": {"reason": {".tag": "too_many_write_operations"}}}),
    (401, {"error_summary": "expired_access_token/", "error": {".tag": "expired_access_token"}}), (500, "oops")])
def test_dropbox_trouble_leaves_the_file_waiting(fake, make_matter, commit, status, body):
    matter = make_matter()
    document = matter.documents.first()
    documents.stage_file(document, jpeg(), "x.jpg")
    fake.fail_next = [fake.reply(status, body), fake.reply(status, body), fake.reply(status, body)]
    with commit():
        submission = submit(document)
    stored = submission.files.get()
    assert stored.sync == "failed" and stored.local_name
    fake.fail_next = []
    tasks.sync_file(str(stored.pk))
    stored.refresh_from_db()
    assert stored.sync == "synced"


def test_files_wait_until_dropbox_is_connected(fake, settings, make_matter, commit, solicitor, staff_browser):
    settings.DROPBOX_REFRESH_TOKEN = ""
    matter = make_matter()
    with pytest.raises(NotConnected):
        get_backend()
    document = matter.documents.first()
    with commit():
        documents.stage_file(document, jpeg(), "x.jpg")
        submit(document)
    assert StoredFile.objects.get().sync == "pending"
    settings.CLOUD_BACKEND = "dropbox"
    assert b"Dropbox is not connected" in staff_browser(solicitor).get("/staff/").content
    DropboxConnection(refresh_token="refresh", account_name="Firm", connected_by=solicitor).save()
    with commit():
        tasks.sync_pending()
    assert StoredFile.objects.get().sync == "synced"


def test_team_accounts_work_from_the_team_space(fake, solicitor):
    DropboxConnection(refresh_token="refresh", account_name="Firm", root_namespace="12345", connected_by=solicitor).save()
    assert DropboxBackend.connect().client._headers["Dropbox-API-Path-Root"] == '{".tag": "root", "root": "12345"}'


def test_refresh_token_is_encrypted(solicitor):
    from django.db import connection

    DropboxConnection(refresh_token="very-secret", account_name="Firm", connected_by=solicitor).save()
    with connection.cursor() as cursor:
        cursor.execute("SELECT refresh_token FROM cloud_dropboxconnection")
        assert "very-secret" not in cursor.fetchone()[0]


def test_case_archive_on_dropbox(fake, make_matter, commit, solicitor, monkeypatch):
    """Zips, uploads in several pieces, removes the originals, and leaves a stranger's file alone."""
    from clients.models import Matter
    from clients.services import close_matter, reopen_matter

    monkeypatch.setattr(DropboxBackend, "CHUNK", 1000)
    matter = make_matter()
    document = matter.documents.get(name="Passport - Main Applicant")
    with commit():
        documents.stage_file(document, jpeg(), "x.jpg")
        stored = submit(document).files.get()
    by_hand = f"{matter.folder}/Financial Records/added by staff.txt"
    fake.files[by_hand] = b"not ours"
    with commit():
        close_matter(Matter.objects.get(pk=matter.pk), solicitor)
    left = sorted(fake.files)
    assert len(left) == 2 and by_hand in left and any(f.endswith(".zip") and "Case-Archive" in f for f in left)
    assert f"{matter.folder}/Proof of Identity" not in fake.folders and f"{matter.folder}/Financial Records" in fake.folders
    with commit():
        reopen_matter(Matter.objects.get(pk=matter.pk), solicitor)
    stored.refresh_from_db()
    assert stored.sync == "synced" and stored.cloud_path in fake.files
