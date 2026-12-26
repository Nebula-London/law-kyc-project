import socket
import struct
import threading
from io import BytesIO

import pikepdf
import pillow_heif
import pytest
from PIL import Image

from documents.inspection import UploadRejected, check_upload

from .conftest import jpeg, pdf


def test_good_files_are_kept_byte_for_byte():
    for data, kind in ((jpeg(), "image/jpeg"), (pdf(3), "application/pdf")):
        checked = check_upload(data)
        assert checked.data == data and checked.content_type == kind and not checked.converted_from
    assert check_upload(pdf(3)).pages == 3


def test_iphone_heic_becomes_jpeg():
    out = BytesIO()
    pillow_heif.from_pillow(Image.new("RGB", (800, 600), "white")).save(out)
    checked = check_upload(out.getvalue())
    assert checked.content_type == "image/jpeg" and checked.converted_from == "image/heic"
    assert Image.open(BytesIO(checked.data)).size == (800, 600)


def test_password_protected_pdf_explains_itself():
    locked = pdf(1, encryption=pikepdf.Encryption(owner="o", user="u"))
    with pytest.raises(UploadRejected, match="needs a password"):
        check_upload(locked)


def test_scripts_are_removed_from_pdfs():
    def nasty(document):
        document.Root.OpenAction = pikepdf.Dictionary(S=pikepdf.Name.JavaScript, JS=pikepdf.String("app.alert(1)"))
    checked = check_upload(pdf(1, nasty))
    assert checked.converted_from and b"app.alert" not in checked.data
    with pikepdf.open(BytesIO(checked.data)) as cleaned:
        assert "/OpenAction" not in cleaned.Root


@pytest.mark.parametrize("data, message", [
    (b"", "empty"), (b"%PDF-1.7 not really", "damaged"), (b"\xff\xd8\xff" + b"0" * 900, "damaged"), (b"PK\x03\x04 a docx", "only accept"),
    (b"<svg onload=alert(1)>", "only accept"), (b"\xff\xd8\xff" + b"0" * 5_000_000, "over 5 MB")])
def test_bad_files_are_refused(data, message):
    with pytest.raises(UploadRejected, match=message):
        check_upload(data)


def test_exactly_five_megabytes_is_too_big():
    data = jpeg()
    with pytest.raises(UploadRejected, match="over 5 MB"):
        check_upload(data + b"\0" * (5_000_000 - len(data)))
    assert check_upload(data + b"\0" * (4_999_999 - len(data)))


def test_tiny_picture_is_refused():
    with pytest.raises(UploadRejected, match="too small"):
        check_upload(jpeg((100, 100)))


def test_picture_that_would_exhaust_memory_is_refused():
    out = BytesIO()
    Image.new("1", (12_000, 12_000)).save(out, "PNG")  # 144 million pixels in a few kilobytes
    assert len(out.getvalue()) < 100_000
    with pytest.raises(UploadRejected, match="too many pixels"):
        check_upload(out.getvalue())


def fake_clamd(reply):
    server = socket.create_server(("127.0.0.1", 0))
    received = {}

    def serve():
        conn, _ = server.accept()
        with conn:
            stream = conn.makefile("rb")
            received["command"] = stream.read(10)
            body = b""
            while size := struct.unpack("!L", stream.read(4))[0]:
                body += stream.read(size)
            received["body"] = body
            conn.sendall(reply)
    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], received


def test_virus_scan(settings):
    data = jpeg()
    settings.CLAMAV_HOST = "127.0.0.1"
    settings.CLAMAV_PORT, received = fake_clamd(b"stream: OK\0")
    assert check_upload(data).data == data
    assert received == {"command": b"zINSTREAM\0", "body": data}
    settings.CLAMAV_PORT, _ = fake_clamd(b"stream: Eicar-Test-Signature FOUND\0")
    with pytest.raises(UploadRejected, match="virus check stopped"):
        check_upload(data)


def test_uploads_stop_when_the_scanner_is_down(settings):
    settings.CLAMAV_HOST, settings.CLAMAV_PORT = "127.0.0.1", 1
    with pytest.raises(UploadRejected, match="cannot check files"):
        check_upload(jpeg())
