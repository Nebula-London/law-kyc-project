"""Screens for modules 3 to 5. Each view answers 404 when its module is off."""
import csv
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from clients.models import Matter
from core import audit
from intake.values import parse_date
from notifications.services import queue_email
from practice import services
from practice.models import Communication, Deadline, FileReview, Letter, LetterTemplate, PostItem, TimeEntry

from .access import module_required, own
from .forms import CommunicationForm, DeadlineForm, MessageForm, OpeningForm, TimeForm
from .views import get_matter, matter_context


def csv_response(name, header, rows):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        # A leading = + - @ would run as a formula in Excel.
        writer.writerow([f"'{c}" if isinstance(c, str) and c[:1] in "=+-@\t\r" else c for c in row])
    return response


# --- Module 3 -------------------------------------------------------------------------

@module_required(3)
def letters(request, pk):
    matter = get_matter(request, pk)
    if request.method == "POST":
        template = get_object_or_404(LetterTemplate, pk=request.POST.get("template") or 0, is_archived=False)
        return redirect("staff:letter", services.create_letter(matter, template, request.user).pk)
    return render(request, "staff/letters.html", {
        **matter_context(matter, "letters"), "letters": matter.letters.select_related("file"),
        "templates": LetterTemplate.objects.filter(is_archived=False), "opening": getattr(matter, "opening", None),
    })


@module_required(3)
def letter(request, pk):
    row = get_object_or_404(own(request, Letter.objects.all()).select_related("matter__client", "matter__responsible", "file"), pk=pk)
    if request.method == "POST" and row.status == Letter.Status.DRAFT:
        action = request.POST.get("action")
        if action == "delete":
            matter_pk = row.matter_id
            row.delete()
            messages.success(request, "Draft deleted.")
            return redirect("staff:letters", matter_pk)
        row.body = request.POST.get("body", row.body)[:50_000]
        row.save(update_fields=["body"])
        if action == "send":
            if row.matter.status != Matter.Status.OPEN:
                messages.error(request, "Send the invitation first, so the client can open the portal to read this.")
            elif "DRAFT WORDING" in row.body or "[" in row.body:
                messages.error(request, "This letter still has placeholder text. Replace the parts in square brackets and remove the draft note.")
            else:
                services.send_letter(row, request.user, request)
                messages.success(request, "Letter sent.")
                return redirect("staff:letters", row.matter_id)
        else:
            messages.success(request, "Draft saved.")
        return redirect("staff:letter", row.pk)
    return render(request, "staff/letter.html", {**matter_context(row.matter, "letters"), "letter": row, "body_html": services.body_to_html(row.body)})


@module_required(3)
def opening(request, pk):
    matter = get_matter(request, pk)
    row = getattr(matter, "opening", None)
    if row is None:
        raise Http404
    form = OpeningForm(request.POST or None, instance=row)
    if request.method == "POST" and form.is_valid():
        row = form.save(commit=False)
        if request.POST.get("action") == "complete":
            unchecked = [f for f in ("conflict_checked", "identity_verified", "funds_checked", "sanctions_checked") if not getattr(row, f)]
            if unchecked or not row.risk:
                row.save()
                messages.error(request, "Finish every check and choose a risk rating before completing this form.")
                return redirect("staff:opening", matter.pk)
            row.completed_at, row.completed_by = timezone.now(), request.user
            audit.record("matter.opening_completed", "Matter opening form completed", request=request, matter=matter)
        row.save()
        services.build_opening_pdf(row)
        messages.success(request, "Saved, and a new PDF has been filed.")
        return redirect("staff:opening", matter.pk)
    return render(request, "staff/opening.html", {
        **matter_context(matter, "letters"), "opening": row, "opening_form": form, "facts": services.opening_facts(matter)})


@module_required(3)
def dates(request, pk):
    matter = get_matter(request, pk)
    suggestion = services.visa_expiry_suggestion(matter)
    initial = {"kind": "visa_expiry", "date": suggestion} if suggestion else None
    form = DeadlineForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        row = form.save(commit=False)
        row.matter, row.created_by = matter, request.user
        row.save()
        audit.record("deadline.added", f"{row.label} on {row.date:%d/%m/%Y}", request=request, matter=matter)
        messages.success(request, "Date added.")
        return redirect("staff:dates", matter.pk)
    return render(request, "staff/dates.html", {
        **matter_context(matter, "dates"), "date_form": form, "deadlines": matter.deadlines.prefetch_related("alerts"),
        "suggestion": suggestion, "reviews": matter.file_reviews.select_related("completed_by"), "checks": FileReview.CHECKS,
    })


