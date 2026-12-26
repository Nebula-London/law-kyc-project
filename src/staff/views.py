import re
from collections import OrderedDict
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.services import make_portal_link
from clients import services as matters
from clients.models import Client, Matter
from cloud.backends import CloudError, get_backend, is_ready
from core import audit
from core.models import FirmSettings
from documents import services as documents
from documents.models import DocumentCategory, DocumentType, MatterDocument, StoredFile, Submission
from intake import schema
from intake import services as intake
from intake.models import RouteTemplate
from notifications import notices
from notifications.services import render as render_email

from .access import staff_required
from .forms import ClientForm, MatterForm, MatterSettingsForm

Doc = MatterDocument.Status


def matter_state(matter, docs):
    """One status per matter: the next thing that has to happen, and who does it."""
    required = [d for d in docs if d.is_mandatory]
    review = sum(d.status == Doc.UNDER_REVIEW for d in docs)
    form = getattr(matter, "questionnaire", None)
    form_review = form is not None and form.status == "submitted"
    client_todo = any(d.status in (Doc.PENDING, Doc.REJECTED) for d in required) or any(
        d.status == Doc.REJECTED for d in docs) or (form is not None and form.waiting_on_client)
    if matter.status == Matter.Status.CLOSED:
        key = "closed"
    elif matter.status == Matter.Status.DRAFT:
        key = "draft"
    elif review or form_review:
        key = "review"
    elif client_todo:
        key = "overdue" if matter.is_overdue else "client"
    else:
        key = "complete"
    # A matter can be late and also have something to review, so it counts under both.
    flags = {key}
    if matter.status == Matter.Status.OPEN and client_todo:
        flags.add("overdue" if matter.is_overdue else "client")
    return {
        "key": key, "label": STATE_LABELS[key], "flags": flags, "review": review, "form_review": form_review,
        "total": len(docs), "uploaded": sum(d.status in (Doc.UNDER_REVIEW, Doc.APPROVED) for d in docs),
        "approved": sum(d.status == Doc.APPROVED for d in docs), "rejected": sum(d.status == Doc.REJECTED for d in docs),
        "client_todo": client_todo,
    }


STATE_LABELS = OrderedDict([
    ("review", "Review required"), ("overdue", "Client overdue"), ("client", "Pending client action"),
    ("complete", "Complete"), ("draft", "Not sent yet"), ("closed", "Closed"),
])


def _rows(queryset):
    queryset = queryset.select_related("client", "responsible", "questionnaire__route").prefetch_related(
        Prefetch("documents", MatterDocument.objects.active().select_related("category"), to_attr="active_documents")
    )
    return [{"matter": m, "docs": m.active_documents, "state": matter_state(m, m.active_documents)} for m in queryset]


@staff_required
def dashboard(request):
    request.passive = request.headers.get("X-Live") == "1"
    query, wanted, mine = request.GET.get("q", "").strip(), request.GET.get("state", ""), request.GET.get("mine") == "1"
    queryset = Matter.objects.all() if wanted == "closed" else Matter.objects.open()
    if wanted == "closed":
        queryset = queryset.filter(status=Matter.Status.CLOSED)
    if mine:
        queryset = queryset.filter(responsible=request.user)
    for word in query.split():
        queryset = queryset.filter(
            Q(client__first_name__icontains=word) | Q(client__last_name__icontains=word) | Q(case_reference__icontains=word)
            | Q(client__email__icontains=word) | Q(title__icontains=word)
        )
    rows = _rows(queryset)
    counts = {key: sum(key in r["state"]["flags"] for r in rows) for key in STATE_LABELS}
    tiles = [{"key": k, "label": STATE_LABELS[k], "count": counts[k]} for k in ("review", "overdue", "client", "complete", "draft")]
    if wanted in STATE_LABELS:
        rows = [r for r in rows if wanted in r["state"]["flags"]]
    order = list(STATE_LABELS)
    rows.sort(key=lambda r: (order.index(r["state"]["key"]), r["matter"].due_on or timezone.localdate().max, r["matter"].created_at))
    page = Paginator(rows, 40).get_page(request.GET.get("page"))
    return render(request, "staff/dashboard.html", {
        "page": page, "tiles": tiles, "q": query, "wanted": wanted, "mine": mine,
        "cloud_ready": is_ready(), "unsynced": StoredFile.objects.filter(sync__in=["pending", "failed"]).count(),
        "sync_failed": StoredFile.objects.filter(sync="failed").count(),
    })


