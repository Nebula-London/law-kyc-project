from datetime import date, timedelta
from decimal import Decimal
from email.message import EmailMessage

import pytest
from django.core import mail
from django.utils import timezone

from clients.models import Matter
from core.management.commands.seed_demo import spouse_answers
from intake import services as intake
from notifications.models import OutboundEmail
from practice import services, tasks
from practice.models import Communication, Deadline, FileReview, LetterTemplate, PostItem, TimeEntry


def test_letters_are_delivered_and_accepted(matter, solicitor, staff_browser, client_browser, commit):
    browser = staff_browser(solicitor)
    template = LetterTemplate.objects.get(name="Client Care Letter")
    browser.post(f"/staff/matters/{matter.pk}/letters/", {"template": template.pk})
    letter = matter.letters.get()
    assert "Dear Priya" in letter.body and "IMM-1" in letter.body
    # Placeholder wording can never reach a client.
    browser.post(f"/staff/letters/{letter.pk}/", {"action": "send", "body": letter.body})
    letter.refresh_from_db()
    assert letter.status == "draft"
    with commit():
        browser.post(f"/staff/letters/{letter.pk}/", {"action": "send", "body": "# Terms\n\nDear Priya\n\n- One <b>\n- Two"})
    letter.refresh_from_db()
    assert letter.status == "sent" and "/Letters and Forms/" in letter.file.cloud_path
    portal = client_browser("priya@example.com")
    page = portal.get(f"/portal/matters/{matter.pk}/letters/").content.decode()
    assert "<li>One &lt;b&gt;</li>" in page
    portal.post(f"/portal/matters/{matter.pk}/letters/", {"letter": letter.pk, "name": "Priya Sharma"})
    letter.refresh_from_db()
    assert letter.status == "sent", "the box was not ticked"
    portal.post(f"/portal/matters/{matter.pk}/letters/", {"letter": letter.pk, "name": "Priya Sharma", "agree": "1"})
    letter.refresh_from_db()
    assert letter.status == "accepted" and letter.accepted_name == "Priya Sharma" and letter.accepted_ip


def test_matter_open_form_fills_itself(matter, commit, staff_browser, solicitor, client_browser):
    form = matter.questionnaire
    intake.save_answers(form, spouse_answers(timezone.localdate()))
    with commit():
        intake.submit(form, "Priya", "priya@example.com")
    matter = Matter.objects.get(pk=matter.pk)
    assert matter.opening.file.sync == "synced"
    assert dict(services.opening_facts(matter))["Nationality"] == "India"
    assert any("Matter opening form ready" in m.subject for m in mail.outbox)
    browser = staff_browser(solicitor)
    url = f"/staff/matters/{matter.pk}/opening/"
    browser.post(url, {"action": "complete", "conflict_checked": "on", "risk": "low"})
    matter.opening.refresh_from_db()
    assert matter.opening.completed_at is None
    browser.post(url, {"action": "complete", "conflict_checked": "on", "identity_verified": "on", "funds_checked": "on", "sanctions_checked": "on", "risk": "low"})
    matter.opening.refresh_from_db()
    assert matter.opening.completed_by == solicitor
    # It is internal, so the client must not be able to fetch it.
    assert client_browser("priya@example.com").get(f"/portal/files/{matter.opening.file_id}/").status_code == 404


def test_deadline_alerts_go_by_email_and_post_once(matter, commit, solicitor):
    row = Deadline.objects.create(matter=matter, kind="visa_expiry", date=timezone.localdate() + timedelta(days=14), tell_client_post=True, created_by=solicitor)
    before = len(mail.outbox)
    with commit():
        assert services.alert_deadline(row, 14)
        assert not services.alert_deadline(row, 14)
    assert {m.to[0] for m in mail.outbox[before:]} == {"alex@firm.example", "priya@example.com"}
    assert PostItem.objects.get().file.sync == "synced"


@pytest.mark.parametrize("left, expected", [(31, None), (30, 30), (20, 30), (14, 14), (8, 14), (7, 7), (1, 1), (0, 1), (-1, None)])
def test_only_the_nearest_alert_step_is_due(left, expected):
    row = Deadline(date=timezone.localdate() + timedelta(days=left))
    assert services.due_step(row, [30, 14, 7, 1]) == expected


def test_file_reviews_roll_forward(matter, solicitor):
    tasks.schedule_file_reviews()
    tasks.schedule_file_reviews()
    review = FileReview.objects.get()
    assert review.due_on == services.add_months(timezone.localdate(matter.created_at), 3)
    services.complete_review(review, ["progress"], "Chase employer letter", solicitor)
    assert FileReview.objects.filter(completed_at=None).count() == 1