@module_required(3)
@require_POST
def deadline_done(request, pk):
    row = get_object_or_404(own(request, Deadline.objects.all()), pk=pk)
    row.done_at = None if row.done_at else timezone.now()
    row.save(update_fields=["done_at"])
    audit.record("deadline.done" if row.done_at else "deadline.reopened", row.label, request=request, matter=row.matter)
    return redirect("staff:dates", row.matter_id)


@module_required(3)
@require_POST
def review_complete(request, pk):
    row = get_object_or_404(own(request, FileReview.objects.all()), pk=pk, completed_at=None)
    checks, actions = request.POST.getlist("checks"), request.POST.get("actions", "")
    if len(checks) < len(FileReview.CHECKS) and not actions.strip():
        messages.error(request, "Say what action is needed for anything you left unticked.")
    else:
        services.complete_review(row, checks, actions, request.user, request)
        messages.success(request, "File review recorded. The next one has been scheduled.")
    return redirect("staff:dates", row.matter_id)


@module_required(3)
def compliance(request):
    today = timezone.localdate()
    return render(request, "staff/compliance.html", {
        "deadlines": own(request, Deadline.objects.filter(done_at=None)).exclude(matter__status="closed").select_related("matter__client")[:200],
        "reviews": own(request, FileReview.objects.filter(completed_at=None, due_on__lte=today + timedelta(days=30))).exclude(
            matter__status="closed").select_related("matter__client", "matter__responsible")[:200],
        "post": own(request, PostItem.objects.filter(posted_at=None)).select_related("matter__client", "file"),
    })


@module_required(3)
@require_POST
def post_done(request, pk):
    row = get_object_or_404(own(request, PostItem.objects.all()), pk=pk, posted_at=None)
    row.posted_at, row.posted_by = timezone.now(), request.user
    row.save()
    audit.record("post.sent", f"Posted: {row.title}", request=request, matter=row.matter)
    messages.success(request, "Marked as posted.")
    return redirect("staff:compliance")


# --- Module 4 --------------------------------------------------------------------------

@module_required(4)
def comms(request, pk):
    matter = get_matter(request, pk)
    which = request.POST.get("form")
    log_form = CommunicationForm(request.POST if which == "log" else None, initial={"at": timezone.localtime(), "kind": "telephone"})
    message_form = MessageForm(request.POST if which == "message" else None, prefix="msg")
    if which == "log" and log_form.is_valid():
        row = log_form.save(commit=False)
        row.matter, row.recorded_by = matter, request.user
        row.save()
        if log_form.cleaned_data.get("record_time"):
            TimeEntry.objects.create(
                matter=matter, user=request.user, date=timezone.localdate(row.at), minutes=row.minutes, communication=row,
                is_billable=log_form.cleaned_data["billable"], hourly_rate=request.user.hourly_rate,
                narrative=f"{row.get_kind_display()}: {row.subject}"[:500])
        audit.record("comms.logged", f"{row.get_kind_display()} logged: {row.subject}", request=request, matter=matter)
        messages.success(request, "Added to the timeline.")
        return redirect("staff:comms", matter.pk)
    if which == "message" and message_form.is_valid():
        queue_email("message", matter.client.email, {**message_form.cleaned_data, "sender": request.user.display_name},
                    matter=matter, created_by=request.user)
        audit.record("comms.email_sent", f"Email to client: {message_form.cleaned_data['subject']}", request=request, matter=matter)
        messages.success(request, "Email sent and added to the timeline.")
        return redirect("staff:comms", matter.pk)
    entries = services.timeline(matter)
    if request.GET.get("export") == "csv":
        audit.record("comms.exported", "Communications exported", request=request, matter=matter)
        return csv_response(f"{matter.client.code}-communications.csv", ["Date", "Time", "Type", "Who", "Subject", "Minutes", "Note"], [
            [f"{timezone.localtime(e['at']):%Y-%m-%d}", f"{timezone.localtime(e['at']):%H:%M}", e["label"], e["who"], e["subject"], e["minutes"] or "", e["body"]]
            for e in entries])
    kind = request.GET.get("kind", "")
    if kind:
        entries = [e for e in entries if e["kind"].startswith(kind)]
    return render(request, "staff/comms.html", {
        **matter_context(matter, "comms"), "entries": entries, "log_form": log_form, "message_form": message_form, "kind": kind,
        "kinds": [("", "All"), ("email", "Emails"), ("telephone", "Calls"), ("conference", "Meetings"), ("home_office", "Home Office"), ("note", "Notes")]})


