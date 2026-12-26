from types import SimpleNamespace

from django.conf import settings
from django.template.loader import render_to_string
from django.utils import timezone
from weasyprint import HTML

from core.models import FirmSettings

from . import services


def _no_network(url, *args, **kwargs):
    """Documents are self-contained. Client text must never make the server fetch a URL."""
    raise ValueError("External resources are not allowed in generated PDFs")


def html_to_pdf(html):
    return HTML(string=html, url_fetcher=_no_network).write_pdf()


def docket_pdf(docket):
    form = docket.questionnaire
    snapshot = docket.snapshot
    # Read sections and answers from the snapshot, not from the live form.
    frozen = SimpleNamespace(route=form.route, sections=snapshot["sections"])
    answers = snapshot["answers"]
    submitted = timezone.localtime(docket.submitted_at)
    gaps = None
    if "addresses" in frozen.sections and answers.get("addresses"):
        gaps = services.address_gaps(frozen, answers["addresses"], submitted.date())
    return html_to_pdf(render_to_string("pdf/docket.html", {
        "firm": FirmSettings.load(), "docket": docket, "matter": form.matter, "route_name": snapshot["route"],
        "content": services.present(frozen, answers), "gaps": gaps, "submitted": submitted,
        "absence": services.absences(frozen, answers, submitted.date()),
        "queries": form.flags.filter(answered_at__isnull=False), "is_demo": settings.APP_ENV == "demo",
    }))
