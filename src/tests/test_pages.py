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
                 "archive", "staff_invite", "dropbox_connect", "dropbox_test", "dropbox_retry", "delete", "archive_download"}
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
    assert b"Daniel Mensah" not in page and b"4 of 14 documents uploaded" in page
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
               "c-assigned_to": solicitor.pk, "m-case_reference": "IMM-77", "m-group": group.pk}
    with commit():
        reply = browser.post("/staff/clients/new/", details)
    matter = Matter.objects.get(case_reference="IMM-77")
    assert reply.url == f"/staff/matters/{matter.pk}/requirements/" and matter.client.email == "ana@example.com"
    assert matter.documents.count() == 14 and matter.status == "draft"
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


def test_status_column_links_to_the_documents_behind_it(demo, staff_browser, solicitor_after_demo):
    browser = staff_browser(solicitor_after_demo)
    priya = Matter.objects.get(case_reference="IMM-2026-0101")
    page = browser.get("/staff/").content.decode()
    assert "class=\"strip\"" not in page and "class=\"cell" not in page, "the little boxes are gone"
    expected = {
        "under_review": {"6 Months Payslips", "Employer Letter"}, "rejected": {"Proof of Address - Document 1"},
        "approved": {"Passport - Main Applicant", "Marriage Certificate"},
    }
    every = set(priya.documents.values_list("name", flat=True))
    for status, names in expected.items():
        url = f"/staff/matters/{priya.pk}/?status={status}"
        assert f'<i class="dot {status}"></i><a href="{url}">' in page, "each status has its own coloured circle"
        listed = browser.get(url).content.decode()
        titles = {n for n in every if f'<span class="title">{n.replace(chr(39), "&#x27;")}</span>' in listed}
        assert titles == names, status
    assert "Not uploaded" not in page and "status=pending" not in page, "left out of the list"
    assert browser.get(f"/staff/matters/{priya.pk}/?status=nonsense").status_code == 200


def test_every_document_list_can_be_changed_in_settings(matter, solicitor, staff_browser):
    browser = staff_browser(solicitor)
    ilr = DocumentGroup.objects.get(name="Immigration - ILR / Settlement")
    browser.post("/staff/settings/documents/category/new/", {"name": "Health", "description": "Medical papers", "position": 20})
    health = DocumentCategory.objects.get(name="Health")
    browser.post("/staff/settings/documents/type/new/", {
        "category": health.pk, "name": "TB Test", "short_name": "TB-Test", "is_mandatory": "on", "guidance": "The certificate", "position": 0, "groups": [ilr.pk]})
    test = DocumentType.objects.get(name="TB Test")
    assert ilr.items.get(document_type=test).is_mandatory
    browser.post(f"/staff/settings/documents/type/{test.pk}/", {
        "category": health.pk, "name": "TB Certificate", "short_name": "TB", "guidance": "New words", "position": 0, "groups": []})
    test.refresh_from_db()
    assert test.name == "TB Certificate" and not ilr.items.filter(document_type=test).exists()
    # Unused entries can be deleted. Ones a case has used cannot.
    browser.post(f"/staff/settings/delete/type/{test.pk}/")
    browser.post(f"/staff/settings/delete/category/{health.pk}/")
    used = DocumentType.objects.get(name="Passport - Main Applicant")
    reply = browser.post(f"/staff/settings/delete/type/{used.pk}/", follow=True)
    assert not DocumentCategory.objects.filter(name="Health").exists() and DocumentType.objects.filter(pk=used.pk).exists()
    assert b"cases have already used it" in reply.content
    # Starting the server again does not bring anything back or undo the edits.
    count = DocumentType.objects.count()
    call_command("seed_reference", verbosity=0)
    assert DocumentType.objects.count() == count


def test_starting_lists_match_the_requested_changes(reference):
    names = {c.name: [t.name for t in c.types.all()] for c in DocumentCategory.objects.all()}
    assert "Child's Passport" in names["Proof of Identity"] and "Certificates" in names and "Qualifications and English" not in names
    assert names["Proof of Address"] == ["Proof of Address - Document 1", "Proof of Address - Document 2"]
    assert all("Council tax bill" in t.guidance for t in DocumentType.objects.filter(category__name="Proof of Address"))
    for group in ("Immigration - ILR / Settlement", "Immigration - British Citizenship"):
        assert DocumentGroup.objects.get(name=group).items.filter(document_type__name="Child's Passport").exists()


def test_edit_screens_open_with_the_current_values(solicitor, staff_browser):
    """Saving straight away must change nothing, so every box has to start with what is stored."""
    browser = staff_browser(solicitor)
    pages = [(DocumentType, "documents/type"), (DocumentCategory, "documents/category"), (DocumentGroup, "groups")]
    for model, path in pages:
        for row in model.objects.all():
            url = f"/staff/settings/{path}/{row.pk}/"
            form = browser.get(url).context["form"]
            data = {}
            for bound in form:
                value = bound.value()
                if value is not None and value is not False and value != "":
                    data[bound.name] = "on" if value is True else value
            if model is DocumentGroup:
                data["doc"] = list(row.types.values_list("pk", flat=True))
                data |= {f"mandatory-{i.document_type_id}": "1" for i in row.items.filter(is_mandatory=True)}
            before = model.objects.filter(pk=row.pk).values().get(), sorted(row.items.values_list("document_type", "is_mandatory")) if model is DocumentGroup else None
            assert browser.post(url, data).status_code == 302, (row, "could not be saved as it stood")
            after = model.objects.filter(pk=row.pk).values().get(), sorted(row.items.values_list("document_type", "is_mandatory")) if model is DocumentGroup else None
            assert before == after, row
