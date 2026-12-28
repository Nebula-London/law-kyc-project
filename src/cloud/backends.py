"""Where client files end up. Dropbox in production, a plain folder in the demo.

Both offer the same operations, and each one is safe to repeat.
"""
import hashlib
import shutil
from pathlib import Path

import dropbox
from django.conf import settings
from dropbox.common import PathRoot
from dropbox.exceptions import ApiError, AuthError, DropboxException
from dropbox.files import CommitInfo, UploadSessionCursor, WriteMode


class CloudError(Exception):
    pass


class NotConnected(CloudError):
    pass


def content_hash(data):
    """Dropbox's own checksum: SHA-256 over the SHA-256 of each 4 MB block."""
    block = 4 * 1024 * 1024
    digests = b"".join(hashlib.sha256(data[i:i + block]).digest() for i in range(0, len(data), block))
    return hashlib.sha256(digests).hexdigest()


def file_content_hash(path):
    digests = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(4 * 1024 * 1024):
            digests.update(hashlib.sha256(block).digest())
    return digests.hexdigest()


class DropboxBackend:
    label = "Dropbox"
    CHUNK = 32 * 1024 * 1024  # Dropbox wants multiples of 4 MB

    def __init__(self, client):
        self.client = client

    @classmethod
    def connect(cls):
        from .models import DropboxConnection

        connection = DropboxConnection.current()
        token = connection.refresh_token if connection else settings.DROPBOX_REFRESH_TOKEN
        if not token:
            raise NotConnected("Dropbox has not been connected yet.")
        client = dropbox.Dropbox(
            oauth2_refresh_token=token, app_key=settings.DROPBOX_APP_KEY,
            app_secret=settings.DROPBOX_APP_SECRET, timeout=60,
            # The SDK would otherwise wait out rate limits for ever and block the worker.
            max_retries_on_rate_limit=2, max_retries_on_error=2,
        )
        if connection and connection.root_namespace:
            # Team accounts: work from the team space, not one person's private folder.
            client = client.with_path_root(PathRoot.root(connection.root_namespace))
        return cls(client)

    def ensure_folder(self, path):
        try:
            self.client.files_create_folder_v2(path)
        except ApiError as exc:
            error = exc.error
            if error.is_path() and error.get_path().is_conflict() and error.get_path().get_conflict().is_folder():
                return
            raise CloudError(f"Could not create {path}: {error}") from exc
        except (AuthError, DropboxException) as exc:
            raise CloudError(str(exc)) from exc

    def upload(self, path, data):
        """Never overwrites. If a different file has the name, Dropbox adds a
        suffix and the real path is returned."""
        try:
            meta = self.client.files_upload(data, path, mode=WriteMode.add, autorename=True, mute=True)
        except (ApiError, AuthError, DropboxException) as exc:
            raise CloudError(f"Upload failed: {exc}") from exc
        if meta.content_hash != content_hash(data):
            raise CloudError("Dropbox received a different file from the one we sent.")
        return meta.path_display

    def move(self, source, target):
        self.ensure_folder(target.rsplit("/", 1)[0])
        try:
            return self.client.files_move_v2(source, target, autorename=True).metadata.path_display
        except ApiError as exc:
            error = exc.error
            if error.is_from_lookup() and error.get_from_lookup().is_not_found() and self.exists(target):
                return target  # an earlier attempt moved it, then lost the reply
            raise CloudError(f"Move failed: {error}") from exc
        except (AuthError, DropboxException) as exc:
            raise CloudError(str(exc)) from exc

    def exists(self, path):
        try:
            self.client.files_get_metadata(path)
            return True
        except ApiError:
            return False
        except (AuthError, DropboxException) as exc:
            raise CloudError(str(exc)) from exc

    def download(self, path):
        try:
            return self.client.files_download(path)[1].content
        except (ApiError, AuthError, DropboxException) as exc:
            raise CloudError(f"Download failed: {exc}") from exc

    def upload_file(self, path, local):
        """For case archives, which can be far bigger than one request allows."""
        commit = CommitInfo(path=path, mode=WriteMode.add, autorename=True, mute=True)
        size = Path(local).stat().st_size
        try:
            with open(local, "rb") as handle:
                session = self.client.files_upload_session_start(handle.read(self.CHUNK)).session_id
                while handle.tell() < size:
                    cursor = UploadSessionCursor(session_id=session, offset=handle.tell())
                    self.client.files_upload_session_append_v2(handle.read(self.CHUNK), cursor)
                cursor = UploadSessionCursor(session_id=session, offset=size)
                meta = self.client.files_upload_session_finish(b"", cursor, commit)
        except (ApiError, AuthError, DropboxException) as exc:
            raise CloudError(f"Upload failed: {exc}") from exc
        if meta.content_hash != file_content_hash(local):
            raise CloudError("Dropbox received a different archive from the one we sent.")
        return meta.path_display

    def chunks(self, path):
        """Yields a large file a piece at a time."""
        try:
            yield from self.client.files_download(path)[1].iter_content(1024 * 1024)
        except (ApiError, AuthError, DropboxException) as exc:
            raise CloudError(f"Download failed: {exc}") from exc

    def delete(self, path):
        """Deleting something already gone counts as done."""
        try:
            self.client.files_delete_v2(path)
        except ApiError as exc:
            error = exc.error
            if not (error.is_path_lookup() and error.get_path_lookup().is_not_found()):
                raise CloudError(f"Could not delete {path}: {error}") from exc
        except (AuthError, DropboxException) as exc:
            raise CloudError(str(exc)) from exc

    def remove_if_empty(self, path):
        """Never removes a folder that still holds something, such as a file staff added by hand."""
        try:
            listing = self.client.files_list_folder(path, limit=1)
        except ApiError:
            return
        except (AuthError, DropboxException) as exc:
            raise CloudError(str(exc)) from exc
        if not listing.entries and not listing.has_more:
            self.delete(path)

    def web_link(self, path):
        from urllib.parse import quote

        return "https://www.dropbox.com/home" + quote(path)


