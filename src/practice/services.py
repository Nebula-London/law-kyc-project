import email
import email.policy
import html
import re
from email.utils import parseaddr, parsedate_to_datetime

from django.conf import settings
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.formats import date_format

from clients.models import Client, Matter
from core import audit
from core.models import FirmSettings
from documents.services import store_generated_pdf
from notifications import notices
from notifications.models import OutboundEmail
from notifications.services import queue_email

from .models import Communication, Deadline, DeadlineAlert, FileReview, Letter, LetterTemplate, MatterOpening, PostItem


def enabled(module):
    return module in settings.OPTIONAL_MODULES


# --- Letters --------------------------------------------------------------------

TOKENS = ("client_name", "first_name", "case_reference", "matter_title", "responsible", "firm_name", "firm_phone", "today")


def fill(body, matter):
    firm = FirmSettings.load()
    data = {
        "client_name": matter.client.full_name, "first_name": matter.client.first_name,
        "case_reference": matter.case_reference, "matter_title": matter.title,
        "responsible": matter.responsible.display_name, "firm_name": firm.firm_name, "firm_phone": firm.firm_phone,
        "today": date_format(timezone.localdate(), "j F Y"),
    }
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: data.get(m.group(1), m.group(0)), body)


def body_to_html(text):
    """A tiny, safe subset: headings, bullets and paragraphs. Everything is escaped."""
    out, bullets, paragraph = [], [], []

    def close():
        if bullets:
            out.append("<ul>" + "".join(f"<li>{b}</li>" for b in bullets) + "</ul>")
            bullets.clear()
        if paragraph:
            out.append("<p>" + "<br>".join(paragraph) + "</p>")
            paragraph.clear()

    for line in text.splitlines():
        line = html.escape(line.strip())
        if line.startswith("# "):
            close()
            out.append(f"<h2>{line[2:]}</h2>")
        elif line.startswith("- "):
            if paragraph:
                close()
            bullets.append(line[2:])
        elif not line:
            close()
        else:
            if bullets:
                close()
            paragraph.append(line)
    close()
    return "".join(out)


def _letter_pdf(matter, title, body, address=""):
    from intake.pdf import html_to_pdf

    return html_to_pdf(render_to_string("pdf/letter.html", {
        "firm": FirmSettings.load(), "matter": matter, "title": title, "body_html": body_to_html(body), "address": address,
        "today": timezone.localdate(),
    }))


def _file(matter, title, data):
    from documents.naming import matter_values, safe_segment

    stamp = timezone.localtime().strftime("%Y%m%d-%H%M%S")
    values = matter_values(matter)
    name = f"{values['case_ref']}_{values['client_name']}_{safe_segment(title)}_{stamp}.pdf"
    return store_generated_pdf(matter, data, f"{matter.folder}/Letters and Forms", name)


def create_letter(matter, template, user):
    return Letter.objects.create(
        matter=matter, title=template.name, body=fill(template.body, matter),
        needs_acceptance=template.needs_acceptance, created_by=user,
    )


@transaction.atomic
def send_letter(letter, user=None, request=None):
    letter = Letter.objects.select_for_update().select_related("matter__client", "matter__responsible").get(pk=letter.pk)
    if letter.status != Letter.Status.DRAFT:
        return letter
    matter = letter.matter
    letter.file = _file(matter, letter.title, _letter_pdf(matter, letter.title, letter.body))
    letter.status, letter.sent_at = Letter.Status.SENT, timezone.now()
    letter.save()
    queue_email("letter_ready", matter.client.email, {
        **notices.client_context(matter), "letter_title": letter.title, "needs_acceptance": letter.needs_acceptance,
        "link_target": "letters",
    }, matter=matter, created_by=user)
    audit.record("letter.sent", f"{letter.title} sent to client", request=request, user=user, matter=matter)
    return letter


@transaction.atomic
def accept_letter(letter, name, request):
    letter = Letter.objects.select_for_update().get(pk=letter.pk)
    if letter.status != Letter.Status.SENT or not letter.needs_acceptance:
        return False
    letter.status, letter.accepted_at = Letter.Status.ACCEPTED, timezone.now()
    letter.accepted_name, letter.accepted_ip = name[:200], getattr(request, "client_ip", None)
    letter.save()
    audit.record("letter.accepted", f"{letter.title} accepted by {name}", request=request, matter=letter.matter,
                 client=request.portal_email, file_sha256=letter.file.sha256 if letter.file else "")
    return True


def on_first_invitation(matter, user):
    if enabled(3):
        for template in LetterTemplate.objects.filter(send_with_invitation=True, is_archived=False):
            send_letter(create_letter(matter, template, user), user)


# --- Matter opening form ------------------------------------------------------------

