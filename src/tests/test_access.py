import re
from datetime import timedelta

import pytest
from django.core import mail
from django.test import Client as Browser
from django.utils import timezone

from accounts.models import OneTimeCode, normalise_mobile
from accounts.services import make_portal_link
from core.models import AuditEvent

from .conftest import last_code

PASSWORD = "correct horse battery"


def test_staff_need_password_and_texted_code(solicitor):
    browser = Browser()
    assert browser.get("/staff/").status_code == 302
    browser.post("/staff/login/", {"username": "alex", "password": PASSWORD})
    # The password alone opens nothing.
    assert browser.get("/staff/").url.startswith("/staff/login/")
    assert mail.outbox[-1].to == ["447700900101@sms.demo.example"]
    browser.post("/staff/login/code/", {"code": last_code()})
    assert browser.get("/staff/").status_code == 200
    assert AuditEvent.objects.filter(action="staff.signed_in").exists()


def test_wrong_password_is_locked_out_even_when_later_correct(solicitor):
    browser = Browser()
    for _ in range(8):
        browser.post("/staff/login/", {"username": "alex", "password": "wrong"})
    reply = browser.post("/staff/login/", {"username": "alex", "password": PASSWORD})
    assert reply.status_code == 200
    assert b"Too many attempts" in reply.content
    assert not mail.outbox


def test_code_allows_five_guesses_only(solicitor):
    row, code = OneTimeCode.issue(user=solicitor)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert OneTimeCode.verify(row.pk, wrong) is None
    assert OneTimeCode.verify(row.pk, code) is None


