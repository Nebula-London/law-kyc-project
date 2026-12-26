from django.db import transaction
from django.utils import timezone

from core import audit
from notifications import notices
from notifications.services import queue_email

from . import residence, schema, values
from .models import Answer, AnswerFlag, Docket, Questionnaire

Status = Questionnaire.Status


class NotEditable(Exception):
    pass


class Incomplete(Exception):
    def __init__(self, problems):
        super().__init__("The form is not complete.")
        self.problems = problems


def configure(matter, route, sections, request=None):
    """Adds, changes or removes the questionnaire for a matter."""
    form = getattr(matter, "questionnaire", None)
    if route is None:
        if form is None:
            return None
        if form.started_at or form.dockets.exists():
            raise NotEditable("The client has already started the information form, so it cannot be removed.")
        form.delete()
        matter.refresh_from_db()
        audit.record("form.removed", "Information form removed", request=request, matter=matter)
        return None
    sections = [key for key, _ in schema.TOGGLES if key in sections]
    if not sections:
        raise NotEditable("Switch on at least one section of the information form.")
    if form is None:
        form = Questionnaire.objects.create(matter=matter, route=route, sections=sections)
        audit.record("form.added", f"{route.name} information form added", request=request, matter=matter)
    elif form.route_id != route.pk or form.sections != sections:
        if form.status in (Status.SUBMITTED, Status.ACCEPTED):
            raise NotEditable("The information form has been submitted. Send a question back to the client to reopen it.")
        form.route, form.sections = route, sections
        form.progress = progress(form, answers_for(form))["percent"]
        form.save()
        audit.record("form.changed", "Information form sections changed", request=request, matter=matter, sections=sections)
    return form


def answers_for(form):
    return {a.key: a.value for a in form.answers.all()}


def label(form, text):
    return text.replace("{address_years}", str(form.route.address_years)).replace(
        "{travel_years}", str(form.route.travel_years))


def open_flags(form):
    return {f.key: f for f in form.flags.filter(sent_at__isnull=False, answered_at=None)}


def editable_keys(form):
    """Everything while the form is open. After questions come back, only the
    flagged ones and any follow-ups that depend on them."""
    if form.status == Status.OPEN:
        return {q.key for _, _, q in schema.questions_for(form.route.key, form.sections)}
    if form.status != Status.QUERIED:
        return set()
    keys = set(open_flags(form))
    grew = True
    while grew:
        extra = {k for k, q in schema.QUESTIONS.items() if q.show_if and q.show_if[0] in keys} - keys
        keys |= extra
        grew = bool(extra)
    return keys


def question_error(form, question, value):
    error = values.error_for(question, value)
    if not error and question.key == "addresses":
        gaps = address_gaps(form, value)
        if gaps:
            return f"There {'is a gap' if len(gaps) == 1 else f'are {len(gaps)} gaps'} in your address history."
    return error


def address_gaps(form, rows, today=None):
    today = today or timezone.localdate()
    return residence.find_gaps(rows, residence.years_before(today, form.route.address_years), today)


def absences(form, answers, today=None):
    route = form.route
    if "travel" not in form.sections or not route.has_limits:
        return None
    if answers.get("travelled") == "no":
        trips = []
    elif answers.get("trips"):
        trips = answers["trips"]
    else:
        return None
    return residence.absence_report(
        trips, today or timezone.localdate(), years=route.travel_years, rolling_limit=route.rolling_limit,
        total_limit=route.total_limit, final_year_limit=route.final_year_limit, count_travel_days=route.count_travel_days,
    )


def progress(form, answers):
    """Counts required questions that are visible now. Also returns what is missing."""
    sections, problems = {}, []
    for section, _, question in schema.questions_for(form.route.key, form.sections):
        if not schema.is_shown(question, answers):
            continue
        tally = sections.setdefault(section.key, {"done": 0, "total": 0})
        error = question_error(form, question, answers.get(question.key))
        if error:
            problems.append({"section": section, "question": question, "label": label(form, question.label), "error": error})
        if question.required:
            tally["total"] += 1
            tally["done"] += 0 if error else 1
    done = sum(s["done"] for s in sections.values())
    total = sum(s["total"] for s in sections.values())
    percent = 100 if not total else done * 100 // total
    if problems and percent == 100:
        percent = 99
    return {"percent": percent, "sections": sections, "problems": problems}


@transaction.atomic
def save_answers(form, incoming):
    """Auto-save. Stores drafts as typed and reports what still needs fixing."""
    form = Questionnaire.objects.select_for_update().select_related("route").get(pk=form.pk)
    allowed = editable_keys(form)
    refused = set(incoming) - allowed
    if refused or not form.waiting_on_client:
        raise NotEditable("This answer can no longer be changed here.")
    now = timezone.now()
    for key, raw in incoming.items():
        Answer.objects.update_or_create(
            questionnaire=form, key=key, defaults={"value": values.tidy(schema.QUESTIONS[key], raw)}
        )
    answers = answers_for(form)
    state = progress(form, answers)
    form.started_at = form.started_at or now
    form.saved_at = now
    form.progress = state["percent"]
    form.save(update_fields=["started_at", "saved_at", "progress"])
    return form, answers, state


def visible_snapshot(form, answers):
    """Only what the client could see: hidden answers were never declared."""
    return {
        q.key: answers.get(q.key)
        for _, _, q in schema.questions_for(form.route.key, form.sections) if schema.is_shown(q, answers)
    }


