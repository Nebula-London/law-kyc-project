"""Loads every page with real data, then checks the production safety catch."""
import os
import subprocess
import sys

import pytest
from django.conf import settings as live
from django.core.management import call_command
from django.urls import get_resolver

from clients.models import Client, Matter
from core.models import AuditEvent
from documents.models import DocumentCategory, DocumentGroup, DocumentType, StoredFile, Submission
from intake.models import RouteTemplate
from practice.models import LetterTemplate


@pytest.fixture
def demo(db, commit):
    with commit():
        call_command("seed_reference", verbosity=0)
        call_command("seed_demo", verbosity=0)


def test_every_staff_page_loads(demo, commit):
    from accounts.models import User
    from django.test import Client as Browser

    from .conftest import last_code

    browser = Browser()
    browser.post("/staff/login/", {"username": "alex", "password": "Demo-Passw0rd!"})
    browser.post("/staff/login/code/", {"code": last_code()})
    priya = Matter.objects.get(case_reference="IMM-2026-0101")
    browser.post(f"/staff/matters/{priya.pk}/letters/", {"template": LetterTemplate.objects.first().pk})
    ids = {
        "matter": [m.pk for m in Matter.objects.all()], "client": [Client.objects.first().pk], "submission": [s.pk for s in Submission.objects.all()],
        "file": [StoredFile.objects.exclude(sync="staged").first().pk], "letter": [priya.letters.get().pk], "category_edit": [DocumentCategory.objects.first().pk],
        "type_edit": [DocumentType.objects.first().pk], "group_edit": [DocumentGroup.objects.first().pk], "route_edit": [RouteTemplate.objects.first().pk],
        "staff_edit": [User.objects.first().pk], "letter_template_edit": [LetterTemplate.objects.first().pk],
    }
    post_only = {"logout", "resend", "remind", "matter_settings", "matter_action", "deadline_done", "review_complete", "post_done", "time_delete",
                 "archive", "staff_invite", "dropbox_connect", "dropbox_test", "dropbox_retry"}
    elsewhere = {"login", "code", "forgot", "password_set", "dropbox_return", "portal_link"}
    seen = 0
    for pattern in get_resolver("staff.urls").url_patterns:
        if pattern.name in post_only | elsewhere:
            continue
        route = str(pattern.pattern)
        keys = ids.get(pattern.name, ids["matter"]) if "<" in route else [None]
        for key in keys:
            path = "/staff/" + (route.split("<")[0] + str(key) + route.split(">", 1)[1] if key else route)
            status = browser.get(path).status_code
            matter = Matter.objects.filter(pk=key).first() if key else None
            missing = matter and ((pattern.name == "form" and not hasattr(matter, "questionnaire")) or (pattern.name == "opening" and not hasattr(matter, "opening")))
            assert status == (404 if missing else 200), path
            seen += 1
    assert seen > 50


def test_every_portal_page_loads(demo, client_browser):
    daniel = Matter.objects.get(case_reference="IMM-2026-0102")
    browser = client_browser("daniel.mensah@example.com")
    base = f"/portal/matters/{daniel.pk}/"
    pages = ["documents/", "form/", "form/check/", "letters/"] + [f"documents/{d.pk}/" for d in daniel.documents.all()]
    pages += [f"form/{key}/" for key in ("identity", "uk_status", "addresses", "travel", "family", "finance", "character")]
    for page in pages:
        assert browser.get(base + page).status_code == 200, page
    priya = Matter.objects.get(case_reference="IMM-2026-0101")
    browser = client_browser("priya.sharma@example.com")
    for page in ("documents/", "form/", "form/identity/"):
        assert browser.get(f"/portal/matters/{priya.pk}/{page}").status_code == 200


def test_search_and_filters(demo, client, staff_browser, solicitor_after_demo):
    browser = staff_browser(solicitor_after_demo)
    assert b"Priya Sharma" in browser.get("/staff/?q=priya+imm-2026").content
    page = browser.get("/staff/?q=priya+imm-2026").content
    assert b"Daniel Mensah" not in page and b"4 of 13 documents uploaded, 1 rejected" in page
    assert b"Daniel Mensah" in browser.get("/staff/?state=review").content
    assert b"Priya Sharma" in browser.get("/staff/clients/?q=CL-00001").content


@pytest.fixture
def solicitor_after_demo(demo):
    from accounts.models import User

    user = User.objects.get(username="alex")
    user.set_password("correct horse battery")
    user.save()
    return user


