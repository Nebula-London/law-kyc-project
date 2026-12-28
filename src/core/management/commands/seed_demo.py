"""Fictional staff, clients and documents, so every screen has something to show."""
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from accounts.models import User
from clients import services as matters
from clients.models import Client, Matter
from core.models import FirmSettings
from documents import services as documents
from documents.models import DocumentGroup
from intake import services as intake
from intake.residence import years_before

PASSWORD = "Demo-Passw0rd!"

STAFF = [
    ("alex", "Alex", "Morgan", User.Role.SOLICITOR, True, "+447700900101", "240.00"),
    ("consultant", "Amara", "Okafor", User.Role.CONSULTANT, False, "+447700900102", "180.00"),
    ("assistant", "Tom", "Bennett", User.Role.LEGAL_ASSISTANT, False, "+447700900103", "95.00"),
]


def sample_document(title, person, lines):
    """A readable page image, clearly marked as a specimen."""
    image = Image.new("RGB", (1240, 1754), "#fdfdfb")
    draw = ImageDraw.Draw(image)
    big, medium, small = (ImageFont.load_default(size) for size in (54, 32, 26))
    draw.rectangle((60, 60, 1180, 1694), outline="#1b365d", width=4)
    draw.text((110, 120), title, font=big, fill="#1b365d")
    draw.text((110, 210), "SPECIMEN - DEMO DATA ONLY", font=medium, fill="#b3261e")
    draw.text((110, 300), person, font=medium, fill="#17212e")
    for index, line in enumerate(lines):
        draw.text((110, 390 + index * 48), line, font=small, fill="#17212e")
    out = BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def spouse_answers(today):
    """A complete spouse form whose dates move with today's date."""
    ago = lambda days: (today - timedelta(days=days)).isoformat()  # noqa: E731
    start = years_before(today, 6).isoformat()
    return {
        "full_name": "Priya Anjali Sharma", "other_names": "no", "dob": "1994-08-17", "sex": "Female", "birth_place": "Pune",
        "birth_country": "India", "nationality": "India", "other_nationality": "no", "passport_number": "Z0000000",
        "passport_authority": "Pune", "passport_issued": ago(1500), "passport_expires": (today + timedelta(days=2100)).isoformat(),
        "has_ni": "yes", "ni_number": "AB123456C", "contact_email": "priya.sharma@example.com", "contact_phone": "07700 900201",
        "needs_interpreter": "no", "in_uk": "yes", "current_visa": "Student", "visa_granted": ago(700),
        "visa_expires": (today + timedelta(days=75)).isoformat(), "first_arrived": ago(1200), "english_proof": "Degree taught in English",
        "refused": "no", "overstayed": "no", "banned": "no",
        "addresses": [
            {"line": "Flat 4, 18 Sample Street", "town": "Harrow", "postcode": "HA1 0AA", "country": "United Kingdom", "from": ago(600), "to": "", "tenancy": "Private rent"},
            {"line": "Room 12, Example Hall", "town": "London", "postcode": "E1 0AA", "country": "United Kingdom", "from": ago(1200), "to": ago(600), "tenancy": "Student accommodation"},
            {"line": "22 Specimen Road", "town": "Pune", "postcode": "411001", "country": "India", "from": start, "to": ago(1200), "tenancy": "With family or friends"},
        ],
        "travelled": "yes", "trips": [
            {"country": "India", "from": ago(400), "to": ago(372), "purpose": "Visiting family"},
            {"country": "France", "from": ago(150), "to": ago(146), "purpose": "Holiday"},
        ],
        "relationship": "Married", "partner_name": "James Carter", "partner_dob": "1991-02-03", "partner_nationality": "United Kingdom",
        "partner_status": "British citizen", "met_date": ago(1000), "met_place": "London", "relationship_began": ago(950),
        "marriage_date": ago(200), "marriage_place": "Harrow Register Office, Harrow, United Kingdom", "related": "no",
        "lived_together": "yes", "together_from": ago(600), "together_proof": ["Joint tenancy or mortgage", "Council tax bill"],
        "married_before": "no", "parents": [
            {"name": "Anjali Sharma", "dob": "1966-05-01", "nationality": "India", "birth_place": "Nashik"},
            {"name": "Vikram Sharma", "dob": "1963-11-20", "nationality": "India", "birth_place": "Pune"},
        ],
        "employment": "Employed", "employer": "Example Analytics Ltd", "job_title": "Data analyst", "soc_code": "3544", "job_started": ago(420),
        "salary": "31500", "partner_works": "yes", "partner_employer": "Sample Engineering plc", "partner_job_started": ago(1500),
        "partner_salary": "42000", "has_savings": "no", "public_funds": "no", "home_type": "Private rent", "home_bedrooms": "2", "home_people": "2",
        "convicted": "no", "cautioned": "no", "driving": "yes",
        "driving_offences": [{"offence": "Speeding, 36 in a 30 zone", "date": ago(500), "penalty": "Speed awareness course", "paid": "Yes"}],
        "pending_case": "no", "ccj": "no", "nhs_debt": "no", "tax_debt": "no", "war_crimes": "no", "terrorism": "no", "extremism": "no",
        "security_service": "no", "false_information": "no", "character_other": "",
    }