class FolderBackend:
    """Writes the same structure to a folder on the server (demo or optional production storage)."""

    @property
    def label(self):
        return "Demo folder" if not settings.IS_PRODUCTION else "Server folder"

    def __init__(self, root=None):
        self.root = (root or settings.DATA_DIR / "dropbox-demo").resolve()

    def _local(self, path):
        target = (self.root / path.lstrip("/")).resolve()
        if not target.is_relative_to(self.root):
            raise CloudError("Path is outside the storage folder.")
        return target

    def ensure_folder(self, path):
        self._local(path).mkdir(parents=True, exist_ok=True)

    def _free_name(self, target):
        candidate, n = target, 1
        while candidate.exists():
            candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
            n += 1
        return candidate

    def upload(self, path, data):
        target = self._local(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() == data:
            return path
        target = self._free_name(target)
        target.write_bytes(data)
        return "/" + str(target.relative_to(self.root))

    def move(self, source, target):
        origin, goal = self._local(source), self._local(target)
        if not origin.exists():
            if goal.exists():
                return target
            raise CloudError(f"{source} is missing.")
        goal.parent.mkdir(parents=True, exist_ok=True)
        goal = self._free_name(goal)
        shutil.move(origin, goal)
        return "/" + str(goal.relative_to(self.root))

    def exists(self, path):
        return self._local(path).exists()

    def download(self, path):
        try:
            return self._local(path).read_bytes()
        except OSError as exc:
            raise CloudError(f"{path} is missing.") from exc

    def upload_file(self, path, local):
        target = self._local(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target = self._free_name(target)
        partial = target.with_name(f".{target.name}.partial")
        shutil.copyfile(local, partial)
        if file_content_hash(partial) != file_content_hash(local):
            partial.unlink(missing_ok=True)
            raise CloudError("The archive was not written correctly.")
        partial.replace(target)
        return "/" + str(target.relative_to(self.root))

    def chunks(self, path):
        try:
            with open(self._local(path), "rb") as handle:
                while block := handle.read(1024 * 1024):
                    yield block
        except OSError as exc:
            raise CloudError(f"{path} is missing.") from exc

    def delete(self, path):
        self._local(path).unlink(missing_ok=True)

    def remove_if_empty(self, path):
        folder = self._local(path)
        if folder != self.root and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()

    def web_link(self, path):
        return ""


def get_backend():
    return DropboxBackend.connect() if settings.CLOUD_BACKEND == "dropbox" else FolderBackend()


def is_ready():
    """Is there somewhere to put files? Used for the warning on the dashboard."""
    from .models import DropboxConnection

    if settings.CLOUD_BACKEND != "dropbox":
        return True
    return bool(settings.DROPBOX_REFRESH_TOKEN or DropboxConnection.current())
