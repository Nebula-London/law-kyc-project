"""Starting categories, document types, groups, visa routes and letters.

Runs on every start but only fills empty tables, so it never undoes changes made
in Settings. Once the portal is in use, change the lists in Settings, not here:
edits to this file only reach new installations.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import FirmSettings
from documents.models import DocumentCategory, DocumentGroup, DocumentGroupItem, DocumentType
from intake.models import RouteTemplate
from practice.models import LetterTemplate

ALL = ["identity", "uk_status", "addresses", "travel", "family.partner", "family.kids", "finance", "character"]

ROUTES = [
    # key, name, sections off by default, settings
    ("spouse", "Spouse / Partner Visa", ["family.kids"], {}),
    ("skilled_worker", "Skilled Worker", ["family.kids"], {"rolling_limit": 180}),
    ("ilr", "ILR / Settlement", ["family.kids"], {"rolling_limit": 180}),
    ("citizenship", "British Citizenship", ["family.kids"], {"total_limit": 450, "final_year_limit": 90}),
    ("citizenship-spouse", "British Citizenship (spouse of a British citizen)", ["family.kids"],
     {"travel_years": 3, "total_limit": 270, "final_year_limit": 90}),
    ("student", "Student / Graduate", ["family.partner", "family.kids"], {}),
    ("visitor", "Visitor", ["family.kids", "character"], {"travel_years": 10}),
]

ACCEPTED_ADDRESS = """- Council tax bill for this year
- Gas, electricity, water, landline or broadband bill from the last 3 months
- Bank or building society statement from the last 3 months
- Letter from HMRC, DWP, the NHS or your GP from the last 3 months
- Signed tenancy agreement, or latest mortgage statement
Mobile phone bills are not accepted."""

CATEGORIES = [
    ("Proof of Identity", "Passports and other documents that show who you are.", [
        ("Passport - Main Applicant", "Passport-Main-Applicant", True, "Photograph the photo page and every page with a stamp or visa. All four corners must be visible."),
        ("Passport - Partner", "Passport-Partner", True, "The photo page of your partner's current passport."),
        ("Previous Passports", "Previous-Passports", False, "Any expired passports covering the last 10 years. Include pages with stamps or visas."),
        ("Child's Passport", "Child-Passport", False, "The photo page for each child."),
        ("Birth Certificate", "Birth-Certificate", False, "The full version showing your parents' names. Add a certified translation if it is not in English or Welsh."),
        ("Name Change Document", "Name-Change", False, "Deed poll, marriage certificate or other proof if you have used another name."),
    ]),
    ("Proof of Address",
     "Two documents from different organisations, each showing your name and current address. For example: council tax bill, "
     "utility bill, bank statement, NHS or government letter, tenancy agreement or mortgage statement.", [
        ("Proof of Address - Document 1", "Proof-of-Address-1", True,
         "Send one of these. It must show your full name and current address.\n" + ACCEPTED_ADDRESS),
        ("Proof of Address - Document 2", "Proof-of-Address-2", True,
         "Send a second document from this list, from a different organisation to document 1.\n" + ACCEPTED_ADDRESS),
    ]),
    ("Financial Records", "Payslips, bank statements and tax papers.", [
        ("6 Months Bank Statements", "Bank-Statements-6-Months", True, "Every page for the last 6 full months. Salary payments must be visible. If the PDF has a password, save an unlocked copy first."),
        ("6 Months Payslips", "Payslips-6-Months", True, "One for each of the last 6 months. They should match your bank statements."),
        ("P60", "P60", False, "Your most recent P60 from your employer."),
        ("Savings Statements", "Savings-Statements", False, "Statements for the last 6 months if you want to rely on savings."),
        ("Tax Return and SA302", "SA302", False, "If you are self-employed: your latest tax calculation and tax year overview from HMRC."),
        ("Form E Financial Statement", "Form-E", True, "Your completed financial statement, with every page included."),
        ("Pension Valuation", "Pension-Valuation", False, "The latest cash equivalent value for each pension you hold."),
    ]),
    ("Accommodation Evidence", "Proof of where you will live.", [
        ("Tenancy Agreement or Mortgage Statement", "Tenancy-or-Mortgage", True, "All pages, signed. For a mortgage, the latest annual statement."),
        ("Landlord Letter", "Landlord-Letter", False, "A signed letter confirming that you may live at the property."),
        ("Property Inspection Report", "Property-Inspection-Report", False, "Only if we have asked you to arrange one."),
    ]),
    ("Relationship Evidence", "Documents about your marriage or relationship.", [
        ("Marriage Certificate", "Marriage-Certificate", True, "The full certificate. Add a certified translation if it is not in English or Welsh."),
        ("Divorce Certificate", "Divorce-Certificate", False, "Decree absolute or final order for any earlier marriage, yours or your partner's."),
        ("Proof of Living Together", "Living-Together-Proof", True, "Six items addressed to you both, or to each of you at the same address, spread over the last 2 years."),
        ("Photos Together", "Photos-Together", False, "Up to 10 photos from different times. Add dates and places in the note."),
    ]),
    ("Employment and Sponsorship", "Papers from your employer or place of study.", [
        ("Certificate of Sponsorship", "Certificate-of-Sponsorship", True, "The document or email from your employer showing the reference number."),
        ("Employment Contract", "Employment-Contract", False, "The signed contract, with any later changes to salary."),
        ("Employer Letter", "Employer-Letter", True, "On headed paper, dated within 28 days, confirming your job, salary, start date and that you are still needed."),
        ("CAS Statement", "CAS-Statement", True, "The confirmation of acceptance for studies from your university or college."),
        ("Leave Letter from Employer", "Employer-Leave-Letter", False, "Confirms that your time off is approved and that you will return to work."),
    ]),
    ("Immigration History", "Your visas and Home Office letters.", [
        ("BRP or eVisa Share Code", "BRP-or-eVisa", True, "Both sides of your BRP, or a screenshot of your eVisa with the share code."),
        ("Home Office Letters", "Home-Office-Letters", False, "Any decision, refusal or grant letters you have received."),
        ("Absence Record", "Absence-Record", False, "Travel bookings or a list of trips if passport stamps are missing."),
        ("Travel Itinerary", "Travel-Itinerary", False, "Flight reservations and where you will stay. Do not pay for flights until your visa is granted."),
    ]),
    ("Certificates", "English, Life in the UK and degree certificates.", [
        ("English Language Certificate", "English-Certificate", True, "Your SELT result, or a degree certificate with proof it was taught in English."),
        ("Life in the UK Test", "Life-in-the-UK", True, "The pass notification letter with your reference number."),
        ("Degree Certificate", "Degree-Certificate", False, "The certificate and transcript. Add a translation if they are not in English."),
    ]),
    ("Children and Dependants", "Documents for each child in the application.", [
        ("Child's Birth Certificate", "Child-Birth-Certificate", False, "The full certificate showing both parents' names."),
        ("School Letter", "School-Letter", False, "Confirms the child's name, address and attendance, dated within 28 days."),
        ("Consent from Other Parent", "Parental-Consent", False, "A signed letter with a copy of the other parent's passport."),
    ]),
    ("Court and Legal Papers", "Court orders and formal agreements.", [
        ("Court Orders", "Court-Orders", False, "Any order about your marriage, children or money."),
        ("Property Title and Valuation", "Property-Title-Valuation", True, "Land Registry title and a recent valuation for each property."),
        ("Prenuptial or Separation Agreement", "Pre-or-Post-Nuptial-Agreement", False, "All signed pages, if you have one."),
    ]),
]

GROUPS = [
    ("Immigration - Spouse Visa", "spouse", [
        "Passport - Main Applicant", "Passport - Partner", "Proof of Address - Document 1", "Proof of Address - Document 2", "6 Months Bank Statements", "6 Months Payslips",
        "Employer Letter", "Tenancy Agreement or Mortgage Statement", "Marriage Certificate", "Proof of Living Together",
        "English Language Certificate", "?Divorce Certificate", "?Photos Together", "?BRP or eVisa Share Code"]),
    ("Immigration - Skilled Worker", "skilled_worker", [
        "Passport - Main Applicant", "Certificate of Sponsorship", "English Language Certificate", "6 Months Bank Statements",
        "?Employment Contract", "?Degree Certificate", "?BRP or eVisa Share Code"]),
    ("Immigration - ILR / Settlement", "ilr", [
        "Passport - Main Applicant", "?Child's Passport", "?Previous Passports", "BRP or eVisa Share Code", "Life in the UK Test", "English Language Certificate",
        "Employer Letter", "6 Months Payslips", "6 Months Bank Statements", "Proof of Address - Document 1", "Proof of Address - Document 2", "?Absence Record"]),
    ("Immigration - British Citizenship", "citizenship", [
        "Passport - Main Applicant", "?Child's Passport", "?Previous Passports", "BRP or eVisa Share Code", "Life in the UK Test", "English Language Certificate",
        "Proof of Address - Document 1", "Proof of Address - Document 2", "?Marriage Certificate", "?P60"]),
    ("Immigration - Student / Graduate", "student", [
        "Passport - Main Applicant", "CAS Statement", "6 Months Bank Statements", "English Language Certificate", "?Degree Certificate"]),
    ("Immigration - Visitor", "visitor", [
        "Passport - Main Applicant", "6 Months Bank Statements", "?Leave Letter from Employer", "Travel Itinerary"]),
    ("Family - Matrimonial / Divorce", None, [
        "Passport - Main Applicant", "Marriage Certificate", "Proof of Address - Document 1", "Proof of Address - Document 2", "Form E Financial Statement", "6 Months Bank Statements",
        "6 Months Payslips", "Property Title and Valuation", "?Pension Valuation", "?Prenuptial or Separation Agreement", "?Court Orders",
        "?Child's Birth Certificate"]),
]

DRAFT_NOTE = "DRAFT WORDING. Replace this with the firm's approved text before use."

LETTERS = [
    ("Client Care Letter", f"""{DRAFT_NOTE}

