"""Administrators see every client. Solicitors and Consultants see only their own."""
from datetime import timedelta

import pytest
from django.core import mail
from django.urls import get_resolver
from django.utils import timezone

from clients.models import Client, Matter
from clients.services import assign_client
from core.models import AuditEvent
from documents import services as documents
from practice.models import Communication, Deadline, FileReview, Letter, MatterOpening, PostItem, TimeEntry

from .conftest import jpeg, pdf, staff_member, submit


@pytest.fixture
def world(make_matter, solicitor, commit):
    """Anna and Ben are solicitors. Everything here belongs to Anna's client, Priya."""
    anna, ben = staff_member("anna"), staff_member("ben", "consultant")
    matter = make_matter("ANNA-1", owner=anna)
    document = matter.documents.first()
    with commit():
        documents.stage_file(document, jpeg(), "x.jpg")
        submission = submit(document)
        letter_file, post_file, form_file = (documents.store_generated_pdf(matter, pdf(), matter.folder, f"{n}.pdf") for n in "abc")
    today = timezone.localdate()
    ids = {
        "matter": matter.pk, "client": matter.client_id, "submission": submission.pk, "file": submission.files.get().pk,
        "letter": Letter.objects.create(matter=matter, title="Terms", body="Hello", status="sent", file=letter_file).pk,
        "deadline_done": Deadline.objects.create(matter=matter, kind="appeal", description="Priya appeal", date=today + timedelta(days=3)).pk,
        "review_complete": FileReview.objects.create(matter=matter, due_on=today - timedelta(days=1)).pk,
        "post_done": PostItem.objects.create(matter=matter, title="Priya letter", file=post_file).pk,
        "time_delete": TimeEntry.objects.create(matter=matter, user=anna, minutes=6, narrative="Priya call").pk,
    }
    MatterOpening.objects.create(matter=matter, file=form_file)
    return {"anna": anna, "ben": ben, "matter": matter, "ids": ids}


def client_urls(ids):
    """Every staff address that takes the id of something belonging to a client."""
    for pattern in get_resolver("staff.urls").url_patterns:
        route = str(pattern.pattern)
        if "<uuid:pk>" not in route:
            continue
        path = "/staff/" + route.replace("<uuid:pk>", str(ids.get(pattern.name, ids["matter"])))
        if "<slug:action>" in path:
            for action in ("archive", "reopen", "cancel-links", "send-results"):
                yield pattern.name, path.replace("<slug:action>", action)
        else:
            yield pattern.name, path


def test_every_client_page_is_closed_to_other_solicitors(world, staff_browser):
    """Walks all addresses, so a page added later is covered without anyone remembering to."""
    ben, anna = staff_browser(world["ben"]), staff_browser(world["anna"])
    seen = 0
    for name, path in client_urls(world["ids"]):
        assert ben.get(path).status_code in (404, 405), f"{name} can be read"
        assert ben.post(path, {}).status_code in (404, 405), f"{name} can be changed"
        if name not in ("archive_download", "file"):
            assert anna.get(path).status_code in (200, 405), f"{name} should open for the owner"
        seen += 1
    assert seen > 25
    assert Matter.objects.get().status == "open" and not Deadline.objects.get().done_at and TimeEntry.objects.exists()


def test_nothing_about_the_client_shows_in_lists_search_or_counts(world, staff_browser):
    ben, anna = staff_browser(world["ben"]), staff_browser(world["anna"])
    pages = ["", "?q=priya", "?q=ANNA-1", "?state=review", "review/", "clients/", "clients/?q=priya", "clients/?q=CL-00001", "compliance/", "unfiled/", "time/"]
    for page in pages:
        text = ben.get(f"/staff/{page}").content.decode()
        for clue in ("Sharma", "ANNA-1<", "ANNA-1 ", "priya@example.com", "Priya appeal", 'class="count"'):
            assert clue not in text, (page, clue)
    assert "Priya Sharma" in anna.get("/staff/").content.decode() and 'class="count"' in anna.get("/staff/").content.decode()


def test_administrator_sees_and_manages_everything(world, staff_browser, solicitor):
    admin = staff_browser(solicitor)
    page = admin.get("/staff/").content.decode()
    assert "Priya Sharma" in page and "Assigned to anna" in page
    assert "Priya Sharma" in admin.get("/staff/?q=anna").content.decode(), "clients can be found by solicitor"
    for name, path in client_urls(world["ids"]):
        assert admin.get(path).status_code in ((200, 404, 405) if name in ("archive_download", "file") else (200, 405)), path