@staff_required
def review_queue(request):
    rows = Submission.objects.filter(
        decision=Submission.Decision.WAITING, document__is_withdrawn=False, document__matter__status=Matter.Status.OPEN,
    ).select_related("document__matter__client", "document__category").prefetch_related("files").order_by("submitted_at")
    from intake.models import Questionnaire

    forms = Questionnaire.objects.filter(status="submitted").exclude(matter__status=Matter.Status.CLOSED).select_related(
        "matter__client", "route").order_by("submitted_at")
    return render(request, "staff/review_queue.html", {"rows": rows, "forms": forms})


# --- Clients ------------------------------------------------------------------------

@staff_required
def client_list(request):
    query = request.GET.get("q", "").strip()
    rows = Client.objects.prefetch_related("matters")
    for word in query.split():
        condition = Q(first_name__icontains=word) | Q(last_name__icontains=word) | Q(email__icontains=word) | Q(phone__icontains=word)
        digits = word.upper().removeprefix("CL-").lstrip("0")
        if digits.isdigit() and len(digits) < 9:
            condition |= Q(number=int(digits))
        rows = rows.filter(condition)
    return render(request, "staff/client_list.html", {"page": Paginator(rows, 50).get_page(request.GET.get("page")), "q": query})


@staff_required
def client_new(request):
    """Client set-up. Saving creates the client, the matter and the Dropbox folder."""
    client_form = ClientForm(request.POST or None, prefix="c")
    matter_form = MatterForm(request.POST or None, prefix="m", initial={"responsible": request.user.pk})
    same_email = []
    if request.method == "POST" and client_form.is_valid() & matter_form.is_valid():
        same_email = list(Client.objects.filter(email__iexact=client_form.cleaned_data["email"]))
        if not same_email or request.POST.get("separate") == "1":
            with transaction.atomic():
                client = matters.register_client(user=request.user, **client_form.cleaned_data)
                matter = _open(request, client, matter_form)
            return redirect("staff:requirements", matter.pk)
    return render(request, "staff/client_new.html", {"client_form": client_form, "matter_form": matter_form, "same_email": same_email})


def _open(request, client, form):
    group = form.cleaned_data["group"]
    matter = matters.open_matter(
        client=client, case_reference=form.cleaned_data["case_reference"], title=group.name,
        responsible=form.cleaned_data["responsible"], user=request.user, request=request,
    )
    documents.set_requirements(matter, {
        item.document_type: {"mandatory": item.is_mandatory, "guidance": item.document_type.guidance}
        for item in group.items.select_related("document_type__category")
        if not item.document_type.is_archived and not item.document_type.category.is_archived
    }, request=request)
    if group.route and not group.route.is_archived:
        intake.configure(matter, group.route, group.route.sections, request)
    return matter


@staff_required
def client_detail(request, pk):
    client = get_object_or_404(Client, pk=pk)
    edit = ClientForm(request.POST if request.POST.get("form") == "details" else None, instance=client)
    fresh = MatterForm(request.POST if request.POST.get("form") == "matter" else None, prefix="m", initial={"responsible": request.user.pk})
    if request.method == "POST":
        if request.POST.get("form") == "matter" and fresh.is_valid():
            return redirect("staff:requirements", _open(request, client, fresh).pk)
        if request.POST.get("form") == "details" and edit.is_valid():
            changed = edit.changed_data
            row = edit.save(commit=False)
            if "email" in changed:
                row.link_version += 1  # links sent to the old address stop working
            row.save()
            if changed:
                audit.record("client.updated", f"{client.code} details changed: {', '.join(changed)}", request=request,
                             matter=client.matters.first())
            messages.success(request, "Client details saved." + (" Links sent to the old email address no longer work." if "email" in changed else ""))
            return redirect("staff:client", client.pk)
    return render(request, "staff/client_detail.html", {
        "client": client, "form": edit, "matter_form": fresh, "rows": _rows(client.matters.all()),
    })


# --- Matters ---------------------------------------------------------------------------

def get_matter(pk):
    return get_object_or_404(Matter.objects.select_related("client", "responsible", "questionnaire__route"), pk=pk)


def matter_context(matter, tab):
    docs = list(matter.documents.active().select_related("category"))
    return {"matter": matter, "client": matter.client, "tab": tab, "docs": docs, "state": matter_state(matter, docs),
            "form": getattr(matter, "questionnaire", None), "todo": notices.outstanding(matter)}