class Command(BaseCommand):
    help = "Adds fictional demo data. Refuses to run in production."

    def handle(self, *args, **options):
        if settings.IS_PRODUCTION:
            raise CommandError("Demo data must never be loaded in production.")
        if Client.objects.exists() or User.objects.filter(username="alex").exists():
            return
        firm = FirmSettings.load()
        firm.firm_address, firm.firm_phone = "1 Example Street\nLondon", "020 7946 0000"
        # Review results go out at once in the demo. New installations wait 5 minutes, to allow for slips.
        firm.review_notice_minutes = 0
        firm.save()
        for username, first, last, role, is_admin, mobile, rate in STAFF:
            User.objects.create_user(
                username=username, password=PASSWORD, first_name=first, last_name=last, role=role, is_firm_admin=is_admin,
                mobile=mobile, email=f"{username}@examplelegal.example", hourly_rate=Decimal(rate),
            )
        alex = User.objects.get(username="alex")
        today = timezone.localdate()

        priya = self.matter(alex, "Priya", "Sharma", "priya.sharma@example.com", "07700 900201", "IMM-2026-0101", "Immigration - Spouse Visa")
        # Five documents submitted together, three of them reviewed so far.
        for name, pages in (("Passport - Main Applicant", 1), ("Marriage Certificate", 1), ("Proof of Address - Document 1", 2),
                            ("6 Months Payslips", 3), ("Employer Letter", 1)):
            self.save_files(priya, name, pages)
        sent = {s.document.name: s for s in documents.submit_all(priya, priya.client.email)}
        documents.review(sent["Passport - Main Applicant"], alex, True)
        documents.review(sent["Marriage Certificate"], alex, True)
        documents.review(sent["Proof of Address - Document 1"], alex, False, "Page 2 is blurry")
        form = priya.questionnaire
        intake.save_answers(form, spouse_answers(today))
        intake.submit(form, "Priya Anjali Sharma", priya.client.email)

        daniel = self.matter(alex, "Daniel", "Mensah", "daniel.mensah@example.com", "07700 900202", "IMM-2026-0102", "Immigration - ILR / Settlement")
        intake.save_answers(daniel.questionnaire, {
            "full_name": "Daniel Kwame Mensah", "other_names": "no", "dob": "1988-03-09", "sex": "Male", "birth_place": "Accra", "birth_country": "Ghana",
            "nationality": "Ghana", "other_nationality": "no", "travelled": "yes",
            "trips": [
                {"country": "Ghana", "from": (today - timedelta(days=500)).isoformat(), "to": (today - timedelta(days=380)).isoformat(), "purpose": "Bereavement"},
                {"country": "Ghana", "from": (today - timedelta(days=330)).isoformat(), "to": (today - timedelta(days=250)).isoformat(), "purpose": "Visiting family"},
            ]})
        self.save_files(daniel, "Passport - Main Applicant")
        documents.submit_all(daniel, daniel.client.email)
        self.save_files(daniel, "Proof of Address - Document 1")  # saved for later, not submitted
        Matter.objects.filter(pk=daniel.pk).update(due_on=today - timedelta(days=3), invited_at=timezone.now() - timedelta(days=7))

        # Created by the consultant, so only she and the administrator can see this client.
        amara = User.objects.get(username="consultant")
        self.matter(amara, "Sofia", "Rossi", "sofia.rossi@example.com", "07700 900203", "FAM-2026-0031", "Family - Matrimonial / Divorce")
        self.matter(alex, "Wei", "Chen", "wei.chen@example.com", "07700 900204", "IMM-2026-0103", "Immigration - Skilled Worker", invite=False)
        self.stdout.write(f"Demo data created. Staff sign-in: alex / {PASSWORD}")

    def matter(self, user, first, last, email, phone, reference, group_name, invite=True):
        group = DocumentGroup.objects.get(name=group_name)
        client = matters.register_client(first_name=first, last_name=last, email=email, phone=phone, user=user)
        matter = matters.open_matter(client=client, case_reference=reference, title=group.name, user=user)
        documents.set_requirements(matter, {
            i.document_type: {"mandatory": i.is_mandatory, "guidance": i.document_type.guidance} for i in group.items.select_related("document_type__category")})
        if group.route:
            intake.configure(matter, group.route, group.route.sections)
        matter = Matter.objects.get(pk=matter.pk)
        if invite:
            matters.send_invitation(matter, user)
        return matter

    def save_files(self, matter, name, pages=1):
        document = matter.documents.get(name=name)
        for page in range(1, pages + 1):
            picture = sample_document(name, matter.client.full_name, [f"Page {page} of {pages}", f"Reference {matter.case_reference}", "", *[
                f"Line {n}: example text for the review screen" for n in range(1, 18)]])
            documents.stage_file(document, picture, f"IMG_{1000 + page}.jpg")