def test_new_client_from_start_to_invitation(solicitor, staff_browser, commit):
    from django.core import mail

    browser = staff_browser(solicitor)
    group = DocumentGroup.objects.get(name="Immigration - Spouse Visa")
    details = {"c-first_name": "Ana", "c-last_name": "Silva", "c-email": "Ana@Example.com ", "c-phone": "07700 900555",
               "m-case_reference": "IMM-77", "m-group": group.pk, "m-responsible": solicitor.pk}
    with commit():
        reply = browser.post("/staff/clients/new/", details)
    matter = Matter.objects.get(case_reference="IMM-77")
    assert reply.url == f"/staff/matters/{matter.pk}/requirements/" and matter.client.email == "ana@example.com"
    assert matter.documents.count() == 13 and matter.status == "draft"
    keep = matter.documents.get(name="Marriage Certificate").document_type
    p60 = DocumentType.objects.get(name="P60")
    with commit():
        reply = browser.post(reply.url, {
            "doc": [keep.pk, p60.pk], f"mandatory-{p60.pk}": "1", f"guidance-{p60.pk}": "The 2026 one", f"guidance-{keep.pk}": "Full copy",
            "extra-name": ["Letter from Nan"], "extra-category": [keep.category_id], "extra-guidance": ["Signed"], "extra-mandatory": ["0"],
            "route": group.route_id, "section": ["identity", "family.kids"]})
    assert reply.url.endswith("/invite/")
    assert {(d.name, d.is_mandatory) for d in matter.documents.all()} == {("Marriage Certificate", False), ("P60", True), ("Letter from Nan", False)}
    assert Matter.objects.get(pk=matter.pk).questionnaire.sections == ["identity", "family.kids"]
    before = len(mail.outbox)
    preview = browser.get(f"/staff/matters/{matter.pk}/invite/preview/").content.decode()
    assert "Letter from Nan" in preview and "/portal/open/" not in preview and len(mail.outbox) == before
    with commit():
        browser.post(reply.url)
    assert mail.outbox[-1].to == ["ana@example.com"] and "The 2026 one" not in mail.outbox[-1].subject
    # The same address again asks before creating a second client.
    details["m-case_reference"] = "IMM-78"
    assert b"already use" in browser.post("/staff/clients/new/", details).content
    assert Client.objects.count() == 1


def test_every_download_is_recorded(demo, staff_browser, solicitor_after_demo):
    stored = StoredFile.objects.exclude(sync="staged").first()
    staff_browser(solicitor_after_demo).get(f"/staff/files/{stored.pk}/?download=1")
    assert AuditEvent.objects.filter(action="files.downloaded").count() == 1


GOOD = {
    "APP_ENV": "production", "SECRET_KEY": "k" * 50, "FIELD_ENCRYPTION_KEYS": "e" * 40, "POSTGRES_PASSWORD": "p", "SITE_URL": "https://portal.example",
    "SMS_BACKEND": "none", "EMAIL_HOST": "smtp.example", "CLOUD_BACKEND": "local",
}


@pytest.mark.parametrize("change, message", [
    ({}, ""), ({"SECRET_KEY": ""}, "SECRET_KEY"), ({"FIELD_ENCRYPTION_KEYS": "short"}, "FIELD_ENCRYPTION_KEYS"), ({"SITE_URL": "http://portal.example"}, "https"),
    ({"SMS_BACKEND": "email"}, "twilio"), ({"SMS_BACKEND": "twilio"}, "TWILIO_ACCOUNT_SID"), ({"EMAIL_HOST": ""}, "EMAIL_HOST"),
    ({"CLOUD_BACKEND": "dropbox"}, "DROPBOX_APP_KEY"), ({"POSTGRES_PASSWORD": ""}, "POSTGRES_PASSWORD"),
    ({"DEBUG": "1"}, "DEBUG"),
    ({"SMS_BACKEND": "twilio", "TWILIO_ACCOUNT_SID": "a", "TWILIO_AUTH_TOKEN": "b", "TWILIO_FROM": "+441",
      "CLOUD_BACKEND": "dropbox", "DROPBOX_APP_KEY": "a", "DROPBOX_APP_SECRET": "b"}, "")])
def test_production_refuses_unsafe_settings(change, message):
    env = {"PATH": os.environ["PATH"], **GOOD, **change}
    run = subprocess.run([sys.executable, "-c", "import config.settings"], env=env, cwd=live.BASE_DIR, capture_output=True, text=True, check=False)
    assert (run.returncode == 0) == (message == ""), run.stderr[-500:]
    assert message in run.stderr