@transaction.atomic
def submit(form, declared_name, email, request=None):
    from .tasks import build_docket

    form = Questionnaire.objects.select_for_update().select_related("route", "matter__client", "matter__responsible").get(pk=form.pk)
    if not form.waiting_on_client:
        raise NotEditable("This form has already been submitted.")
    answers = answers_for(form)
    state = progress(form, answers)
    if state["problems"]:
        raise Incomplete(state["problems"])
    now = timezone.now()
    last = form.dockets.first()
    docket = Docket.objects.create(
        questionnaire=form, version=(last.version if last else 0) + 1, declared_name=declared_name[:200],
        declared_ip=getattr(request, "client_ip", None),
        snapshot={
            "route": form.route.name, "route_key": form.route.key, "sections": form.sections,
            "schema_version": form.schema_version, "answers": visible_snapshot(form, answers),
        },
    )
    form.flags.filter(sent_at__isnull=False, answered_at=None).update(answered_at=now)
    form.status, form.submitted_at, form.progress = Status.SUBMITTED, now, 100
    form.save()
    matter = form.matter
    context = {**notices.client_context(matter), "version": docket.version,
               "review_path": f"/staff/matters/{matter.pk}/form/"}
    for address in notices.staff_recipients(matter):
        queue_email("form_submitted", address, context, matter=matter)
    audit.record("form.submitted", f"Information form v{docket.version} submitted", request=request, matter=matter, client=email)
    transaction.on_commit(lambda: build_docket.delay(str(docket.pk)), robust=True)
    return docket


@transaction.atomic
def flag(form, key, message, user, request=None):
    if form.status not in (Status.SUBMITTED, Status.QUERIED, Status.ACCEPTED):
        raise NotEditable("The client has not submitted this form yet.")
    if not message.strip():
        raise NotEditable("Write the question you want the client to answer.")
    answers = answers_for(form)
    row, _ = AnswerFlag.objects.update_or_create(
        questionnaire=form, key=key, answered_at=None,
        defaults={"message": message.strip(), "raised_by": user, "answer_before": answers.get(key), "sent_at": None},
    )
    return row


@transaction.atomic
def send_flags(form, user, request=None):
    """Sends every drafted question in one email and reopens just those answers."""
    form = Questionnaire.objects.select_for_update().select_related("matter__client", "matter__responsible").get(pk=form.pk)
    drafts = list(form.flags.filter(sent_at=None))
    if not drafts:
        raise NotEditable("Flag at least one question first.")
    form.flags.filter(sent_at=None).update(sent_at=timezone.now())
    form.status = Status.QUERIED
    form.accepted_at = form.accepted_by = None
    form.save()
    matter = form.matter
    if matter.next_reminder_at is None and matter.auto_reminders:
        matter.plan_next_reminder()
        matter.save(update_fields=["next_reminder_at"])
    context = {
        **notices.client_context(matter), "link_target": "form",
        "items": [{"question": label(form, f.question.label), "message": f.message} for f in drafts],
    }
    queue_email("form_flagged", matter.client.email, context, matter=matter, created_by=user)
    audit.record("form.queried", f"{len(drafts)} question{'s' if len(drafts) != 1 else ''} sent back to the client",
                 request=request, user=user, matter=matter, keys=[f.key for f in drafts])


@transaction.atomic
def accept(form, user, request=None):
    form = Questionnaire.objects.select_for_update().get(pk=form.pk)
    if form.status != Status.SUBMITTED:
        raise NotEditable("Only a submitted form can be accepted.")
    form.flags.filter(sent_at=None).delete()
    form.status, form.accepted_at, form.accepted_by = Status.ACCEPTED, timezone.now(), user
    form.save()
    audit.record("form.accepted", "Information form accepted", request=request, user=user, matter=form.matter)


def display_value(question, value):
    """Plain text for screens and the PDF."""
    from datetime import date
    from decimal import Decimal, InvalidOperation

    if values.is_blank(value):
        return ""
    if question.type == "date":
        parsed = values.parse_date(value)
        return f"{parsed.day} {parsed:%B %Y}" if isinstance(parsed, date) else str(value)
    if question.type == "yesno":
        return value.capitalize()
    if question.type == "multi":
        return ", ".join(value)
    if question.type == "money":
        try:
            amount = Decimal(value)
            return f"£{amount:,.2f}" if amount % 1 else f"£{amount:,.0f}"
        except InvalidOperation:
            return str(value)
    return str(value)


def present(form, answers, flags=None):
    """Sections, groups and answers, ready for the review screen and the PDF."""
    flags = flags or {}
    result, current = [], None
    for section, group, question in schema.questions_for(form.route.key, form.sections):
        if not schema.is_shown(question, answers):
            continue
        if current is None or current["section"] is not section:
            current = {"section": section, "groups": []}
            result.append(current)
        if not current["groups"] or current["groups"][-1]["title"] != group.title:
            current["groups"].append({"title": group.title, "items": []})
        value = answers.get(question.key)
        item = {
            "key": question.key, "label": label(form, question.label), "type": question.type,
            "text": "" if question.type == "rows" else display_value(question, value), "flag": flags.get(question.key),
        }
        if question.type == "rows":
            item["columns"] = question.columns
            item["row_name"] = question.row_name
            item["rows"] = [[(c.label, display_value(c, row.get(c.key))) for c in question.columns] for row in value or []]
        current["groups"][-1]["items"].append(item)
    return result
