"""Checks every upload on the server, whatever the browser claimed it was.

A file is kept byte for byte as the client sent it, because it is evidence.
It is only rewritten when it has to be: phone formats a browser cannot show
(HEIC, WebP) become JPEG, and a PDF containing scripts has them removed.
"""
import hashlib
import socket
import struct
from dataclasses import dataclass
from io import BytesIO

import pikepdf
import pillow_heif
from django.conf import settings
from PIL import Image, ImageOps, UnidentifiedImageError

pillow_heif.register_heif_opener()
MAX_PIXELS = 80_000_000  # above any phone camera default; a tiny file can claim far more

HEIC_BRANDS = {b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1"}


class UploadRejected(Exception):
    """Message is shown to the client as it stands."""


@dataclass
class CheckedFile:
    data: bytes
    content_type: str
    pages: int = 1
    converted_from: str = ""

    @property
    def sha256(self):
        return hashlib.sha256(self.data).hexdigest()


def detect(data):
    if b"%PDF-" in data[:1024]:
        return "application/pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp" and data[8:12] in HEIC_BRANDS:
        return "image/heic"
    return None


def check_upload(data):
    if not data:
        raise UploadRejected("That file is empty. Please choose it again.")
    if len(data) >= settings.MAX_UPLOAD_BYTES:
        raise UploadRejected("That file is over 5 MB. Please send a smaller copy or split it into parts.")
    kind = detect(data)
    if kind is None:
        raise UploadRejected("We can only accept photos (JPG, PNG, HEIC) and PDF files.")
    scan_for_viruses(data)
    if kind == "application/pdf":
        return _check_pdf(data)
    return _check_image(data, kind)


def _check_pdf(data):
    try:
        with pikepdf.open(BytesIO(data)) as pdf:
            pages = len(pdf.pages)
            if pdf.is_encrypted and not pdf.allow.extract and not pdf.allow.print_highres:
                raise UploadRejected(
                    "This PDF is locked against printing. Please send an unlocked copy or photos of the pages."
                )
            cleaned = _remove_active_content(pdf)
            if cleaned:
                out = BytesIO()
                pdf.save(out)
    except pikepdf.PasswordError as exc:
        raise UploadRejected(
            "This PDF needs a password to open, so we cannot read it. Bank statements often do. "
            "Please save an unlocked copy (open it, then print to PDF) or send photos of the pages."
        ) from exc
    except pikepdf.PdfError as exc:
        raise UploadRejected("This PDF is damaged and will not open. Please send it again or use photos.") from exc
    if not 1 <= pages <= settings.MAX_PDF_PAGES:
        raise UploadRejected(f"This PDF has {pages} pages. The most we can accept in one file is {settings.MAX_PDF_PAGES}.")
    if cleaned:
        data = out.getvalue()
        if len(data) >= settings.MAX_UPLOAD_BYTES:
            raise UploadRejected("That file is over 5 MB. Please send a smaller copy or split it into parts.")
        return CheckedFile(data, "application/pdf", pages, "PDF with scripts or attachments removed")
    return CheckedFile(data, "application/pdf", pages)


def _remove_active_content(pdf):
    changed = False
    root = pdf.Root
    for key in ("/OpenAction", "/AA"):
        if key in root:
            # A plain "open at page 1" destination is harmless and very common.
            if key == "/OpenAction" and isinstance(root[key], pikepdf.Array):
                continue
            action = root[key]
            if key == "/OpenAction" and isinstance(action, pikepdf.Dictionary) and action.get("/S") == "/GoTo":
                continue
            del root[key]
            changed = True
    names = root.get("/Names")
    if isinstance(names, pikepdf.Dictionary):
        for key in ("/JavaScript", "/EmbeddedFiles"):
            if key in names:
                del names[key]
                changed = True
    for page in pdf.pages:
        if "/AA" in page.obj:
            del page.obj["/AA"]
            changed = True
        for annot in page.obj.get("/Annots", []):
            if not isinstance(annot, pikepdf.Dictionary):
                continue
            action = annot.get("/A")
            if isinstance(action, pikepdf.Dictionary) and action.get("/S") in ("/JavaScript", "/Launch"):
                del annot["/A"]
                changed = True
            if "/AA" in annot:
                del annot["/AA"]
                changed = True
    return changed


def _check_image(data, kind):
    try:
        with Image.open(BytesIO(data)) as image:
            # The size is read from the header, so this runs before any memory is used.
            if image.width * image.height > MAX_PIXELS:
                raise UploadRejected("That picture has too many pixels. Please take a new photo with your phone's normal camera setting.")
            image.load()
            if min(image.size) < 200:
                raise UploadRejected("That picture is too small to read. Please take a new photo of the document.")
            if kind in ("image/jpeg", "image/png"):
                return CheckedFile(data, kind)
            picture = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise UploadRejected("That picture is damaged and will not open. Please take or choose it again.") from exc
    return CheckedFile(_to_jpeg(picture), "image/jpeg", 1, kind)


def _to_jpeg(picture):
    quality = 90
    while True:
        out = BytesIO()
        picture.save(out, "JPEG", quality=quality, optimize=True)
        if out.tell() < settings.MAX_UPLOAD_BYTES:
            return out.getvalue()
        if quality > 65:
            quality -= 10
        else:
            picture = picture.resize((picture.width * 4 // 5, picture.height * 4 // 5), Image.LANCZOS)


def scan_for_viruses(data):
    """Speaks clamd's INSTREAM protocol. If scanning is on but unreachable, the upload is refused."""
    if not settings.CLAMAV_HOST:
        return
    try:
        with socket.create_connection((settings.CLAMAV_HOST, settings.CLAMAV_PORT), timeout=30) as conn:
            conn.sendall(b"zINSTREAM\0")
            for start in range(0, len(data), 65536):
                chunk = data[start:start + 65536]
                conn.sendall(struct.pack("!L", len(chunk)) + chunk)
            conn.sendall(struct.pack("!L", 0))
            reply = b""
            while part := conn.recv(4096):
                reply += part
    except OSError as exc:
        raise UploadRejected("We cannot check files for viruses right now. Please try again in a few minutes.") from exc
    text = reply.decode(errors="replace").strip("\0\n ")
    if text.endswith("FOUND"):
        raise UploadRejected("Our virus check stopped this file, so it has not been saved. Please send a clean copy.")
    if not text.endswith("OK"):
        raise UploadRejected("We could not check that file for viruses. Please try again in a few minutes.")