def opening_facts(matter):
    """Answers the Matter Open Form needs, taken from the submitted questionnaire."""
    from intake import schema
    from intake.services import answers_for, display_value, label

    form = getattr(matter, "questionnaire", None)
    if form is None:
        return []
    answers = answers_for(form)
    wanted = ("full_name", "dob", "nationality", "passport_number", "passport_expires", "ni_number", "contact_email",
              "contact_phone", "current_visa", "visa_expires", "relationship", "partner_name", "employment", "employer")
    facts = [
        (label(form, schema.QUESTIONS[key].label), display_value(schema.QUESTIONS[key], answers.get(key)))
        for key in wanted if answers.get(key) and schema.is_shown(schema.QUESTIONS[key], answers)
    ]
    home = next((r for r in answers.get("addresses") or [] if not r.get("to")), None)
    if home:
        facts.append(("Current address", ", ".join(filter(None, (home.get(k) for k in ("line", "town", "postcode", "country"))))))
    return facts


def build_opening_pdf(opening):
    from intake.pdf import html_to_pdf

    matter = opening.matter
    data = html_to_pdf(render_to_string("pdf/matter_open.html", {
        "firm": FirmSettings.load(), "matter": matter, "opening": opening, "facts": opening_facts(matter),
        "today": timezone.localdate(),
    }))
    opening.file = _file(matter, "Matter-Opening-Form", data)
    opening.save()


def on_form_submitted(matter):
    if not enabled(3):
        return
    opening, created = MatterOpening.objects.get_or_create(matter=matter)
    if opening.completed_at:
        return
    build_opening_pdf(opening)
    if created:
        queue_email("matter_open", matter.responsible.email, {
            **notices.client_context(matter), "review_path": f"/staff/matters/{matter.pk}/opening/",
        }, matter=matter)
        audit.record("matter.opening_form", "Matter opening form filled from the questionnaire", matter=matter)


# --- Deadlines ------------------------------------------------------------------------

def alert_steps(firm):
    return sorted({int(d) for d in re.findall(r"\d+", firm.deadline_alert_days)}, reverse=True)


def current_address(matter):
    form = getattr(matter, "questionnaire", None)
    rows = []
    if form:
        answer = form.answers.filter(key="addresses").first()
        rows = (answer.value if answer else None) or []
    home = next((r for r in rows if not r.get("to")), None)
    return "\n".join(filter(None, (home.get(k) for k in ("line", "town", "postcode", "country")))) if home else ""


@transaction.atomic
def alert_deadline(deadline, step):
    """Sends one step of alerts. The unique row makes a second run a no-op."""
    try:
        with transaction.atomic():
            DeadlineAlert.objects.create(deadline=deadline, days_before=step)
    except IntegrityError:
        return False
    matter = deadline.matter
    base = {**notices.client_context(matter), "deadline_label": deadline.label,
            "date_label": date_format(deadline.date, "j F Y"), "days_left": deadline.days_left}
    for address in notices.staff_recipients(matter):
        queue_email("deadline_alert", address, {**base, "for_staff": True, "review_path": f"/staff/matters/{matter.pk}/dates/"}, matter=matter)
    if matter.status == Matter.Status.OPEN and deadline.tell_client_email:
        queue_email("deadline_alert", matter.client.email, {**base, "for_staff": False, "link_target": ""}, matter=matter)
    if deadline.tell_client_post:
        address = current_address(matter)
        body = (f"Dear {matter.client.first_name},\n\n# {deadline.label}\n\nThe date for this is "
                f"{date_format(deadline.date, 'j F Y')}. That is {deadline.days_left} days from today.\n\n"
                f"Please contact {matter.responsible.display_name} straight away if there is anything you still need "
                f"to send us or if your circumstances have changed.\n\nYours sincerely\n\n{FirmSettings.load().firm_name}")
        title = f"Deadline letter {deadline.get_kind_display()}"
        PostItem.objects.create(
            matter=matter, title=f"{deadline.label} ({step} day alert)", address=address,
            file=_file(matter, title, _letter_pdf(matter, deadline.label, body, address)),
        )
    audit.record("deadline.alerted", f"{deadline.label}: alert sent {deadline.days_left} days before", matter=matter)
    return True


def due_step(deadline, steps):
    """The nearest step already reached. Missed earlier steps are skipped, not sent in a burst."""
    left = deadline.days_left
    if left < 0:
        return None
    reached = [s for s in steps if left <= s]
    return min(reached) if reached else None


# --- File reviews ------------------------------------------------------------------------

def add_months(day, months):
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    for last in (day.day, 30, 29, 28):
        try:
            return day.replace(year=year, month=month, day=last)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def ensure_review(matter, firm=None):
    firm = firm or FirmSettings.load()
    if matter.file_reviews.filter(completed_at=None).exists():
        return None
    last = matter.file_reviews.exclude(completed_at=None).order_by("-completed_at").first()
    base = timezone.localdate(last.completed_at) if last else timezone.localdate(matter.created_at)
    return FileReview.objects.create(matter=matter, due_on=add_months(base, firm.file_review_months))


