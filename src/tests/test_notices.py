from datetime import datetime, timedelta

import pytest
from django.core import mail
from django.utils import timezone

from clients.models import Matter
from clients.tasks import send_due_reminders
from core.models import FirmSettings
from documents import services as documents
from notifications.models import OutboundEmail
from notifications.services import queue_email
from notifications.tasks import retry_queued_emails, send_due_notices

from .conftest import jpeg, submit


def send(matter, commit, name="Passport - Main Applicant", seed=0):
    document = matter.documents.get(name=name)
    with commit():
        documents.stage_file(document, jpeg(seed=seed), "x.jpg")
        return submit(document)


def test_invitation_matches_the_specification(matter):
    message = mail.outbox[0]
    html = message.alternatives[0].content
    assert message.to == ["priya@example.com"]
    assert "Upload My Documents" in html and "/portal/open/" in html
    assert "4 days" in html and "Passport - Main Applicant" in html and "Complete your information form" in html
    assert message.reply_to == ["alex@firm.example"], "replies must reach a person, not the no-reply address"
    matter.refresh_from_db()
    assert matter.due_on == timezone.localdate() + timedelta(days=4) and matter.status == "open"


def test_rejection_email_carries_the_reason_and_a_link_to_the_document(matter, commit, solicitor):
    submission = send(matter, commit)
    with commit():
        documents.review(submission, solicitor, False, "Document dated older than 3 months")
    message = mail.outbox[-1]
    assert message.to == ["priya@example.com"] and "Document dated older than 3 months" in message.body
    assert "Review Feedback &amp; Re-upload" in message.alternatives[0].content


def test_solicitor_is_told_about_uploads_and_resolved_rejections(matter, commit, solicitor):
    first = send(matter, commit)
    message = mail.outbox[-1]
    assert message.to == ["alex@firm.example"] and "Open Review Dashboard" in message.alternatives[0].content
    assert first.files.get().file_name in message.body and "IMM-1" in message.subject
    with commit():
        documents.review(first, solicitor, False, "Blurry")
    send(matter, commit, seed=2)
    assert "replaces an earlier one" in mail.outbox[-1].body


def test_saving_over_several_visits_then_one_submit_sends_one_email(matter, client_browser, commit):
    from django.core.files.uploadedfile import SimpleUploadedFile

    base = f"/portal/matters/{matter.pk}/documents/"
    names = ("Passport - Main Applicant", "Marriage Certificate", "Proof of Address - Document 1")
    before = None
    for seed, name in enumerate(names):
        browser = client_browser("priya@example.com")  # signs in again each time
        before = before or len(mail.outbox)
        document = matter.documents.get(name=name)
        with commit():
            browser.post(f"{base}{document.pk}/upload/", {"file": SimpleUploadedFile("x.jpg", jpeg(seed=seed))})
            browser.post(f"{base}{document.pk}/save/", {"note": ""})
    with commit():
        send_due_notices()
    staff = [m for m in mail.outbox if m.to == ["alex@firm.example"]]
    assert staff == [], "nothing goes to the legal team while the client is still saving"
    page = browser.get(base).content.decode()
    assert page.count("Saved, not submitted") == 6 and "Submit 3 documents to" in page and page.count(">Submit") == 1
    with commit():
        browser.post(f"{base}submit/")
        browser.post(f"{base}submit/")  # double click
        send_due_notices()
    staff = [m for m in mail.outbox if m.to == ["alex@firm.example"]]
    assert len(staff) == 1 and "3 documents" in staff[0].subject and all(n in staff[0].body for n in names)


def review_all(matter, commit, solicitor, decisions):
    with commit():
        for seed, name in enumerate(decisions):
            documents.stage_file(matter.documents.get(name=name), jpeg(seed=seed), "x.jpg")
        sent = {s.document.name: s for s in documents.submit_all(matter, "priya@example.com")}
    before = len(mail.outbox)
    counts = []
    for name, reason in decisions.items():
        with commit():
            documents.review(sent[name], solicitor, not reason, reason)
        counts.append(len(mail.outbox) - before)
    return counts


def test_client_gets_one_email_when_the_whole_round_is_reviewed(matter, commit, solicitor):
    counts = review_all(matter, commit, solicitor, {
        "Passport - Main Applicant": "", "Marriage Certificate": "Page 2 is blurry", "Employer Letter": "Too old", "6 Months Payslips": ""})
    assert counts == [0, 0, 0, 1], "no email until the last document has been reviewed"
    message = mail.outbox[-1]
    assert message.to == ["priya@example.com"] and "2 accepted, 2 to send again" in message.subject
    for text in ("Passport - Main Applicant", "6 Months Payslips", "Page 2 is blurry", "Too old", "Proof of Address - Document 1"):
        assert text in message.body
    before = len(mail.outbox)
    with commit():
        send_due_notices()
    assert len(mail.outbox) == before


def test_approvals_alone_are_also_one_email(matter, commit, solicitor):
    assert review_all(matter, commit, solicitor, {"Passport - Main Applicant": "", "Marriage Certificate": ""}) == [0, 1]
    assert "2 accepted" in mail.outbox[-1].subject and "Everything we checked has been accepted" in mail.outbox[-1].body


