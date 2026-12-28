import json
import re

from django.conf import settings
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts import services as access
from core import ratelimit
from documents import services as documents
from documents.inspection import UploadRejected
from documents.models import MatterDocument, StoredFile
from intake import schema
from intake import services as intake
from intake.countries import COUNTRIES
from practice.services import accept_letter, body_to_html, enabled
from staff.forms import CodeForm
from staff.views import file_response

from .access import client_required, own_matter, own_matters

Doc = MatterDocument.Status


def mask(email):
    name, _, domain = email.partition("@")
    return f"{name[:1]}{'•' * max(3, len(name) - 1)}@{domain}"


# --- Getting in -------------------------------------------------------------------------

def login(request):
    """For clients who have lost their link."""
    if request.session.get("portal_email"):
        return redirect("portal:home")
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()[:254]
        if "@" not in email:
            messages.error(request, "Enter your full email address.")
        elif not ratelimit.hit(f"portal-ip:{request.client_ip}", 30, 3600):
            messages.error(request, "Too many attempts. Please try again in an hour.")
        else:
            return _send_code(request, email, "")
    return render(request, "portal/login.html")


def open_link(request, token):
    """The one-click link. Opening it changes nothing, because mail scanners open
    links too. Pressing the button sends the code."""
    matter, target = access.read_portal_link(token)
    if matter is None:
        return render(request, "portal/link_expired.html", status=410)
    if (request.session.get("portal_email") or "").lower() == matter.client.email:
        return redirect(resolve(matter, target))
    if request.method == "POST":
        return _send_code(request, matter.client.email, resolve(matter, target))
    return render(request, "portal/open.html", {"matter": matter, "masked": mask(matter.client.email)})


def _send_code(request, email, target):
    request.session["portal_pending"] = {**(request.session.get("portal_pending") or {}), "target": target}
    try:
        access.start_client_challenge(request, email)
    except access.TooManyCodes as exc:
        messages.error(request, str(exc))
        if not (request.session.get("portal_pending") or {}).get("code"):
            return redirect(request.path)
    return redirect("portal:code")


def resolve(matter, target):
    base = f"/portal/matters/{matter.pk}/"
    if match := re.fullmatch(r"doc:([0-9a-f-]{36})", target):
        return f"{base}documents/{match.group(1)}/"
    return base + {"docs": "documents/", "form": "form/", "letters": "letters/"}.get(target, "")


def code(request):
    pending = request.session.get("portal_pending")
    if not pending or "email" not in pending:
        return redirect("portal:login")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        target = access.finish_client_challenge(request, form.cleaned_data["code"])
        if target is not None:
            return redirect(target or "portal:home")
        form.add_error("code", "That code is wrong or has expired. Check it, or send a new one.")
    return render(request, "portal/code.html", {"form": form, "masked": mask(pending["email"]), "minutes": settings.OTP_LIFETIME_MINUTES})


@require_POST
def resend(request):
    pending = request.session.get("portal_pending")
    if not pending or "email" not in pending:
        return redirect("portal:login")
    try:
        access.start_client_challenge(request, pending["email"])
        messages.success(request, "A new code is on its way. The old one no longer works.")
    except access.TooManyCodes as exc:
        messages.error(request, str(exc))
    return redirect("portal:code")


@require_POST
def logout(request):
    request.session.flush()
    messages.success(request, "You are signed out.")
    return redirect("portal:login")


# --- Overview ----------------------------------------------------------------------------------

@client_required
def home(request):
    matters = list(own_matters(request))
    if len(matters) == 1:
        return redirect("portal:matter", matters[0].pk)
    return render(request, "portal/home.html", {"matters": matters})


def context_for(request, matter, tab):
    docs = list(matter.documents.active().select_related("category"))
    form = getattr(matter, "questionnaire", None)
    letters = list(matter.letters.exclude(status="draft")) if enabled(3) else []
    return {
        "matter": matter, "tab": tab, "form": form, "docs": docs, "letters": letters,
        "docs_done": sum(d.status in (Doc.UNDER_REVIEW, Doc.APPROVED) for d in docs if d.is_mandatory),
        "docs_total": sum(d.is_mandatory for d in docs),
        "docs_action": sum(d.status == Doc.REJECTED for d in docs),
        "docs_saved": len(documents.saved_documents(matter)),
        "letters_waiting": sum(x.status == "sent" and x.needs_acceptance for x in letters),
        "several": own_matters(request).count() > 1,
    }


