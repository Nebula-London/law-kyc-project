from django import template
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def get(mapping, key):
    return mapping.get(key) if mapping else None


@register.filter
def filesize(value):
    value = int(value or 0)
    return f"{value / 1_000_000:.1f} MB" if value >= 1_000_000 else f"{max(1, round(value / 1000))} KB"


STATUS = {
    "pending": ("Pending", "circle"), "under_review": ("Under review", "clock"), "approved": ("Approved", "check"),
    "rejected": ("Rejected", "cross"), "staged": ("Saved", "circle"), "synced": ("In Dropbox", "check"),
    "failed": ("Sync failed", "cross"), "archived": ("In the archive", "file"), "purged": ("Deleted", "cross"),
}
CLIENT_WORDS = {
    "pending": "Not uploaded", "under_review": "Under review", "approved": "Accepted", "rejected": "Action required",
    "staged": "Saved, not submitted",
}


@register.inclusion_tag("partials/status.html")
def status(value, audience="staff"):
    text, icon = STATUS.get(value, (value, "circle"))
    if audience == "client":
        text = CLIENT_WORDS.get(value, text)
    return {"value": value, "text": text, "icon": icon}


@register.inclusion_tag("partials/icon.html")
def icon(name, size=20):
    return {"name": name, "size": size}


@register.simple_tag(takes_context=True)
def query(context, **changes):
    """The current query string with some parameters replaced."""
    params = context["request"].GET.copy()
    for key, value in changes.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return "?" + params.urlencode() if params else "?"


@register.filter
def css_string(value):
    """Escapes text for use inside a quoted CSS string (the PDF footers)."""
    return mark_safe("".join(c if c.isascii() and c.isalnum() else f"\\{ord(c):x} " for c in str(value)))