@staff_required
def matter_detail(request, pk):
    request.passive = request.headers.get("X-Live") == "1"
    matter = get_matter(pk)
    context = matter_context(matter, "documents")
    grouped = OrderedDict()
    queryset = matter.documents.active().select_related("category").prefetch_related(
        Prefetch("submissions", Submission.objects.prefetch_related("files").select_related("reviewed_by")))
    for document in queryset:
        document.versions = list(document.submissions.all())
        grouped.setdefault(document.category, []).append(document)
    try:
        link = get_backend().web_link(matter.folder) if matter.folder_ready_at else ""
    except CloudError:
        link = ""
    return render(request, "staff/matter.html", {
        **context, "grouped": grouped, "folder_link": link,
        "withdrawn": matter.documents.filter(is_withdrawn=True),
        "settings_form": MatterSettingsForm(instance=matter),
    })


@staff_required
def requirements(request, pk):
    """Tick, untick and tailor what this client is asked for."""
    matter = get_matter(pk)
    form = getattr(matter, "questionnaire", None)
    chosen = {d.document_type_id: d for d in matter.documents.active() if d.document_type_id}
    if request.method == "POST":
        ids = set(request.POST.getlist("doc"))
        types = DocumentType.objects.select_related("category").filter(pk__in=[i for i in ids if i.isdigit()])
        choices = {
            t: {"mandatory": request.POST.get(f"mandatory-{t.pk}") == "1",
                "guidance": request.POST.get(f"guidance-{t.pk}", t.guidance).strip()[:2000]} for t in types
        }
        extras = []
        for name, category, guidance, mandatory in zip(
            request.POST.getlist("extra-name"), request.POST.getlist("extra-category"),
            request.POST.getlist("extra-guidance"), request.POST.getlist("extra-mandatory"), strict=False,
        ):
            if name.strip():
                extras.append({"name": name.strip()[:120], "guidance": guidance.strip()[:2000], "mandatory": mandatory == "1",
                               "category": get_object_or_404(DocumentCategory, pk=category)})
        route = RouteTemplate.objects.filter(pk=request.POST.get("route") or None).first()
        try:
            with transaction.atomic():
                added, _ = documents.set_requirements(matter, choices, extras, request)
                for document in matter.documents.active().filter(document_type=None):
                    if request.POST.get(f"keep-{document.pk}") != "1" and not any(e["name"] == document.name for e in extras):
                        documents.withdraw(document, request)
                intake.configure(matter, route, request.POST.getlist("section"), request)
        except intake.NotEditable as exc:
            messages.error(request, str(exc))
            return redirect("staff:requirements", matter.pk)
        matter = get_matter(pk)
        if matter.status == Matter.Status.DRAFT:
            return redirect("staff:invite", matter.pk)
        if added and matter.next_reminder_at is None and matter.auto_reminders:
            matter.plan_next_reminder()
            matter.save(update_fields=["next_reminder_at"])
        if added and request.POST.get("notify") == "1":
            matters.send_invitation(matter, request.user, request)
            messages.success(request, "List updated and emailed to the client.")
        else:
            messages.success(request, "List updated.")
        return redirect("staff:matter", matter.pk)
    categories = []
    for category in DocumentCategory.objects.prefetch_related("types"):
        rows = []
        for doc_type in category.types.all():
            document = chosen.get(doc_type.pk)
            if document is None and (doc_type.is_archived or category.is_archived):
                continue
            rows.append({
                "type": doc_type, "document": document, "checked": document is not None,
                "mandatory": document.is_mandatory if document else doc_type.is_mandatory,
                "guidance": document.guidance if document else doc_type.guidance,
                "started": bool(document and document.status != Doc.PENDING),
            })
        extras = [d for d in matter.documents.active().filter(document_type=None, category=category)]
        if rows or extras:
            categories.append({"category": category, "rows": rows, "extras": extras})
    return render(request, "staff/requirements.html", {
        **matter_context(matter, "requirements"), "categories": categories,
        "all_categories": DocumentCategory.objects.filter(is_archived=False),
        "routes": [r for r in RouteTemplate.objects.all() if not r.is_archived or (form and form.route_id == r.pk)],
        "toggles": schema.TOGGLES, "enabled": form.sections if form else [],
        "form_locked": form is not None and form.status in ("submitted", "accepted"),
    })


@staff_required
def invite(request, pk):
    """Shows the exact email before it goes out."""
    matter = get_matter(pk)
    if request.method == "POST":
        try:
            matters.send_invitation(matter, request.user, request)
        except matters.NotReady as exc:
            messages.error(request, str(exc))
            return redirect("staff:requirements", matter.pk)
        messages.success(request, f"Invitation sent to {matter.client.email}.")
        return redirect("staff:matter", matter.pk)
    subject, _ = preview_invitation(matter, request.user)
    return render(request, "staff/invite.html", {**matter_context(matter, "documents"), "subject": subject})


