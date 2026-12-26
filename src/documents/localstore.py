"""Encrypted working copies on the server, kept until Dropbox has the file."""
import os
import uuid

from django.conf import settings

from core.crypto import decrypt_bytes, encrypt_bytes


def _folder():
    folder = settings.DATA_DIR / "files"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write(data):
    name = f"{uuid.uuid4().hex}.enc"
    path = _folder() / name
    temporary = path.with_suffix(".tmp")
    with open(temporary, "wb") as handle:
        handle.write(encrypt_bytes(data))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    return name


def read(name):
    return decrypt_bytes((_folder() / name).read_bytes())


def exists(name):
    return bool(name) and (_folder() / name).is_file()


def delete(name):
    if name:
        (_folder() / name).unlink(missing_ok=True)
