"""Builds each workflow email from the current state of the matter."""
from django.utils import timezone
from django.utils.formats import date_format

from accounts.models import User
from core import audit
from core.models import FirmSettings
from documents.models import MatterDocument, Submission

from .services import queue_email


def _plural(count, singular, plural=None):
    return f"{count} {singular if count == 1 else plural or singular + 's'}"


def staff_recipients(matter):
    firm = FirmSettings.load()
    people = [matter.responsible.email] if matter.responsible.is_active else []
    if firm.team_email:
        people.append(firm.team_email)
    if not people:  # the person it is assigned to has left, so somebody still has to hear about it
        people = list(User.objects.filter(is_firm_admin=True, is_active=True).values_list("email", flat=True))
    return list(dict.fromkeys(p.lower() for p in people if p))


def client_context(matter):
    return {
        "first_name": matter.client.first_name,
        "client_name": matter.client.full_name,
        "case_reference": matter.case_reference,
        "matter_title": matter.title,
        "due": date_format(matter.due_on, "l j F") if matter.due_on else "",
        "contact_name": matter.responsible.display_name,
    }


def outstanding(matter):
    """What the client still has to do. Drives reminders and the 'complete' state."""
    documents = list(matter.documents.for_client_action().select_related("category"))
    needed = [d for d in documents if d.is_mandatory or d.status == MatterDocument.Status.REJECTED]
    form = getattr(matter, "questionnaire", None)
    form_open = form is not None and form.waiting_on_client
    return {"documents": needed, "form": form if form_open else None, "any": bool(needed or form_open)}


def send_invitation(matter, user, request=None):
    grouped = {}
    for document in matter.documents.active().select_related("category"):
        grouped.setdefault(document.category.name, []).append(
            {"name": document.name, "mandatory": document.is_mandatory}
        )
    form = getattr(matter, "questionnaire", None)
    context = {
        **client_context(matter),
        "groups": [{"name": name, "documents": docs} for name, docs in grouped.items()],
        "has_form": form is not None,
        "sla_days": FirmSettings.load().sla_days,
        "link_target": "",
    }
    return queue_email("documents_requested", matter.client.email, context, matter=matter, created_by=user)


def tell_staff_about_submissions(matter):
    fresh = Submission.objects.filter(
        document__matter=matter, staff_told_at=None
    ).exclude(decision=Submission.Decision.REPLACED).select_related("document__category").prefetch_related("files")
    rows = [
        {
            "name": s.document.name, "category": s.document.category.name, "version": s.version,
            "resolves_rejection": s.version > 1, "files": [f.file_name for f in s.files.all()], "note": s.note,
        }
        for s in sorted(fresh, key=lambda s: s.submitted_at)
    ]
    if not rows:
        return
    waiting = matter.documents.active().filter(status=MatterDocument.Status.UNDER_REVIEW).count()
    context = {
        **client_context(matter), "items": rows, "waiting": waiting,
        "count_label": _plural(len(rows), "document"), "review_path": f"/staff/matters/{matter.pk}/?status=under_review",
    }
    for address in staff_recipients(matter):
        queue_email("client_submitted", address, context, matter=matter)
    fresh.update(staff_told_at=timezone.now())


def tell_client_about_decisions(matter, user=None):
    """One email covering every decision since the last one, accepted and rejected together."""
    from documents.services import unsent_decisions

    rows = unsent_decisions(matter)
    if not rows or matter.status != matter.Status.OPEN:
        return None
    rejected = [s for s in rows if s.decision == Submission.Decision.REJECTED]
    accepted = [s for s in rows if s.decision == Submission.Decision.APPROVED]
    parts = ([f"{len(accepted)} accepted"] if accepted else []) + ([f"{len(rejected)} to send again"] if rejected else [])
    context = {
        **client_context(matter), "summary": ", ".join(parts),
        "accepted": [s.document.name for s in accepted],
        "rejected": [{"name": s.document.name, "reason": s.reason, "guidance": s.document.guidance} for s in rejected],
        "still_needed": [d.name for d in outstanding(matter)["documents"] if d.status == MatterDocument.Status.PENDING],
        "link_target": f"doc:{rejected[0].document_id}" if len(rejected) == 1 else "docs",
    }
    row = queue_email("documents_reviewed", matter.client.email, context, matter=matter, created_by=user)
    Submission.objects.filter(pk__in=[s.pk for s in rows]).update(client_told_at=timezone.now())
    audit.record("client.told_results", f"Review results emailed to {matter.client.email}: {context['summary']}", user=user, matter=matter)
    return row


def send_reminder(matter, user=None, request=None):
    """Returns the email, or None when there is nothing left to chase."""
    todo = outstanding(matter)
    if not todo["any"]:
        return None
    documents = todo["documents"]
    labels = []
    if documents:
        labels.append(_plural(len(documents), "document"))
    if todo["form"]:
        labels.append("your information form")
    context = {
        **client_context(matter),
        "outstanding_label": " and ".join(labels),
        "documents": [
            {"name": d.name, "rejected": d.status == MatterDocument.Status.REJECTED,
             "reason": d.latest.reason if d.status == MatterDocument.Status.REJECTED and d.latest else "",
             "unsent": d.files.filter(sync="staged").exists()}
            for d in documents
        ],
        "form_progress": todo["form"].progress if todo["form"] else None,
        "overdue": matter.is_overdue,
        "link_target": "docs" if documents and not todo["form"] else "",
    }
    row = queue_email("reminder", matter.client.email, context, matter=matter, created_by=user)
    now = timezone.now()
    matter.last_reminder_at = now
    matter.reminders_sent += 0 if user else 1
    matter.plan_next_reminder()
    matter.save(update_fields=["last_reminder_at", "reminders_sent", "next_reminder_at"])
    audit.record(
        "client.reminded", f"Reminder sent to {matter.client.email} about {context['outstanding_label']}",
        request=request, user=user, matter=matter, automatic=user is None,
    )
    return row
