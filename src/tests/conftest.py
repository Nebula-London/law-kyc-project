import re
from io import BytesIO

import pikepdf
import pytest
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client as Browser
from PIL import Image, ImageDraw

from accounts.models import User
from clients import services as matters
from clients.models import Matter
from core.models import FirmSettings
from documents import services as documents
from documents.models import DocumentGroup
from intake import services as intake


@pytest.fixture(autouse=True)
def isolated(settings, tmp_path):
    settings.DATA_DIR = tmp_path
    settings.OPTIONAL_MODULES = {3, 4, 5}
    settings.CLOUD_BACKEND = "local"
    settings.SMS_BACKEND = "email"
    settings.OTP_RESEND_SECONDS = 1
    settings.SITE_URL = "http://testserver"
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def reference(db):
    call_command("seed_reference", verbosity=0)
    firm = FirmSettings.load()
    firm.review_notice_minutes = 0
    firm.save()
    return firm


@pytest.fixture
def solicitor(reference):
    return User.objects.create_user(
        "alex", "alex@firm.example", "correct horse battery", first_name="Alex", last_name="Morgan",
        role="solicitor", is_firm_admin=True, mobile="+447700900101", hourly_rate=200)


@pytest.fixture
def assistant(reference):
    return User.objects.create_user(
        "tom", "tom@firm.example", "correct horse battery", first_name="Tom", last_name="Bennett", mobile="+447700900103")


def staff_member(username, role="solicitor", **extra):
    number = 200 + User.objects.count()
    return User.objects.create_user(
        username, f"{username}@firm.example", "correct horse battery", first_name=username.title(), last_name="Example", role=role,
        mobile=f"+447700900{number}", **extra)


@pytest.fixture
def make_matter(solicitor, django_capture_on_commit_callbacks):
    def build(reference_number="IMM-1", group="Immigration - Spouse Visa", email="priya@example.com", first="Priya", invite=True, owner=None):
        with django_capture_on_commit_callbacks(execute=True):
            source = DocumentGroup.objects.get(name=group)
            client = matters.register_client(first_name=first, last_name="Sharma", email=email, phone="07700900201", user=owner or solicitor)
            matter = matters.open_matter(client=client, case_reference=reference_number, title=group, user=owner or solicitor)
            documents.set_requirements(matter, {
                i.document_type: {"mandatory": i.is_mandatory, "guidance": i.document_type.guidance} for i in source.items.all()})
            if source.route:
                intake.configure(matter, source.route, source.route.sections)
            matter = Matter.objects.get(pk=matter.pk)
            if invite:
                matters.send_invitation(matter, solicitor)
        return matter
    return build


@pytest.fixture
def matter(make_matter):
    return make_matter()


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """Runs a block, then the work it queued for after commit."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


def jpeg(size=(900, 1200), seed=0, **save):
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for n in range(20):
        draw.text((40, 40 + n * 50), f"Specimen {seed} line {n}", fill="black")
    out = BytesIO()
    image.save(out, "JPEG", **save)
    return out.getvalue()


def pdf(pages=1, prepare=None, **save):
    document = pikepdf.new()
    for _ in range(pages):
        document.add_blank_page(page_size=(595, 842))
    if prepare:
        prepare(document)
    out = BytesIO()
    document.save(out, **save)
    return out.getvalue()


def submit(document, email="priya@example.com"):
    """Submits everything saved on the case and returns this document's part of it."""
    from documents.services import submit_all

    return next(s for s in submit_all(document.matter, email) if s.document_id == document.pk)


def last_code(to=None):
    for message in reversed(mail.outbox):
        if to is None or to in message.to:
            if found := re.search(r"\b(\d{6})\b", message.body):
                return found.group(1)
    raise AssertionError("No code was sent")


@pytest.fixture
def staff_browser(commit):
    def sign_in(user):
        browser = Browser()
        reply = browser.post("/staff/login/", {"username": user.username, "password": "correct horse battery"})
        assert reply.status_code == 302, reply.content.decode()
        reply = browser.post("/staff/login/code/", {"code": last_code(f"{user.mobile.lstrip('+')}@sms.demo.example")})
        assert reply.status_code == 302
        return browser
    return sign_in


@pytest.fixture
def client_browser(commit):
    def sign_in(email):
        browser = Browser()
        with commit():
            reply = browser.post("/portal/login/", {"email": email})
        assert reply.status_code == 302
        reply = browser.post("/portal/code/", {"code": last_code(email)})
        assert reply.status_code == 302, reply.content.decode()
        return browser
    return sign_in