def test_code_works_once_and_expires(solicitor):
    row, code = OneTimeCode.issue(user=solicitor)
    assert OneTimeCode.verify(row.pk, code)
    assert OneTimeCode.verify(row.pk, code) is None
    row, code = OneTimeCode.issue(user=solicitor)
    OneTimeCode.objects.filter(pk=row.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert OneTimeCode.verify(row.pk, code) is None


def test_new_code_retires_the_old_one(solicitor):
    first, code = OneTimeCode.issue(user=solicitor)
    OneTimeCode.issue(user=solicitor)
    assert OneTimeCode.verify(first.pk, code) is None


def test_code_is_not_stored_in_clear(solicitor):
    row, code = OneTimeCode.issue(user=solicitor)
    assert code not in f"{row.digest}{row.nonce}"


def test_staff_next_cannot_leave_the_site(solicitor):
    browser = Browser()
    browser.post("/staff/login/", {"username": "alex", "password": PASSWORD, "next": "https://evil.example/"})
    assert browser.post("/staff/login/code/", {"code": last_code()}).url == "/staff/"


def test_magic_link_still_needs_an_emailed_code(matter, commit):
    browser = Browser()
    path = make_portal_link(matter).removeprefix("http://testserver")
    before = len(mail.outbox)
    page = browser.get(path)
    assert page.status_code == 200 and b"Email me my code" in page.content
    assert len(mail.outbox) == before, "opening the link must not send anything: mail scanners open links"
    assert browser.get(f"/portal/matters/{matter.pk}/documents/").url == "/portal/login/"
    with commit():
        browser.post(path)
    reply = browser.post("/portal/code/", {"code": last_code("priya@example.com")})
    assert reply.url == f"/portal/matters/{matter.pk}/"


def test_link_to_one_document_lands_there(matter, commit):
    browser = Browser()
    document = matter.documents.first()
    path = make_portal_link(matter, f"doc:{document.pk}").removeprefix("http://testserver")
    with commit():
        browser.post(path)
    assert browser.post("/portal/code/", {"code": last_code("priya@example.com")}).url.endswith(f"/documents/{document.pk}/")


def test_links_can_be_cancelled(matter, staff_browser, solicitor):
    link = make_portal_link(matter).removeprefix("http://testserver")
    staff_browser(solicitor).post(f"/staff/matters/{matter.pk}/do/cancel-links/")
    assert Browser().get(link).status_code == 410
    matter.refresh_from_db()
    assert Browser().get(make_portal_link(type(matter).objects.get(pk=matter.pk)).removeprefix("http://testserver")).status_code == 200


def test_each_case_has_its_own_link(make_matter, commit):
    """The link in an email opens one client's case and nobody else's."""
    priya, daniel = make_matter("IMM-1"), make_matter("IMM-2", email="daniel@example.com", first="Daniel")
    second_case = make_matter("IMM-3")
    links = [make_portal_link(m).removeprefix("http://testserver") for m in (priya, daniel, second_case)]
    assert len(set(links)) == 3
    browser = Browser()
    with commit():
        browser.post(links[1])
    code_for_daniel = last_code("daniel@example.com")
    assert browser.post("/portal/code/", {"code": code_for_daniel}).url == f"/portal/matters/{daniel.pk}/"
    assert browser.get(f"/portal/matters/{priya.pk}/documents/").status_code == 404
    # Priya's link in Daniel's browser asks for a code that only goes to Priya.
    with commit():
        browser.post(links[0])
    assert last_code("priya@example.com") != code_for_daniel


def test_tampered_link_is_refused(matter):
    link = make_portal_link(matter).removeprefix("http://testserver")
    assert Browser().get(link[:-3] + "xx/").status_code == 410


def test_wait_applies_to_unused_codes_only(matter, client_browser, commit, settings):
    settings.OTP_RESEND_SECONDS = 60
    client_browser("priya@example.com")
    client_browser("priya@example.com")  # signing out and straight back in is fine
    browser, sent = Browser(), len(mail.outbox)
    with commit():
        browser.post("/portal/login/", {"email": "priya@example.com"})
        browser.post("/portal/login/", {"email": "priya@example.com"})
    assert len(mail.outbox) == sent + 1, "a second code while one is waiting is refused"


def test_unknown_email_gets_the_same_page_and_no_email(matter, commit):
    replies = []
    for address in ("priya@example.com", "stranger@example.com"):
        browser = Browser()
        with commit():
            browser.post("/portal/login/", {"email": address})
        replies.append(browser.get("/portal/code/").status_code)
    assert replies == [200, 200]
    assert not [m for m in mail.outbox if "stranger@example.com" in m.to]


def test_code_belongs_to_the_browser_that_asked(matter, commit):
    victim, attacker = Browser(), Browser()
    with commit():
        victim.post("/portal/login/", {"email": "priya@example.com"})
    code = last_code("priya@example.com")
    attacker.get("/portal/login/")
    assert attacker.post("/portal/code/", {"code": code}).url == "/portal/login/"


def test_client_cannot_see_another_clients_matter(make_matter, client_browser):
    mine = make_matter("IMM-1")
    theirs = make_matter("IMM-2", email="daniel@example.com", first="Daniel")
    browser = client_browser("priya@example.com")
    assert browser.get(f"/portal/matters/{mine.pk}/documents/").status_code == 200
    other = theirs.documents.first()
    for path in (f"/portal/matters/{theirs.pk}/", f"/portal/matters/{theirs.pk}/documents/{other.pk}/", f"/portal/matters/{theirs.pk}/form/",
                 f"/portal/matters/{mine.pk}/documents/{other.pk}/"):
        assert browser.get(path).status_code == 404, path


def test_client_session_is_never_a_staff_session(matter, client_browser):
    browser = client_browser("priya@example.com")
    assert browser.cookies["cls_portal"]["path"] == "/portal/"
    assert "cls_staff" not in browser.cookies
    # Even a copied cookie value does not authenticate a member of staff.
    browser.cookies["cls_staff"] = browser.cookies["cls_portal"].value
    assert browser.get("/staff/").status_code == 302


def test_closed_matter_disappears_from_the_portal(matter, client_browser, solicitor):
    from clients.services import close_matter

    browser = client_browser("priya@example.com")
    close_matter(matter, solicitor)
    assert browser.get(f"/portal/matters/{matter.pk}/documents/").status_code == 404


def test_changing_the_email_ends_old_access(matter, client_browser, staff_browser, solicitor):
    browser = client_browser("priya@example.com")
    link = make_portal_link(matter).removeprefix("http://testserver")
    staff_browser(solicitor).post(f"/staff/clients/{matter.client_id}/", {
        "form": "details", "first_name": "Priya", "last_name": "Sharma", "email": "new@example.com", "phone": "07700900201", "assigned_to": solicitor.pk})
    assert browser.get(f"/portal/matters/{matter.pk}/documents/").status_code == 404
    assert Browser().get(link).status_code == 410


@pytest.mark.parametrize("path", ["", "reminders/", "naming/", "documents/", "groups/", "routes/", "staff/", "dropbox/", "letters/"])
def test_settings_are_for_administrators(path, assistant, staff_browser):
    assert staff_browser(assistant).get(f"/staff/settings/{path}").status_code == 403


def test_session_has_an_absolute_limit(solicitor, staff_browser, settings):
    browser = staff_browser(solicitor)
    settings.STAFF_MAX_HOURS = 0
    assert browser.get("/staff/").url == "/staff/login/"


def test_staff_set_their_own_password_from_an_invitation(solicitor, staff_browser, commit):
    import re

    from accounts.models import User

    with commit():
        staff_browser(solicitor).post("/staff/settings/staff/new/", {
            "first_name": "Amara", "last_name": "Okafor", "username": "amara", "email": "amara@firm.example", "mobile": "07700 900102",
            "role": "consultant", "is_active": "on", "hourly_rate": "180"})
    amara = User.objects.get(username="amara")
    assert amara.mobile == "+447700900102" and not amara.has_usable_password()
    path = re.search(r"http://testserver(/staff/password/\S+)", mail.outbox[-1].body).group(1)
    reply = Browser().post(path, {"new_password1": "a much longer secret", "new_password2": "a much longer secret"})
    assert reply.status_code == 302
    assert Browser().get(path).status_code == 400, "the link works once"


def test_last_administrator_cannot_be_removed(solicitor, staff_browser):
    reply = staff_browser(solicitor).post(f"/staff/settings/staff/{solicitor.pk}/", {
        "first_name": "Alex", "last_name": "Morgan", "username": "alex", "email": "alex@firm.example", "mobile": "+447700900101",
        "role": "solicitor", "is_active": "on", "hourly_rate": "200"})
    assert b"at least one active administrator" in reply.content
    solicitor.refresh_from_db()
    assert solicitor.is_firm_admin


@pytest.mark.parametrize("typed", ["07700 900123", "+44 7700 900123", "0044 7700900123", "(07700) 900-123"])
def test_uk_mobiles_are_normalised(typed):
    assert normalise_mobile(typed) == "+447700900123"


def test_security_headers(client, db):
    reply = client.get("/portal/login/")
    assert "default-src 'none'" in reply["Content-Security-Policy"]
    assert reply["X-Frame-Options"] == "DENY" and "no-store" in reply["Cache-Control"]


def test_echo_otp_logs_the_code_when_enabled(solicitor, settings, caplog, mailoutbox):
    settings.SMS_BACKEND = "none"
    settings.ECHO_OTP = True
    with caplog.at_level("WARNING", logger="accounts.services"):
        Browser().post("/staff/login/", {"username": "alex", "password": PASSWORD})
    code = re.search(r"\b\d{6}\b", mailoutbox[-1].body).group(0)
    assert f"ECHO_OTP staff sign-in code for alex ({solicitor.email}): {code}" in caplog.text


def test_sign_in_code_by_email_when_sms_is_off(solicitor, settings, mailoutbox):
    settings.SMS_BACKEND = "none"
    solicitor.mobile = ""
    solicitor.save(update_fields=["mobile"])
    browser = Browser()
    reply = browser.post("/staff/login/", {"username": "alex", "password": PASSWORD})
    assert reply.url == "/staff/login/code/"
    assert mailoutbox[-1].to == ["alex@firm.example"] and "sign-in code" in mailoutbox[-1].subject
    assert b"Check your email" in browser.get("/staff/login/code/").content


def test_twilio_request_and_failure(solicitor, settings, monkeypatch):
    import requests

    settings.SMS_BACKEND, settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN, settings.TWILIO_FROM = "twilio", "AC1", "token", "MG123"
    calls, reply = [], requests.Response()
    reply.status_code = 201
    monkeypatch.setattr("notifications.sms.requests.post", lambda url, **kw: calls.append((url, kw)) or reply)
    assert Browser().post("/staff/login/", {"username": "alex", "password": PASSWORD}).url == "/staff/login/code/"
    url, sent = calls[0]
    assert url == "https://api.twilio.com/2010-04-01/Accounts/AC1/Messages.json" and sent["auth"] == ("AC1", "token") and sent["timeout"]
    assert sent["data"]["To"] == "+447700900101" and sent["data"]["MessagingServiceSid"] == "MG123" and "sign-in code" in sent["data"]["Body"]
    from django.core.cache import cache

    cache.clear()
    reply.status_code = 400
    page = Browser().post("/staff/login/", {"username": "alex", "password": PASSWORD})
    assert page.status_code == 200 and b"could not be sent" in page.content