@client_required
def matter_home(request, pk):
    """Goes to whichever tab still needs the client."""
    matter = own_matter(request, pk)
    form = getattr(matter, "questionnaire", None)
    if form and form.waiting_on_client:
        return redirect("portal:form", matter.pk)
    return redirect("portal:documents", matter.pk)


# --- Documents -------------------------------------------------------------------------------------

@client_required
def document_list(request, pk):
    request.passive = request.headers.get("X-Live") == "1"
    matter = own_matter(request, pk)
    context = context_for(request, matter, "documents")
    grouped, uploaded = {}, []
    for document in context["docs"]:
        document.last = document.latest
        document.saved = list(document.files.filter(sync=StoredFile.Sync.STAGED)) if document.can_upload else []
        grouped.setdefault(document.category, []).append(document)
        if document.saved:
            uploaded.append(document)
    still_needed = sum(d.is_mandatory and d.status in (Doc.PENDING, Doc.REJECTED) and not d.saved for d in context["docs"])
    return render(request, "portal/documents.html", {**context, "grouped": grouped, "uploaded": uploaded, "still_needed": still_needed})


def _own_document(request, pk, doc):
    matter = own_matter(request, pk)
    return matter, get_object_or_404(matter.documents.active().select_related("category"), pk=doc)


@client_required
def document(request, pk, doc):
    matter, row = _own_document(request, pk, doc)
    return render(request, "portal/document.html", {
        **context_for(request, matter, "documents"), "document": row,
        "tray": row.files.filter(sync=StoredFile.Sync.STAGED), "last": row.latest,
        "max_files": settings.MAX_FILES_PER_SUBMISSION,
    })


def tray_item(matter, document, stored):
    return {
        "id": str(stored.pk), "name": stored.original_name, "size": stored.size, "type": stored.content_type, "pages": stored.pages,
        "url": f"/portal/files/{stored.pk}/", "remove": f"/portal/matters/{matter.pk}/documents/{document.pk}/files/{stored.pk}/remove/",
    }


@client_required
@require_POST
def upload(request, pk, doc):
    matter, row = _own_document(request, pk, doc)
    if not ratelimit.hit(f"upload:{request.portal_email}", 400, 3600):
        return JsonResponse({"error": "That is a lot of files in one hour. Please carry on later."}, status=429)
    incoming = request.FILES.get("file")
    if getattr(request, "upload_too_large", False):
        return JsonResponse({"error": "That file is over 5 MB. Please send a smaller copy or split it into parts."}, status=413)
    if incoming is None:
        return JsonResponse({"error": "The file did not arrive. Please try again."}, status=400)
    try:
        stored = documents.stage_file(row, incoming.read(), incoming.name or "file", request)
    except (UploadRejected, documents.WorkflowError) as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    return JsonResponse({"file": tray_item(matter, row, stored)}, status=201)


@client_required
@require_POST
def remove_file(request, pk, doc, file):
    _, row = _own_document(request, pk, doc)
    stored = get_object_or_404(row.files, pk=file)
    try:
        documents.unstage_file(stored)
    except documents.WorkflowError as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse({"ok": True})


@client_required
@require_POST
def save_document(request, pk, doc):
    """The Save button. Files are already stored as they are added, so this keeps the note and goes back to the list."""
    matter, row = _own_document(request, pk, doc)
    if row.can_upload:
        documents.save_note(row, request.POST.get("note", ""))
    count = row.files.filter(sync=StoredFile.Sync.STAGED).count()
    if count:
        messages.success(request, f"{row.name} saved. Nothing has been sent to us yet. Add more now or come back later, then press Submit once.")
    return redirect("portal:documents", matter.pk)