def test_new_client_is_linked_to_whoever_creates_it(world, staff_browser, commit):
    from documents.models import DocumentGroup

    details = {
        "c-first_name": "Omar", "c-last_name": "Aziz", "c-email": "omar@example.com", "c-phone": "07700 900333", "m-case_reference": "BEN-1",
        "m-group": DocumentGroup.objects.first().pk, "c-assigned_to": world["anna"].pk}  # tries to hand it to someone else
    browser = staff_browser(world["ben"])
    assert "Assigned to" not in browser.get("/staff/clients/new/").content.decode()
    with commit():
        browser.post("/staff/clients/new/", details)
    client = Client.objects.get(first_name="Omar")
    assert client.assigned_to == client.created_by == world["ben"] == client.matters.get().responsible
    page = browser.get(f"/staff/clients/{client.pk}/").content.decode()
    assert "Assigned to <strong>ben</strong>" in page and "Created by ben" in page
    browser.post(f"/staff/clients/{client.pk}/", {"form": "details", "first_name": "Omar", "last_name": "Aziz", "email": "omar@example.com",
                                                  "phone": "07700 900333", "assigned_to": world["anna"].pk})
    client.refresh_from_db()
    assert client.assigned_to == world["ben"], "only an administrator can move a client"
    assert staff_browser(world["anna"]).get(f"/staff/clients/{client.pk}/").status_code == 404


def test_administrator_moves_a_client(world, staff_browser, solicitor, commit):
    client, matter = world["matter"].client, world["matter"]
    anna, ben = staff_browser(world["anna"]), staff_browser(world["ben"])
    staff_browser(solicitor).post(f"/staff/clients/{client.pk}/", {
        "form": "details", "first_name": "Priya", "last_name": "Sharma", "email": client.email, "phone": client.phone, "assigned_to": world["ben"].pk})
    assert anna.get(f"/staff/matters/{matter.pk}/").status_code == 404 and ben.get(f"/staff/matters/{matter.pk}/").status_code == 200
    assert AuditEvent.objects.filter(action="client.assigned", summary__contains="from anna to ben", user=solicitor).exists()
    before = len(mail.outbox)
    with commit():
        documents.stage_file(matter.documents.last(), jpeg(seed=5), "y.jpg")
        submit(matter.documents.last())
    assert {m.to[0] for m in mail.outbox[before:]} == {"ben@firm.example"}, "alerts follow the client"


def test_alerts_reach_an_administrator_when_the_solicitor_has_left(world, commit):
    world["anna"].is_active = False
    world["anna"].save()
    before = len(mail.outbox)
    with commit():
        documents.stage_file(world["matter"].documents.last(), jpeg(seed=5), "y.jpg")
        submit(world["matter"].documents.last())
    assert {m.to[0] for m in mail.outbox[before:]} == {"alex@firm.example"}


def test_solicitor_has_the_same_powers_over_their_own_client(world, staff_browser, commit):
    anna = staff_browser(world["anna"])
    with commit():
        anna.post(f"/staff/matters/{world['matter'].pk}/close/", {"files": "purge", "confirm": "ANNA-1"})
    assert Matter.objects.get().status == "closed" and Matter.objects.get().archive.state == "purged"
    assert anna.get("/staff/settings/").status_code == 403, "but not over the firm's settings"


def test_legal_assistants_have_no_client_access_for_now(world, assistant, staff_browser):
    assign_client(world["matter"].client, assistant, world["anna"])  # even if one is assigned by mistake
    browser = staff_browser(assistant)
    assert "cannot see clients at the moment" in browser.get("/staff/").content.decode()
    assert browser.get(f"/staff/matters/{world['matter'].pk}/").status_code == 404
    assert browser.get("/staff/clients/new/").status_code == 403 and browser.post("/staff/clients/new/", {}).status_code == 403


def test_a_shared_email_address_does_not_reveal_the_other_client(world, staff_browser, commit):
    from documents.models import DocumentGroup

    details = {"c-first_name": "Raj", "c-last_name": "Sharma-Lee", "c-email": "priya@example.com", "c-phone": "07700 900333",
               "m-case_reference": "BEN-1", "m-group": DocumentGroup.objects.first().pk}
    ben = staff_browser(world["ben"])
    page = ben.post("/staff/clients/new/", details).content.decode()
    assert "not assigned to you" in page and "Priya" not in page and "CL-00001" not in page and Client.objects.count() == 1
    with commit():
        ben.post("/staff/clients/new/", {**details, "separate": "1"})
    assert Client.objects.count() == 2


def test_unfiled_email_is_shown_only_when_it_is_certainly_yours(world, make_matter, staff_browser, solicitor):
    make_matter("ANNA-2", owner=world["anna"])  # two matters with one address, so nothing is filed automatically
    make_matter("BEN-1", owner=world["ben"], email="shared@example.com", first="Omar")
    make_matter("ANNA-3", owner=world["anna"], email="shared@example.com", first="Omar")
    for sender in ("priya@example.com", "shared@example.com", "stranger@example.com"):
        Communication.objects.create(kind="email_in", subject=f"From {sender}", sender=sender)
    shown = {name: [s for s in ("priya", "shared", "stranger") if f"From {s}@" in staff_browser(user).get("/staff/unfiled/").content.decode()]
             for name, user in (("anna", world["anna"]), ("ben", world["ben"]), ("admin", solicitor))}
    assert shown == {"anna": ["priya"], "ben": [], "admin": ["priya", "shared", "stranger"]}