def preview_invitation(matter, user):
    """Builds the real email inside a transaction that is always rolled back."""
    from notifications.models import OutboundEmail

    with transaction.atomic():
        if matter.due_on is None:
            matter.due_on = timezone.localdate() + timedelta(days=FirmSettings.load().sla_days)
        row = notices.send_invitation(matter, user)
        html, _ = render_email(OutboundEmail.objects.get(pk=row.pk))
        transaction.set_rollback(True)
    # The preview must not hand staff a working link by accident.
    return row.subject, re.sub(r'href="[^"]*/portal/open/[^"]*"', 'href="#"', html)


@staff_required
def invite_preview(request, pk):
    _, html = preview_invitation(get_matter(pk), request.user)
    response = HttpResponse(html)
    response["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"
    response["X-Frame-Options"] = "SAMEORIGIN"
    return response


@staff_required
@require_POST
def remind(request, pk):
    matter = get_matter(pk)
    recently = matter.last_reminder_at and timezone.now() - matter.last_reminder_at < timedelta(minutes=2)
    if matter.status != Matter.Status.OPEN:
        messages.error(request, "Send the invitation first.")
    elif recently:
        messages.info(request, "A reminder went out less than two minutes ago.")
    elif notices.send_reminder(matter, request.user, request):
        messages.success(request, f"Reminder sent to {matter.client.full_name}.")
    else:
        messages.info(request, "There is nothing to chase: the client has sent everything.")
    return redirect(request.POST.get("back") if request.POST.get("back") == "/staff/" else matter_url(matter))


def matter_url(matter):
    return f"/staff/matters/{matter.pk}/"


@staff_required
@require_POST
def matter_settings(request, pk):
    matter = get_matter(pk)
    form = MatterSettingsForm(request.POST, instance=matter)
    if form.is_valid():
        row = form.save(commit=False)
        if not row.auto_reminders:
            row.next_reminder_at = None
        elif row.status == Matter.Status.OPEN and {"auto_reminders", "reminder_interval_days"} & set(form.changed_data):
            row.plan_next_reminder()
        row.save()
        if form.changed_data:
            audit.record("matter.updated", f"Matter settings changed: {', '.join(form.changed_data)}", request=request, matter=matter)
        messages.success(request, "Matter settings saved.")
    else:
        messages.error(request, " ".join(e for errors in form.errors.values() for e in errors))
    return redirect("staff:matter", matter.pk)


@staff_required
@require_POST
def matter_action(request, pk, action):
    matter = get_matter(pk)
    if action == "close":
        matters.close_matter(matter, request.user, request)
        messages.success(request, "Matter closed. The client can no longer open it.")
    elif action == "reopen":
        matters.reopen_matter(matter, request.user, request)
        messages.success(request, "Matter reopened.")
    elif action == "cancel-links":
        client = matter.client
        client.link_version += 1
        client.save(update_fields=["link_version"])
        audit.record("client.links_cancelled", "All earlier portal links cancelled", request=request, matter=matter)
        messages.success(request, "Every link sent so far has stopped working. Send the invitation again to give the client a new one.")
    else:
        raise Http404
    return redirect("staff:matter", matter.pk)


@staff_required
def history(request, pk):
    matter = get_matter(pk)
    events = Paginator(matter.audit_events.all(), 100).get_page(request.GET.get("page"))
    return render(request, "staff/history.html", {**matter_context(matter, "history"), "events": events, "emails": matter.emails.all()[:100]})


# --- Review ----------------------------------------------------------------------------------

REASONS = ["Page is blurry", "Edges are cropped", "Document has expired", "Dated more than 3 months ago",
           "Wrong document", "Pages are missing", "Translation needed", "Name does not match"]


@staff_required
def submission(request, pk):
    row = get_object_or_404(
        Submission.objects.select_related("document__matter__client", "document__category", "reviewed_by"), pk=pk)
    matter = row.document.matter
    if request.method == "POST":
        try:
            documents.review(row, request.user, request.POST.get("decision") == "approve", request.POST.get("reason", ""), request)
        except (documents.WorkflowError, IntegrityError) as exc:
            messages.error(request, str(exc))
            return redirect("staff:submission", row.pk)
        approved = request.POST.get("decision") == "approve"
        matter.refresh_from_db()
        if approved:
            messages.success(request, f"{row.document.name} approved.")
        else:
            when = matter.rejection_notice_at
            wait = f" The client will be emailed at {timezone.localtime(when):%H:%M}." if when and when > timezone.now() else " The client is being emailed now."
            messages.success(request, f"{row.document.name} rejected.{wait}")
        following = Submission.objects.filter(
            document__matter=matter, document__is_withdrawn=False, decision=Submission.Decision.WAITING
        ).order_by("submitted_at").first()
        return redirect("staff:submission", following.pk) if following else redirect("staff:matter", matter.pk)
    latest = row.document.latest
    return render(request, "staff/submission.html", {
        "row": row, "document": row.document, "matter": matter, "files": row.files.all(), "is_latest": latest.pk == row.pk,
        "latest": latest, "versions": row.document.submissions.select_related("reviewed_by"), "reasons": REASONS,
        "queue": Submission.objects.filter(document__matter=matter, document__is_withdrawn=False,
                                           decision=Submission.Decision.WAITING).select_related("document").order_by("submitted_at"),
        "can_decide": latest.pk == row.pk and row.decision != Submission.Decision.REPLACED and matter.status != Matter.Status.CLOSED,
    })


def file_response(stored, download=False):
    try:
        data, unchanged = documents.read_file(stored)
    except (CloudError, OSError):
        return HttpResponse("This file cannot be reached right now.", status=503, content_type="text/plain")
    response = HttpResponse(data, content_type=stored.content_type)
    name = stored.file_name or f"file.{stored.extension}"
    from django.utils.http import content_disposition_header

    response["Content-Disposition"] = content_disposition_header(download, name)
    response["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    response["X-File-Unchanged"] = "1" if unchanged else "0"
    return response


@staff_required
def file(request, pk):
    stored = get_object_or_404(StoredFile.objects.exclude(sync=StoredFile.Sync.STAGED), pk=pk)
    download = request.GET.get("download") == "1"
    if download:
        audit.record("files.downloaded", f"{stored.file_name} downloaded", request=request, matter=stored.matter)
    return file_response(stored, download)


# --- Information form ------------------------------------------------------------------------------

@staff_required
def form_review(request, pk):
    matter = get_matter(pk)
    form = getattr(matter, "questionnaire", None)
    if form is None:
        raise Http404
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "flag":
                key = request.POST.get("key")
                if key not in schema.QUESTIONS:
                    raise Http404
                intake.flag(form, key, request.POST.get("message", ""), request.user, request)
                messages.success(request, "Question added. Send it when you have finished reading the form.")
                return redirect(f"/staff/matters/{matter.pk}/form/#q-{key}")
            if action == "unflag":
                form.flags.filter(pk=request.POST.get("flag"), sent_at=None).delete()
            elif action == "send":
                intake.send_flags(form, request.user, request)
                messages.success(request, "Questions sent. The client can change only the answers you flagged.")
            elif action == "accept":
                intake.accept(form, request.user, request)
                messages.success(request, "Information form accepted.")
        except intake.NotEditable as exc:
            messages.error(request, str(exc))
        return redirect("staff:form", matter.pk)
    answers = intake.answers_for(form)
    flags = {f.key: f for f in form.flags.filter(answered_at=None).select_related("raised_by")}
    resolved = [
        {"flag": f, "label": intake.label(form, f.question.label),
         "before": _short(f.question, f.answer_before), "after": _short(f.question, answers.get(f.key))}
        for f in form.flags.exclude(answered_at=None)
    ]
    return render(request, "staff/form_review.html", {
        **matter_context(matter, "form"), "content": intake.present(form, answers, flags),
        "drafts": [f for f in flags.values() if f.sent_at is None], "resolved": resolved,
        "absence": intake.absences(form, answers),
        "gaps": intake.address_gaps(form, answers["addresses"]) if answers.get("addresses") and "addresses" in form.sections else None,
        "dockets": form.dockets.select_related("file"), "progress": intake.progress(form, answers),
        "can_flag": form.status != "open",
    })


def _short(question, value):
    if question.type == "rows":
        return f"{len(value or [])} {question.row_name}{'' if len(value or []) == 1 else 's'}"
    return intake.display_value(question, value) or "No answer"


@staff_required
def portal_link(request, pk):
    """Lets staff read the client's link out or paste it into another message."""
    matter = get_matter(pk)
    if matter.status != Matter.Status.OPEN:
        raise Http404
    audit.record("client.link_copied", "Portal link shown to staff", request=request, matter=matter)
    return HttpResponse(make_portal_link(matter), content_type="text/plain")