@client_required
@require_POST
def submit(request, pk):
    """One Submit for everything the client has saved on this case."""
    matter = own_matter(request, pk)
    try:
        sent = documents.submit_all(matter, request.portal_email, request)
    except documents.WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{len(sent)} document{'s' if len(sent) != 1 else ''} submitted. We will check everything and send you one email with the results.")
    return redirect("portal:documents", matter.pk)


@client_required
def file(request, pk):
    stored = get_object_or_404(StoredFile, pk=pk, matter__in=own_matters(request))
    # Clients can open files they have saved but not submitted, their own form, and letters addressed to
    # them. Once a document is submitted only the firm can open it. Internal papers are never shown.
    letter = getattr(stored, "letter", None)
    allowed = stored.sync == StoredFile.Sync.STAGED or hasattr(stored, "docket") or (letter and letter.status != "draft" and enabled(3))
    if not allowed:
        raise Http404
    return file_response(stored, request.GET.get("download") == "1")


# --- Information form --------------------------------------------------------------------------------

def _own_form(request, pk):
    matter = own_matter(request, pk)
    form = getattr(matter, "questionnaire", None)
    if form is None:
        raise Http404
    return matter, form


def section_list(form, state):
    result = []
    for section in schema.SECTIONS:
        tally = state["sections"].get(section.key)
        if tally is None and not any(True for _ in schema.questions_for(form.route.key, form.sections, section.key)):
            continue
        tally = tally or {"done": 0, "total": 0}
        problems = [p for p in state["problems"] if p["section"].key == section.key]
        result.append({"section": section, "done": tally["done"], "total": tally["total"], "complete": not problems,
                       "started": tally["done"] > 0})
    for number, row in enumerate(result, 1):
        row["number"] = number
    return result


@client_required
def form_home(request, pk):
    matter, form = _own_form(request, pk)
    answers = intake.answers_for(form)
    state = intake.progress(form, answers)
    flags = intake.open_flags(form)
    return render(request, "portal/form_home.html", {
        **context_for(request, matter, "form"), "sections": section_list(form, state), "state": state,
        "flags": [{"flag": f, "label": intake.label(form, f.question.label), "section": schema.SECTION_OF[f.key]} for f in flags.values()],
        "docket": form.dockets.select_related("file").first(),
    })


def question_payload(form, question, answers, editable, flags):
    from intake.values import row_errors

    flag = flags.get(question.key)
    value = answers.get(question.key)
    data = {
        "key": question.key, "label": intake.label(form, question.label), "type": question.type, "help": question.help,
        "required": question.required, "options": list(question.options), "showIf": list(question.show_if), "when": question.when,
        "value": value, "editable": question.key in editable, "flag": flag.message if flag else "",
        "error": intake.question_error(form, question, value) if value not in (None, "", []) else "",
    }
    if question.type == "rows":
        data["rowName"] = question.row_name
        data["rowErrors"] = row_errors(question, value or [])
        data["columns"] = [
            {"key": c.key, "label": c.label, "type": c.type, "help": c.help, "required": c.required, "options": list(c.options),
             "wide": c.wide, "when": c.when} for c in question.columns
        ]
    return data


def insights(form, answers, section_key):
    """The running totals shown beside the address and travel tables."""
    result = {}
    if section_key == "addresses" and answers.get("addresses"):
        gaps = intake.address_gaps(form, answers["addresses"])
        result["gaps"] = [{"from": f"{g.start:%-d %b %Y}", "to": f"{g.end:%-d %b %Y}", "days": g.days} for g in gaps]
    if section_key == "travel" and answers.get("trips"):
        from intake.residence import absent_days

        today = timezone.localdate()
        result["tripDays"] = [len(absent_days(t, today, form.route.count_travel_days)) if t.get("from") else None for t in answers["trips"]]
    return result