def test_solicitor_can_send_the_results_early(matter, commit, solicitor, staff_browser):
    browser = staff_browser(solicitor)
    with commit():
        for seed, name in enumerate(("Passport - Main Applicant", "Marriage Certificate")):
            documents.stage_file(matter.documents.get(name=name), jpeg(seed=seed), "x.jpg")
        first, second = documents.submit_all(matter, "priya@example.com")
    with commit():
        documents.review(first, solicitor, True)
    assert "1 decision not emailed to the client yet" in browser.get(f"/staff/matters/{matter.pk}/").content.decode()
    before = len(mail.outbox)
    with commit():
        browser.post(f"/staff/matters/{matter.pk}/do/send-results/")
        browser.post(f"/staff/matters/{matter.pk}/do/send-results/")
    assert len(mail.outbox) == before + 1
    with commit():
        documents.review(second, solicitor, False, "Blurry")
    assert len(mail.outbox) == before + 2 and first.document.name not in mail.outbox[-1].body, "only what is new"


def test_slip_corrected_in_time_never_reaches_the_client(matter, commit, solicitor):
    FirmSettings.objects.update(review_notice_minutes=5)
    submission = send(matter, commit)
    before = len(mail.outbox)
    with commit():
        documents.review(submission, solicitor, False, "Oops")
        send_due_notices()
    assert len(mail.outbox) == before, "still inside the wait"
    with commit():
        documents.review(submission, solicitor, True)
    Matter.objects.update(review_notice_at=timezone.now() - timedelta(seconds=1))
    with commit():
        send_due_notices()
    assert len(mail.outbox) == before + 1 and "Oops" not in mail.outbox[-1].body and "1 accepted" in mail.outbox[-1].subject


def due_now():
    Matter.objects.update(next_reminder_at=timezone.now() - timedelta(minutes=1))


def test_automatic_reminders_run_until_the_client_finishes(matter, commit, solicitor):
    due_now()
    with commit():
        send_due_reminders()
        send_due_reminders()  # a second run straight after sends nothing
    reminders = [m for m in mail.outbox if m.subject.startswith("Reminder")]
    assert len(reminders) == 1 and "Marriage Certificate" in reminders[0].body and "Photos Together" not in reminders[0].body
    matter.refresh_from_db()
    assert matter.reminders_sent == 1 and matter.next_reminder_at > timezone.now()


def test_no_reminder_when_nothing_is_outstanding(make_matter, commit):
    matter = make_matter("FAM-1", "Family - Matrimonial / Divorce", "sofia@example.com", "Sofia")
    for seed, document in enumerate(matter.documents.filter(is_mandatory=True)):
        send(matter, commit, document.name, seed)
    due_now()
    before = len(mail.outbox)
    with commit():
        send_due_reminders()
    matter.refresh_from_db()
    assert len(mail.outbox) == before and matter.next_reminder_at is None


def test_rejection_restarts_reminders(make_matter, commit, solicitor):
    matter = make_matter("FAM-1", "Family - Matrimonial / Divorce", "sofia@example.com", "Sofia")
    submission = send(matter, commit)
    Matter.objects.filter(pk=matter.pk).update(next_reminder_at=None)
    documents.review(submission, solicitor, False, "Expired")
    matter.refresh_from_db()
    assert matter.next_reminder_at


def test_reminders_stop_at_the_limit(matter, commit):
    Matter.objects.update(reminders_sent=10)
    due_now()
    before = len(mail.outbox)
    with commit():
        send_due_reminders()
    assert len(mail.outbox) == before


def test_reminder_time_skips_weekends_and_survives_clock_changes(matter):
    firm = FirmSettings.load()
    london = timezone.get_current_timezone()
    matter.plan_next_reminder(firm, datetime(2026, 1, 1, 15, 0, tzinfo=london))  # Thursday + 2 days = Saturday
    assert timezone.localtime(matter.next_reminder_at).strftime("%a %H:%M") == "Mon 09:00"
    matter.plan_next_reminder(firm, datetime(2026, 3, 27, 15, 0, tzinfo=london))  # over the change to summer time
    assert timezone.localtime(matter.next_reminder_at).strftime("%d %H:%M") == "30 09:00"


def test_one_click_reminder(matter, staff_browser, solicitor, commit):
    browser = staff_browser(solicitor)
    with commit():
        browser.post(f"/staff/matters/{matter.pk}/remind/")
        browser.post(f"/staff/matters/{matter.pk}/remind/")  # double click
    assert len([m for m in mail.outbox if m.subject.startswith("Reminder")]) == 1


def test_mail_server_outage_is_retried(matter, commit, monkeypatch):
    import smtplib

    from django.core.mail import EmailMultiAlternatives

    with monkeypatch.context() as patch:
        patch.setattr(EmailMultiAlternatives, "send", lambda self: (_ for _ in ()).throw(smtplib.SMTPServerDisconnected("down")))
        with commit():
            queue_email("message", "priya@example.com", {"subject": "Hello", "body": "Text", "sender": "R"}, matter=matter)
    row = OutboundEmail.objects.get(kind="message")
    assert row.status == "queued" and row.attempts == 1
    OutboundEmail.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(minutes=5))
    retry_queued_emails()
    row.refresh_from_db()
    assert row.status == "sent" and "Text" in row.body


def test_codes_and_links_are_not_kept(matter, client_browser):
    client_browser("priya@example.com")
    code = OutboundEmail.objects.get(kind="login_code")
    assert code.body == "" and code.context is None
    invitation = OutboundEmail.objects.get(kind="documents_requested")
    assert "[secure link]" in invitation.body and "/portal/open/" not in invitation.body


@pytest.mark.parametrize("name", ["O'Brien & Sons <b>"])
def test_names_are_escaped_in_html_and_plain_in_text(make_matter, name):
    make_matter("IMM-9", email="x@example.com", first=name)
    message = next(m for m in mail.outbox if m.to == ["x@example.com"])
    assert "O&#x27;Brien &amp; Sons &lt;b&gt;" in message.alternatives[0].content and name in message.body