def test_month_ends():
    assert services.add_months(date(2026, 11, 30), 3) == date(2027, 2, 28) and services.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)


def raw(subject="Hello", sender="Priya <priya@example.com>", number=1, reply_to=None, html=None):
    message = EmailMessage()
    message["From"], message["To"], message["Subject"], message["Message-ID"] = sender, "team@firm.example", subject, f"<m{number}@example.com>"
    message["Date"] = "Fri, 13 Mar 2026 10:00:00 +0000"
    if reply_to:
        message["In-Reply-To"] = reply_to
    message.set_content("Plain text")
    if html:
        message.clear_content()
        message.set_content(html, subtype="html")
    return message.as_bytes()


def test_inbound_email_finds_its_matter(make_matter, commit):
    first = make_matter("IMM-1")
    services.record_inbound(raw())
    assert Communication.objects.get().matter == first
    assert services.record_inbound(raw()) is None, "the same message twice"


def test_inbound_email_is_never_guessed(make_matter):
    one, two = make_matter("IMM-1"), make_matter("IMM-10")  # one person, two matters
    assert services.record_inbound(raw(number=1)).matter is None
    assert services.record_inbound(raw("Re: papers IMM-10", number=2)).matter == two
    assert services.record_inbound(raw("Re: IMM-1", number=3)).matter == one
    assert services.record_inbound(raw("Re: IMM-1", "Someone <other@example.com>", 4)).matter is None, "a reference alone is not proof"
    sent = OutboundEmail.objects.filter(matter=two, status="sent").first()
    assert services.record_inbound(raw("Re: your email", number=5, reply_to=sent.message_id)).matter == two


def test_html_email_is_stored_as_text(matter):
    row = services.record_inbound(raw(html="<style>x{}</style><p>Dear&nbsp;all</p><script>alert(1)</script>Bye"))
    assert "Dear" in row.body and "alert" not in row.body and "<" not in row.body


def test_timeline_joins_everything(matter, staff_browser, solicitor, commit):
    browser = staff_browser(solicitor)
    services.record_inbound(raw("Question"))
    with commit():
        browser.post(f"/staff/matters/{matter.pk}/communications/", {
            "form": "log", "kind": "telephone", "at": "2026-03-01T10:00", "minutes": "13", "people": "Priya", "subject": "=Advice call",
            "body": "Discussed payslips", "record_time": "on", "billable": "on"})
        browser.post(f"/staff/matters/{matter.pk}/communications/", {"form": "message", "msg-subject": "Next steps", "msg-body": "Hello"})
    kinds = {e["kind"] for e in services.timeline(matter)}
    assert kinds == {"email_in", "email_out", "telephone"}
    assert "Next steps (IMM-1)" in mail.outbox[-1].subject
    entry = TimeEntry.objects.get()
    assert (entry.units, entry.hours, entry.value) == (3, Decimal("0.3"), Decimal("60.00"))
    export = browser.get(f"/staff/matters/{matter.pk}/communications/?export=csv").content.decode()
    assert "'=Advice call" in export, "formulas are defused"


def test_time_keeps_the_rate_it_was_recorded_at(matter, staff_browser, solicitor, assistant):
    browser = staff_browser(solicitor)
    browser.post(f"/staff/matters/{matter.pk}/time/", {"date": "2026-03-02", "minutes": "60", "is_billable": "on", "narrative": "Drafting"})
    browser.post(f"/staff/matters/{matter.pk}/time/", {"date": "2026-03-02", "minutes": "30", "narrative": "Filing"})
    solicitor.hourly_rate = 500
    solicitor.save()
    assert sum(e.value for e in TimeEntry.objects.all()) == Decimal("200.00")
    other = staff_browser(assistant)
    assert "Drafting" not in other.get("/staff/time/?from=2026-03-01&to=2026-03-31").content.decode()
    other.post(f"/staff/time/{TimeEntry.objects.first().pk}/remove/")
    assert TimeEntry.objects.count() == 2


@pytest.mark.parametrize("path", ["letters/", "dates/", "communications/", "time/"])
def test_modules_can_be_switched_off(path, matter, staff_browser, solicitor, settings):
    browser = staff_browser(solicitor)
    settings.OPTIONAL_MODULES = set()
    assert browser.get(f"/staff/matters/{matter.pk}/{path}").status_code == 404
    page = browser.get(f"/staff/matters/{matter.pk}/").content.decode()
    assert "Communications" not in page and "Key dates" not in page