{{{{today}}}}

Dear {{{{first_name}}}},

# {{{{matter_title}}}} ({{{{case_reference}}}})

Thank you for instructing {{{{firm_name}}}}. This letter explains who will look after your case and what happens next.

# Who will help you

{{{{responsible}}}} is responsible for your case. You can call us on {{{{firm_phone}}}}.

# What we will do

[Scope of work]

# What it will cost

[Fees, VAT, Home Office fees and other payments]

# If something goes wrong

[Complaints procedure, Legal Ombudsman details and time limits]

Yours sincerely

{{{{firm_name}}}}"""),
    ("Terms and Conditions", f"""{DRAFT_NOTE}

# Terms of business of {{{{firm_name}}}}

Client: {{{{client_name}}}} ({{{{case_reference}}}})

- [Our hours and how we communicate]
- [Billing and payment]
- [How we hold client money]
- [Data protection and how long we keep your file]
- [Ending our instructions]"""),
]


class Command(BaseCommand):
    help = "Fills empty reference tables with starting content."

    @transaction.atomic
    def handle(self, *args, **options):
        FirmSettings.load()
        if not RouteTemplate.objects.exists():
            for position, (key, name, off, extra) in enumerate(ROUTES):
                RouteTemplate.objects.create(
                    key=key, name=name, position=position, sections=[s for s in ALL if s not in off], **extra
                )
            self.stdout.write("Visa routes created")
        if not DocumentCategory.objects.exists():
            types = {}
            for position, (name, description, items) in enumerate(CATEGORIES):
                category = DocumentCategory.objects.create(name=name, description=description, position=position)
                for order, (title, short, mandatory, guidance) in enumerate(items):
                    types[title] = DocumentType.objects.create(
                        category=category, name=title, short_name=short, is_mandatory=mandatory, guidance=guidance, position=order
                    )
            for position, (name, route, items) in enumerate(GROUPS):
                group = DocumentGroup.objects.create(
                    name=name, position=position, route=RouteTemplate.objects.filter(key=route).first()
                )
                for item in items:
                    DocumentGroupItem.objects.create(
                        group=group, document_type=types[item.lstrip("?")], is_mandatory=not item.startswith("?")
                    )
            self.stdout.write("Document categories and groups created")
        if not LetterTemplate.objects.exists():
            for name, body in LETTERS:
                LetterTemplate.objects.create(name=name, body=body)
            self.stdout.write("Letter templates created")