@client_required
def form_section(request, pk, key):
    matter, form = _own_form(request, pk)
    answers = intake.answers_for(form)
    state = intake.progress(form, answers)
    sections = section_list(form, state)
    index = next((i for i, s in enumerate(sections) if s["section"].key == key), None)
    if index is None:
        raise Http404
    section, flags, editable = sections[index]["section"], intake.open_flags(form), intake.editable_keys(form)
    groups = []
    for _, group, question in schema.questions_for(form.route.key, form.sections, key):
        if not groups or groups[-1]["title"] != group.title:
            groups.append({"title": group.title, "questions": []})
        groups[-1]["questions"].append(question_payload(form, question, answers, editable, flags))
    asked = {q["key"] for g in groups for q in g["questions"]}
    parents = {q.show_if[0] for q in schema.QUESTIONS.values() if q.key in asked and q.show_if} - asked
    return render(request, "portal/form_section.html", {
        **context_for(request, matter, "form"), "section": section, "intro": intake.label(form, section.intro),
        "sections": sections, "number": index + 1, "count": len(sections), "state": state,
        "previous": sections[index - 1]["section"] if index else None,
        "next": sections[index + 1]["section"] if index + 1 < len(sections) else None,
        "payload": {
            "groups": groups, "countries": COUNTRIES, "saveUrl": f"/portal/matters/{matter.pk}/form/save/", "section": key,
            "others": {k: answers.get(k) for k in parents}, "readOnly": not form.waiting_on_client,
            "insights": insights(form, answers, key),
        },
    })


@client_required
@require_POST
def form_save(request, pk):
    _, form = _own_form(request, pk)
    try:
        body = json.loads(request.body)
        incoming, section_key = dict(body["answers"]), str(body.get("section", ""))
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return JsonResponse({"error": "That could not be read."}, status=400)
    known = {k: v for k, v in incoming.items() if k in schema.QUESTIONS}
    try:
        form, answers, state = intake.save_answers(form, known)
    except intake.NotEditable as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    from intake.values import row_errors

    errors, rows = {}, {}
    for key in known:
        question = schema.QUESTIONS[key]
        value = answers.get(key)
        errors[key] = intake.question_error(form, question, value) if value not in (None, "", []) else ""
        if question.type == "rows":
            rows[key] = row_errors(question, value or [])
    tally = state["sections"].get(section_key, {"done": 0, "total": 0})
    return JsonResponse({
        "savedAt": f"{timezone.localtime(form.saved_at):%H:%M}", "progress": state["percent"], "errors": errors, "rowErrors": rows,
        "section": tally, "insights": insights(form, answers, section_key),
    })


@client_required
def form_check(request, pk):
    """Check answers, sign the declaration, submit."""
    matter, form = _own_form(request, pk)
    if not form.waiting_on_client:
        return redirect("portal:form", matter.pk)
    answers = intake.answers_for(form)
    state = intake.progress(form, answers)
    name = ""
    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        if state["problems"]:
            messages.error(request, "Some questions still need an answer.")
        elif len(name) < 3 or request.POST.get("agree") != "1":
            messages.error(request, "Tick the declaration and type your full name.")
        else:
            try:
                intake.submit(form, name, request.portal_email, request)
            except (intake.NotEditable, intake.Incomplete) as exc:
                messages.error(request, str(exc))
                return redirect("portal:form_check", matter.pk)
            messages.success(request, "Your information form has been sent. We will email you if we have any questions.")
            return redirect("portal:documents" if context_for(request, matter, "")["docs"] else "portal:form", matter.pk)
    return render(request, "portal/form_check.html", {
        **context_for(request, matter, "form"), "state": state, "name": name, "content": intake.present(form, answers, intake.open_flags(form)),
        "editable": intake.editable_keys(form)})


# --- Letters (module 3) ---------------------------------------------------------------------------------

@client_required
def letters(request, pk):
    matter = own_matter(request, pk)
    if not enabled(3):
        raise Http404
    context = context_for(request, matter, "letters")
    if request.method == "POST":
        letter = get_object_or_404(matter.letters.exclude(status="draft"), pk=request.POST.get("letter"))
        name = request.POST.get("name", "").strip()
        if len(name) < 3 or request.POST.get("agree") != "1":
            messages.error(request, "Tick the box and type your full name to accept.")
        elif accept_letter(letter, name, request):
            messages.success(request, f"{letter.title} accepted. Thank you.")
        return redirect("portal:letters", matter.pk)
    for letter in context["letters"]:
        letter.html = body_to_html(letter.body)
    return render(request, "portal/letters.html", context)


