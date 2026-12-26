"""Turns what the browser sent into a stored value, with an error when it is not usable."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from .countries import COUNTRY_SET

MAX_ROWS = 200
NI_PATTERN = re.compile(r"(?!BG|GB|NK|KN|TN|NT|ZZ)[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z]\d{6}[A-D]")


def parse_date(value):
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def is_blank(value):
    return value is None or value == "" or value == []


def tidy(question, raw):
    """Makes the value safe to store. Drafts may still be incomplete or wrong."""
    if question.type == "rows":
        if not isinstance(raw, list):
            return []
        rows = []
        for item in raw[:MAX_ROWS]:
            if isinstance(item, dict):
                rows.append({c.key: tidy(c, item.get(c.key)) for c in question.columns})
        return rows
    if question.type == "multi":
        return [o for o in question.options if isinstance(raw, list) and o in raw]
    if raw is None or isinstance(raw, (dict, list)):
        return ""
    text = str(raw).replace("\x00", "")
    text = text.strip()[: 4000 if question.type == "textarea" else 300]
    if question.type == "yesno":
        return text if text in ("yes", "no") else ""
    if question.type == "select":
        return text if text in question.options else ""
    if question.type == "country":
        return text if text in COUNTRY_SET else ""
    if question.type == "ni":
        return re.sub(r"\s", "", text).upper()
    if question.type == "money":
        return re.sub(r"[£,\s]", "", text)
    return text


def error_for(question, value):
    """Returns a message, or "" when the value is acceptable."""
    if is_blank(value):
        if not question.required:
            return ""
        return {
            "yesno": "Choose yes or no.", "select": "Choose an answer.", "country": "Choose a country.",
            "date": "Enter a date.", "rows": f"Add at least one {question.row_name}.",
        }.get(question.type, "This is needed.")
    kind = question.type
    if kind == "date":
        parsed = parse_date(value)
        if parsed is None or parsed.year < 1900 or parsed.year > 2100:
            return "Enter a real date."
        if question.when == "past" and parsed > timezone.localdate():
            return "This date is in the future."
    elif kind == "email":
        try:
            validate_email(value)
        except ValidationError:
            return "Enter a full email address."
    elif kind == "phone":
        if not re.fullmatch(r"\+?[\d\s().-]{7,25}", value):
            return "Enter a telephone number."
    elif kind == "ni":
        if not NI_PATTERN.fullmatch(value):
            return "Enter a National Insurance number, like QQ 12 34 56 C."
    elif kind == "soc":
        if not re.fullmatch(r"\d{4}", value):
            return "A SOC code is four digits."
    elif kind == "money":
        try:
            amount = Decimal(value)
            if not amount.is_finite() or amount < 0 or amount > 10**10:
                raise InvalidOperation
        except InvalidOperation:
            return "Enter an amount in pounds, using numbers only."
    elif kind == "number":
        if not re.fullmatch(r"\d{1,3}", value):
            return "Enter a whole number."
    elif kind == "rows":
        problems = row_errors(question, value)
        if problems:
            return f"Check {question.row_name} {min(int(k) for k in problems) + 1}."
    return ""


def row_errors(question, rows):
    """{"0": {"from": "Enter a date."}} for a repeating question."""
    found = {}
    for index, row in enumerate(rows):
        errors = {c.key: e for c in question.columns if (e := error_for(c, row.get(c.key)))}
        start, end = parse_date(row.get("from")), parse_date(row.get("to"))
        if start and end and end < start and "to" not in errors:
            errors["to"] = "This is before the start date."
        if errors:
            found[str(index)] = errors
    return found
