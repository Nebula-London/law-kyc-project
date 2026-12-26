"""Turns the naming templates from Settings into Dropbox paths and file names."""
import re
import string
import unicodedata

from django.core.exceptions import ValidationError
from django.utils import timezone

FOLDER_TOKENS = {"client_id", "client_name", "case_ref"}
FILE_TOKENS = FOLDER_TOKENS | {"document_type", "category", "date", "version"}
SAMPLE = {
    "client_id": "CL-00042", "client_name": "Priya-Sharma", "case_ref": "IMM-2026-0042",
    "document_type": "Passport-Main-Applicant", "category": "Proof-of-Identity", "date": "20260314", "version": "1",
}


def safe_segment(value, fallback="Untitled", spaces="-"):
    """One path segment that Dropbox, Windows and macOS all accept."""
    value = unicodedata.normalize("NFKC", str(value))
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', " ", value)
    # Dropbox refuses emoji and other astral or unassigned characters in names.
    value = "".join(c for c in value if ord(c) <= 0xFFFF and unicodedata.category(c) not in {"So", "Cs", "Cn", "Co", "Cf"})
    value = re.sub(r"\s+", spaces, value.strip(" .-_"))
    value = re.sub(r"-{2,}", "-", value)[:90].strip(" .-_")
    return value or fallback


def tokens_in(template):
    try:
        parts = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ValidationError("Check the curly brackets in this template.") from exc
    if any(spec or conversion for _, field, spec, conversion in parts if field is not None):
        raise ValidationError("Use plain tokens such as {client_id}, without formatting.")
    return {field for _, field, _, _ in parts if field is not None}


def validate_template(template, allowed, required=()):
    used = tokens_in(template)
    unknown = used - set(allowed)
    if unknown:
        raise ValidationError(f"Unknown token: {', '.join('{%s}' % u for u in sorted(unknown))}.")
    missing = set(required) - used
    if missing:
        raise ValidationError(f"This template must contain {', '.join('{%s}' % m for m in sorted(missing))}.")
    if re.search(r'[\\:*?"<>|]', template):
        raise ValidationError('These characters are not allowed: \\ : * ? " < > |')


def _path(template, values):
    segments = [s for s in template.format(**values).split("/") if s.strip()]
    return "/".join(re.sub(r"\s+", " ", s).strip(" .") for s in segments)


def client_values(client):
    return {"client_id": client.code, "client_name": safe_segment(client.full_name), "case_ref": ""}


def matter_values(matter):
    return {**client_values(matter.client), "case_ref": safe_segment(matter.case_reference)}


def client_folder(client, firm):
    return "/" + _path(firm.client_folder_template, client_values(client))


def matter_folder(matter, firm):
    sub = _path(firm.matter_folder_template, matter_values(matter)) if firm.matter_folder_template.strip() else ""
    return matter.client.folder + (f"/{sub}" if sub else "")


def category_folder(matter, category):
    return f"{matter.folder}/{safe_segment(category.name, spaces=' ')}"


def document_file_name(document, version, stored, total, firm):
    """CL-00042_Passport_20260314_v1.pdf, or ..._v1_p2of3.jpg when a version has several files."""
    values = {
        **matter_values(document.matter),
        "document_type": document.file_label,
        "category": safe_segment(document.category.name),
        "date": timezone.localdate().strftime("%Y%m%d"),
        "version": version,
    }
    stem = safe_segment(firm.file_name_template.format(**values).replace("/", "-"))
    suffix = f"_p{stored.position}of{total}" if total > 1 else ""
    return f"{stem}{suffix}.{stored.extension}"


def docket_file_name(matter, version, firm):
    values = {
        **matter_values(matter), "document_type": "Client-Information-Form", "category": "",
        "date": timezone.localdate().strftime("%Y%m%d"), "version": version,
    }
    return safe_segment(firm.docket_name_template.format(**values).replace("/", "-")) + ".pdf"