@module_required(4)
def unfiled(request):
    """Emails the system would not guess about."""
    if request.method == "POST":
        row = get_object_or_404(services.unfiled_for(request.user), pk=request.POST.get("email"))
        if request.POST.get("action") == "ignore":
            row.is_ignored = True
        else:
            row.matter = get_object_or_404(Matter.objects.for_user(request.user), pk=request.POST.get("matter"))
            audit.record("email.filed", f"Email filed by hand: {row.subject}", request=request, matter=row.matter)
        row.save()
        messages.success(request, "Done.")
        return redirect("staff:unfiled")
    return render(request, "staff/unfiled.html", {
        "emails": services.unfiled_for(request.user),
        "matters": Matter.objects.for_user(request.user).open().select_related("client").order_by("client__last_name")})


# --- Module 5 -------------------------------------------------------------------------------

def _totals(entries):
    billable = [e for e in entries if e.is_billable]
    return {"units": sum(e.units for e in entries), "hours": sum((e.hours for e in entries), Decimal(0)),
            "billable_hours": sum((e.hours for e in billable), Decimal(0)), "value": sum((e.value for e in billable), Decimal(0))}


@module_required(5)
def matter_time(request, pk):
    matter = get_matter(request, pk)
    form = TimeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        row = form.save(commit=False)
        row.matter, row.user, row.hourly_rate = matter, request.user, request.user.hourly_rate
        row.save()
        audit.record("time.recorded", f"{row.units} units recorded by {request.user.display_name}", request=request, matter=matter)
        messages.success(request, f"{row.units} unit{'s' if row.units != 1 else ''} recorded.")
        return redirect("staff:matter_time", matter.pk)
    entries = list(matter.time_entries.select_related("user"))
    return render(request, "staff/time.html", {**matter_context(matter, "time"), "time_form": form, "entries": entries, "totals": _totals(entries)})


@module_required(5)
@require_POST
def time_delete(request, pk):
    row = get_object_or_404(own(request, TimeEntry.objects.all()), pk=pk)
    if row.user_id != request.user.pk and not request.user.is_firm_admin:
        messages.error(request, "You can only remove your own time.")
    else:
        audit.record("time.removed", f"{row.units} units removed: {row.narrative}", request=request, matter=row.matter)
        row.delete()
        messages.success(request, "Time removed.")
    return redirect("staff:matter_time", row.matter_id)


@module_required(5)
def time_report(request):
    today = timezone.localdate()
    start = parse_date(request.GET.get("from")) or today - timedelta(days=today.weekday())
    end = parse_date(request.GET.get("to")) or today
    rows = TimeEntry.objects.filter(date__range=(start, end)).select_related("user", "matter__client")
    # Rates and other people's hours are for administrators.
    if not request.user.is_firm_admin:
        rows = rows.filter(user=request.user)
    elif request.GET.get("person", "").isdigit():
        rows = rows.filter(user_id=request.GET["person"])
    rows = list(rows)
    if request.GET.get("export") == "csv":
        return csv_response(f"time-{start}-{end}.csv",
                            ["Date", "Fee earner", "Role", "Client", "Case reference", "Narrative", "Minutes", "Units", "Hours", "Billable", "Rate", "Value"],
                            [[str(r.date), r.user.display_name, r.user.get_role_display(), r.matter.client.full_name, r.matter.case_reference, r.narrative,
                              r.minutes, r.units, r.hours, "Yes" if r.is_billable else "No", r.hourly_rate, r.value] for r in rows])
    people = {}
    for row in rows:
        people.setdefault(row.user, []).append(row)
    return render(request, "staff/time_report.html", {
        "rows": rows, "start": start, "end": end, "totals": _totals(rows), "by_person": [(p, _totals(e)) for p, e in people.items()],
        "staff": User.objects.filter(is_active=True) if request.user.is_firm_admin else [], "person": request.GET.get("person", "")})