@transaction.atomic
def complete_review(review, checks, actions, user, request=None):
    review.checks = [key for key, _ in FileReview.CHECKS if key in checks]
    review.actions, review.completed_at, review.completed_by = actions.strip(), timezone.now(), user
    review.save()
    audit.record("review.completed", f"File review completed ({len(review.checks)} of {len(FileReview.CHECKS)} checks passed)",
                 request=request, user=user, matter=review.matter, checks=review.checks)
    ensure_review(review.matter)


# --- Communications ---------------------------------------------------------------------------

def match_matter(message, sender):
    """A case reference in the subject wins. Otherwise a reply to one of our emails,
    then a sender with exactly one open matter. A guess is never filed."""
    subject = message.get("Subject", "")
    open_matters = Matter.objects.open().select_related("client")
    for matter in open_matters:
        # A reference alone can be forged or mistyped, so the sender has to match as well.
        if re.search(rf"(?<!\w){re.escape(matter.case_reference)}(?!\w)", subject, re.I) and matter.client.email == sender:
            return matter
    references = re.findall(r"<[^<>\s]+>", f"{message.get('In-Reply-To', '')} {message.get('References', '')}")
    if references:
        row = OutboundEmail.objects.filter(message_id__in=references, to__iexact=sender, matter__isnull=False).first()
        if row:
            return row.matter
    owned = [m for m in open_matters if m.client.email == sender]
    return owned[0] if len(owned) == 1 else None


def _plain_body(message):
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, UnicodeError):
        text = part.get_payload(decode=True).decode("utf-8", "replace")
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", "", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br\s*/?>|</p>", "\n", text)))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:100_000]


def record_inbound(raw):
    """Stores one received email. Returns None when it has been seen before."""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    message_id = str(message.get("Message-ID", "")).strip()[:300] or None
    if message_id and Communication.objects.filter(message_id=message_id).exists():
        return None
    sender = parseaddr(str(message.get("From", "")))[1].lower()
    try:
        at = parsedate_to_datetime(str(message["Date"]))
        at = at if timezone.is_aware(at) else timezone.make_aware(at)
    except (TypeError, ValueError):
        at = timezone.now()
    names = [a.get_filename() for a in message.iter_attachments() if a.get_filename()]
    body = _plain_body(message)
    if names:
        body += "\n\n[Attachments left in the mailbox: " + ", ".join(names) + "]"
    matter = match_matter(message, sender)
    row = Communication.objects.create(
        matter=matter, kind=Communication.Kind.EMAIL_IN, at=at, sender=sender[:254], people=str(message.get("From", ""))[:300],
        subject=str(message.get("Subject", "") or "(no subject)")[:250], body=body, message_id=message_id,
    )
    if matter:
        audit.record("email.received", f"Email received: {row.subject}", matter=matter, client=sender)
    return row


def unfiled_for(user):
    """Emails nobody has filed. Someone who is not an administrator sees one only
    when the sender is a client of theirs and of nobody else's."""
    rows = Communication.objects.filter(matter=None, is_ignored=False)
    if user.is_firm_admin:
        return rows
    mine = set(Client.objects.for_user(user).values_list("email", flat=True))
    others = set(Client.objects.exclude(pk__in=Client.objects.for_user(user)).values_list("email", flat=True))
    return rows.filter(sender__in=mine - others)


def timeline(matter):
    """Everything said on a matter, newest first, whichever system produced it."""
    entries = [
        {"at": c.at, "kind": c.kind, "label": c.get_kind_display(), "subject": c.subject, "body": c.body,
         "who": c.people or (c.recorded_by.display_name if c.recorded_by else ""), "minutes": c.minutes}
        for c in matter.communications.select_related("recorded_by")
    ]
    entries += [
        {"at": e.sent_at or e.created_at, "kind": "email_out", "label": "Email sent" if e.status == "sent" else f"Email {e.status}",
         "subject": e.subject, "body": e.body, "who": f"To {e.to}", "minutes": None}
        for e in matter.emails.all()
    ]
    return sorted(entries, key=lambda e: e["at"], reverse=True)


def visa_expiry_suggestion(matter):
    """The expiry date the client typed, if it is not already on the deadline list."""
    from intake.values import parse_date

    form = getattr(matter, "questionnaire", None)
    answer = form.answers.filter(key="visa_expires").first() if form else None
    expiry = parse_date(answer.value) if answer else None
    if expiry and expiry >= timezone.localdate() and not matter.deadlines.filter(kind=Deadline.Kind.VISA_EXPIRY).exists():
        return expiry
    return None


