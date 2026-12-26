"""The immigration questionnaire.

Seven sections, as specified. To change the wording or add a question, edit this
file and raise SCHEMA_VERSION. Answers are stored by question key, so never reuse
an old key for a new question. Labels may contain {address_years} and
{travel_years}, which come from the route's settings.
"""
from dataclasses import dataclass, field

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Question:
    key: str
    label: str
    type: str = "text"
    help: str = ""
    required: bool = True
    options: tuple = ()
    show_if: tuple = ()  # (question key, allowed value, allowed value...)
    routes: tuple = ()  # empty means every route
    columns: tuple = ()  # for type "rows"
    row_name: str = "entry"
    when: str = ""  # past | future, for dates
    wide: bool = False


@dataclass(frozen=True)
class Group:
    key: str
    title: str
    questions: tuple
    toggle: str = ""  # set when a solicitor can switch this group alone


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    intro: str
    purpose: str
    groups: tuple = field(default_factory=tuple)


def Q(key, label, type="text", **kw):
    if "options" in kw:
        kw["options"] = tuple(kw["options"])
    return Question(key, label, type, **kw)


def yes(key):
    return (key, "yes")


SPOUSE, WORKER, ILR, CITIZEN, STUDENT, VISITOR = "spouse", "skilled_worker", "ilr", "citizenship", "student", "visitor"

TOGETHER = ("Married", "Civil partnership", "Living together, not married", "Engaged")
ONCE_MARRIED = ("Married", "Civil partnership", "Separated", "Divorced", "Widowed")
HOUSING = ("Own outright", "Own with a mortgage", "Private rent", "Council or housing association", "With family or friends",
           "Provided by employer", "Student accommodation", "Other")

SECTIONS = (
    Section(
        "identity", "About you", "Use the exact details shown in your passport.",
        "Baseline identity verification and applicant profiling.",
        (
            Group("name", "Your name and birth", (
                Q("full_name", "Full name", help="Exactly as it appears in your passport, including middle names."),
                Q("other_names", "Have you ever used any other name?", "yesno",
                  help="Include maiden names, previous married names and aliases."),
                Q("other_names_list", "Other names you have used", "rows", show_if=yes("other_names"), row_name="name",
                  columns=(
                      Q("name", "Name"),
                      Q("kind", "Type", "select", options=("Name at birth", "Previous married name", "Alias", "Spelling variation", "Other")),
                      Q("from", "Used from", "date", required=False, when="past"),
                      Q("to", "Used until", "date", required=False, when="past"),
                  )),
                Q("dob", "Date of birth", "date", when="past"),
                Q("sex", "Sex shown in your passport", "select", options=("Female", "Male", "Unspecified (X)")),
                Q("birth_place", "Town or city of birth"),
                Q("birth_country", "Country of birth", "country"),
            )),
            Group("passport", "Nationality and passport", (
                Q("nationality", "Nationality", "country"),
                Q("other_nationality", "Do you hold, or have you ever held, another nationality?", "yesno"),
                Q("other_nationality_list", "Your other nationalities", "rows", show_if=yes("other_nationality"),
                  row_name="nationality",
                  columns=(
                      Q("country", "Nationality", "country"),
                      Q("from", "Held from", "date", required=False, when="past"),
                      Q("to", "Held until", "date", required=False, help="Leave blank if you still hold it."),
                      Q("passport", "Passport number", required=False),
                  )),
                Q("passport_number", "Passport number"),
                Q("passport_authority", "Issuing authority", help="Printed on the photo page of your passport."),
                Q("passport_issued", "Passport issue date", "date", when="past"),
                Q("passport_expires", "Passport expiry date", "date"),
                Q("has_ni", "Do you have a UK National Insurance number?", "yesno"),
                Q("ni_number", "National Insurance number", "ni", show_if=yes("has_ni"), help="For example QQ 12 34 56 C."),
            )),
            Group("contact", "Contact details", (
                Q("contact_email", "Email address", "email"),
                Q("contact_phone", "Telephone number", "phone"),
                Q("needs_interpreter", "Would you like an interpreter when we speak?", "yesno"),
                Q("interpreter_language", "Which language?", show_if=yes("needs_interpreter")),
            )),
        ),
    ),
    Section(
        "uk_status", "Your UK immigration history", "Tell us about the permission you hold now and any you held before.",
        "Assessing lawful status, continuity of leave, and immigration compliance.",
        (
            Group("current", "Your current permission", (
                Q("in_uk", "Are you in the UK now?", "yesno"),
                Q("current_visa", "What permission do you have to be in the UK?", "select", show_if=yes("in_uk"),
                  options=("Visitor", "Student", "Graduate", "Skilled Worker", "Partner or family", "Indefinite leave to remain",
                           "EU pre-settled status", "EU settled status", "Refugee or humanitarian protection",
                           "Application pending", "None", "Other")),
                Q("visa_granted", "Date it was granted", "date", when="past",
                  show_if=("current_visa", "Visitor", "Student", "Graduate", "Skilled Worker", "Partner or family",
                           "Indefinite leave to remain", "EU pre-settled status", "EU settled status",
                           "Refugee or humanitarian protection", "Other")),
                Q("visa_expires", "Date it expires", "date",
                  show_if=("current_visa", "Visitor", "Student", "Graduate", "Skilled Worker", "Partner or family",
                           "EU pre-settled status", "Refugee or humanitarian protection", "Other")),
                Q("share_code", "eVisa share code", required=False, show_if=yes("in_uk"),
                  help="Get one from your UKVI account on GOV.UK. Share codes expire, so add it only if you have a current one."),
                Q("brp_number", "BRP number", required=False, show_if=yes("in_uk"),
                  help="Two letters and seven numbers, top right on the front of the card. An expired card is fine."),
                Q("first_arrived", "When did you first come to live in the UK?", "date", when="past", show_if=yes("in_uk")),
            )),
            Group("history", "Previous permission", (
                Q("leave_history", "List every UK visa or permission you have held", "rows", routes=(ILR, CITIZEN),
                  row_name="permission", help="Start with the most recent.",
                  columns=(
                      Q("kind", "Type of permission"),
                      Q("from", "From", "date", when="past"),
                      Q("to", "Until", "date", required=False, help="Leave blank if it has no end date."),
                  )),
                Q("settled_on", "Date you were granted settlement (ILR or settled status)", "date", when="past", routes=(CITIZEN,)),
                Q("life_in_uk", "Have you passed the Life in the UK test?", "yesno", routes=(ILR, CITIZEN)),
                Q("life_in_uk_ref", "Life in the UK test reference number", routes=(ILR, CITIZEN), show_if=yes("life_in_uk")),
                Q("english_proof", "How will you prove your English?", "select", routes=(SPOUSE, WORKER, ILR, CITIZEN, STUDENT),
                  options=("National of a majority English-speaking country", "Approved English test (SELT)",
                           "Degree taught in English", "Already proved in an earlier application", "I am exempt", "Not sure")),
            )),
            Group("problems", "Refusals and other problems", (
                Q("refused", "Have you ever been refused a visa, permission or entry by any country?", "yesno",
                  help="Include the UK. A refusal rarely ends a case. A refusal we hear about late can."),
                Q("refusals", "Your refusals", "rows", show_if=yes("refused"), row_name="refusal",
                  columns=(
                      Q("country", "Country", "country"),
                      Q("date", "Date", "date", when="past"),
                      Q("kind", "What was refused", "select", options=("Visa application", "Entry at the border", "Extension", "Settlement", "Citizenship", "Asylum", "Other")),
                      Q("reason", "Reason given", wide=True),
                  )),
                Q("overstayed", "Have you ever stayed in the UK after your permission ran out?", "yesno"),
                Q("overstay_details", "When, for how long, and why?", "textarea", show_if=yes("overstayed")),
                Q("banned", "Have you ever been removed, deported or banned from any country?", "yesno"),
                Q("ban_details", "Which country, when, and why?", "textarea", show_if=yes("banned")),
            )),
        ),
    ),
    Section(
        "addresses", "Where you have lived",
        "List every address from the last {address_years} years, in any country, with no gaps between them.",
        "Mandatory background vetting and Home Office residential audit.",
        (
            Group("addresses", "Your addresses", (
                Q("addresses", "Addresses in the last {address_years} years", "rows", row_name="address",
                  help="Start with where you live now. If you were between homes, add where you stayed.",
                  columns=(
                      Q("line", "Address", wide=True),
                      Q("town", "Town or city"),
                      Q("postcode", "Postcode", required=False),
                      Q("country", "Country", "country"),
                      Q("from", "Moved in", "date", when="past"),
                      Q("to", "Moved out", "date", required=False, help="Leave blank if you live here now.", when="past"),
                      Q("tenancy", "Type of home", "select", options=HOUSING),
                  )),
            )),
        ),
    ),
    Section(
        "travel", "Your travel", "We use your trips to work out how long you have been outside the UK.",
        "Calculating absence limits for ILR and citizenship.",
        (
            Group("trips", "Trips outside the UK", (
                Q("travelled", "Have you left the UK in the last {travel_years} years?", "yesno",
                  routes=(SPOUSE, WORKER, ILR, CITIZEN, STUDENT),
                  help="Include short trips and day trips. Passport stamps, email bookings and your phone's photo locations can help."),
                Q("trips", "Your trips", "rows", routes=(SPOUSE, WORKER, ILR, CITIZEN, STUDENT), show_if=yes("travelled"),
                  row_name="trip",
                  columns=(
                      Q("country", "Main country visited", "country"),
                      Q("from", "Left the UK", "date", when="past"),
                      Q("to", "Came back", "date", required=False, when="past", help="Leave blank if you are still away."),
                      Q("purpose", "Reason", "select", options=("Holiday", "Visiting family", "Work", "Study", "Medical", "Bereavement", "Other")),
                  )),
            )),
            Group("visit", "Your planned visit", (
                Q("visit_purpose", "Why are you visiting the UK?", "textarea", routes=(VISITOR,)),
                Q("visit_from", "Planned arrival", "date", routes=(VISITOR,)),
                Q("visit_to", "Planned departure", "date", routes=(VISITOR,)),
                Q("visit_host", "Who will you stay with or visit?", required=False, routes=(VISITOR,)),
                Q("recent_countries", "Countries you have visited in the last {travel_years} years", "textarea", routes=(VISITOR,),
                  help="Include the month and year of each trip. Write 'none' if you have not travelled."),
            )),
        ),
    ),
    Section(
        "family", "Your family", "Tell us about your partner, your parents and any children.",
        "Family route eligibility, Appendix FM compliance, and child welfare (s.55).",
        (
            Group("partner", "Your partner and parents", (
                Q("relationship", "What is your relationship status?", "select",
                  options=("Single", *TOGETHER, "Separated", "Divorced", "Widowed")),
                Q("partner_name", "Partner's full name", show_if=("relationship", *TOGETHER)),
                Q("partner_dob", "Partner's date of birth", "date", when="past", show_if=("relationship", *TOGETHER)),
                Q("partner_nationality", "Partner's nationality", "country", show_if=("relationship", *TOGETHER)),
                Q("partner_status", "Partner's status in the UK", "select", show_if=("relationship", *TOGETHER),
                  options=("British citizen", "Irish citizen", "Indefinite leave to remain", "EU settled status", "EU pre-settled status",
                           "Refugee or humanitarian protection", "Has a visa", "Lives outside the UK", "Other")),
                Q("met_date", "When did you first meet in person?", "date", when="past", routes=(SPOUSE,), show_if=("relationship", *TOGETHER)),
                Q("met_place", "Where did you meet?", routes=(SPOUSE,), show_if=("relationship", *TOGETHER)),
                Q("relationship_began", "When did your relationship begin?", "date", when="past", routes=(SPOUSE,), show_if=("relationship", *TOGETHER)),
                Q("marriage_date", "Date of marriage or civil partnership", "date", when="past",
                  show_if=("relationship", "Married", "Civil partnership")),
                Q("marriage_place", "Where did it take place?", help="Venue, town and country.",
                  show_if=("relationship", "Married", "Civil partnership")),
                Q("related", "Are you related to your partner outside marriage?", "yesno", routes=(SPOUSE,), show_if=("relationship", *TOGETHER)),
                Q("related_details", "How are you related?", routes=(SPOUSE,), show_if=yes("related")),
                Q("lived_together", "Have you lived together?", "yesno", show_if=("relationship", *TOGETHER)),
                Q("together_from", "Living together since", "date", when="past", show_if=yes("lived_together")),
                Q("together_proof", "What can you use to prove you live together?", "multi", show_if=yes("lived_together"), required=False,
                  options=("Joint tenancy or mortgage", "Council tax bill", "Utility bills", "Joint bank account", "Letters to the same address", "GP or hospital letters", "Something else")),
                Q("married_before", "Have you or your partner been married before?", "yesno",
                  show_if=("relationship", *TOGETHER, "Separated", "Divorced", "Widowed")),
                Q("previous_marriages", "Previous marriages and civil partnerships", "rows", show_if=yes("married_before"), row_name="marriage",
                  columns=(
                      Q("who", "Whose marriage", "select", options=("Mine", "My partner's")),
                      Q("spouse", "Name of former spouse"),
                      Q("from", "Date of marriage", "date", when="past", required=False),
                      Q("to", "Date it ended", "date", when="past", required=False),
                      Q("ended", "How it ended", "select", options=("Divorce", "Death", "Annulment", "Not yet ended")),
                  )),
                Q("parents", "Your parents", "rows", routes=(SPOUSE, CITIZEN), row_name="parent",
                  columns=(
                      Q("name", "Full name"),
                      Q("dob", "Date of birth", "date", when="past", required=False),
                      Q("nationality", "Nationality", "country"),
                      Q("birth_place", "Place of birth", required=False),
                  )),
            ), toggle="family.partner"),
            Group("kids", "Your children", (
                Q("has_children", "Do you have any children under 18?", "yesno",
                  help="Include adopted and step-children, wherever they live."),
                Q("children", "Your children", "rows", show_if=yes("has_children"), row_name="child",
                  columns=(
                      Q("name", "Full name"),
                      Q("dob", "Date of birth", "date", when="past"),
                      Q("nationality", "Nationality", "country"),
                      Q("passport", "Passport number", required=False),
                      Q("lives_with", "Lives with", "select", options=("Me", "Me and my partner", "The other parent", "Shared between parents", "Someone else")),
                      Q("custody", "Legal responsibility", "select", options=("Both parents", "Me only", "Other parent only", "Set by a court order", "Not sure")),
                      Q("applying", "Part of this application?", "select", options=("Yes", "No")),
                      Q("school", "School or nursery", required=False),
                      Q("gp", "GP surgery", required=False),
                  )),
                Q("child_court", "Are there any court orders or social services involvement for any child?", "yesno", show_if=yes("has_children")),
                Q("child_court_details", "Please tell us more", "textarea", show_if=yes("child_court")),
                Q("child_welfare", "Is there anything about the children's health, schooling or care we should know?", "textarea",
                  required=False, show_if=yes("has_children")),
            ), toggle="family.kids"),
        ),
    ),
    Section(
        "finance", "Work, money and home", "Annual figures before tax, in pounds.",
        "Proving the financial threshold and adequate maintenance without public funds.",
        (
            Group("work", "Your work", (
                Q("employment", "What is your employment status?", "select",
                  options=("Employed", "Self-employed", "Director of my own company", "Student", "Not working", "Retired")),
                Q("employer", "Employer's name", show_if=("employment", "Employed")),
                Q("job_title", "Job title", show_if=("employment", "Employed", "Self-employed", "Director of my own company")),
                Q("soc_code", "SOC code", "soc", required=False, show_if=("employment", "Employed"),
                  help="Four digits, shown on your certificate of sponsorship. Leave blank if you do not know it."),
                Q("job_started", "Start date", "date", when="past",
                  show_if=("employment", "Employed", "Self-employed", "Director of my own company")),
                Q("salary", "Gross annual income from this work", "money",
                  show_if=("employment", "Employed", "Self-employed", "Director of my own company")),
                Q("sponsor_name", "Sponsoring employer", routes=(WORKER,)),
                Q("cos_number", "Certificate of sponsorship number", required=False, routes=(WORKER,), help="Leave blank if it has not been assigned yet."),
                Q("cas_number", "CAS number", required=False, routes=(STUDENT,), help="Leave blank if you have not received it yet."),
                Q("course", "Course and institution", routes=(STUDENT,)),
                Q("course_starts", "Course start date", "date", routes=(STUDENT,)),
                Q("fees_paid_by", "Who is paying your fees and living costs?", routes=(STUDENT,)),
                Q("trip_cost", "How much money do you have for this visit?", "money", routes=(VISITOR,)),
                Q("trip_paid_by", "Who is paying for the visit?", routes=(VISITOR,)),
            )),
            Group("partner_work", "Your partner's work", (
                Q("partner_works", "Is your partner working?", "yesno", routes=(SPOUSE,)),
                Q("partner_employer", "Partner's employer", routes=(SPOUSE,), show_if=yes("partner_works")),
                Q("partner_job_started", "Partner's start date", "date", when="past", routes=(SPOUSE,), show_if=yes("partner_works")),
                Q("partner_salary", "Partner's gross annual income", "money", routes=(SPOUSE,), show_if=yes("partner_works")),
            )),
            Group("savings", "Savings and support", (
                Q("has_savings", "Do you want to rely on cash savings?", "yesno"),
                Q("savings_amount", "Total savings", "money", show_if=yes("has_savings")),
                Q("savings_since", "You have held at least this amount since", "date", when="past", show_if=yes("has_savings")),
                Q("savings_where", "Where are the savings held?", show_if=yes("has_savings"), help="Bank name and whose account it is."),
                Q("public_funds", "Have you ever received UK benefits?", "yesno"),
                Q("public_funds_details", "Which benefits, and when?", "textarea", show_if=yes("public_funds")),
            )),
            Group("home", "Your home in the UK", (
                Q("home_type", "Where will you live in the UK?", "select", options=HOUSING),
                Q("home_bedrooms", "Number of bedrooms", "number"),
                Q("home_people", "How many people will live there, including you?", "number"),
            )),
        ),
    ),
    Section(
        "character", "Character and declarations",
        "Answer yes even if something is minor, spent or happened outside the UK. We will tell you whether it matters.",
        "Statutory suitability checks and general grounds for refusal assessment.",
        (
            Group("offences", "Offences", (
                Q("convicted", "Have you ever been convicted of a criminal offence in any country?", "yesno"),
                Q("convictions", "Your convictions", "rows", show_if=yes("convicted"), row_name="conviction",
                  columns=(
                      Q("offence", "Offence"),
                      Q("date", "Date", "date", when="past"),
                      Q("country", "Country", "country"),
                      Q("outcome", "Sentence or outcome", wide=True),
                  )),
                Q("cautioned", "Have you ever had a caution, warning, reprimand or other penalty?", "yesno"),
                Q("caution_details", "What was it for, and when?", "textarea", show_if=yes("cautioned")),
                Q("driving", "Have you had any speeding tickets or driving offences?", "yesno"),
                Q("driving_offences", "Your driving offences", "rows", show_if=yes("driving"), row_name="offence",
                  columns=(
                      Q("offence", "Offence"),
                      Q("date", "Date", "date", when="past"),
                      Q("penalty", "Penalty", "select", options=("Fixed penalty", "Speed awareness course", "Points", "Court fine", "Disqualified", "Other")),
                      Q("paid", "Paid in full?", "select", options=("Yes", "No", "Nothing to pay")),
                  )),
                Q("pending_case", "Are you under investigation or waiting for a court case?", "yesno"),
                Q("pending_details", "Please tell us more", "textarea", show_if=yes("pending_case")),
            )),
            Group("debts", "Money owed", (
                Q("ccj", "Have you had a county court judgment (CCJ) or been bankrupt?", "yesno"),
                Q("ccj_details", "Amount, date, and whether it is paid", "textarea", show_if=yes("ccj")),
                Q("nhs_debt", "Do you owe money to the NHS?", "yesno"),
                Q("nhs_debt_amount", "How much do you owe?", "money", show_if=yes("nhs_debt")),
                Q("tax_debt", "Do you owe tax, or have you ever missed a tax return?", "yesno"),
                Q("tax_details", "Please tell us more", "textarea", show_if=yes("tax_debt")),
            )),
            Group("security", "Security declarations", (
                Q("war_crimes", "Have you ever been involved in, or suspected of, war crimes, genocide or crimes against humanity?", "yesno"),
                Q("terrorism", "Have you ever been involved in, supported or encouraged terrorism in any country?", "yesno"),
                Q("extremism", "Have you ever been a member of, or supported, an organisation concerned in terrorism or extremism?", "yesno"),
                Q("security_service", "Have you ever worked for the armed forces, police, security services, a judiciary or a government?", "yesno"),
                Q("security_details", "Role, organisation, country and dates", "textarea", show_if=yes("security_service")),
                Q("false_information", "Have you ever given false information to an immigration authority?", "yesno"),
                Q("character_other", "Is there anything else that could affect how your character is judged?", "textarea", required=False),
            )),
        ),
    ),
)

SECTION_BY_KEY = {s.key: s for s in SECTIONS}
QUESTIONS = {q.key: q for s in SECTIONS for g in s.groups for q in g.questions}
SECTION_OF = {q.key: s.key for s in SECTIONS for g in s.groups for q in g.questions}

# What a solicitor can switch on and off.
TOGGLES = (
    ("identity", "1. PII identifiers"),
    ("uk_status", "2. UK status history"),
    ("addresses", "3. Address history"),
    ("travel", "4. Travel history"),
    ("family.partner", "5a. Partner and family"),
    ("family.kids", "5b. Kids KYC"),
    ("finance", "6. Financial maintenance"),
    ("character", "7. Suitability and character"),
)
TOGGLE_KEYS = {key for key, _ in TOGGLES}


def group_enabled(section, group, enabled):
    return (group.toggle or section.key) in enabled


def is_shown(question, answers, _depth=0):
    """A question is shown when its parent is shown and has one of the allowed answers."""
    if not question.show_if:
        return True
    parent_key, *allowed = question.show_if
    parent = QUESTIONS.get(parent_key)
    if parent is not None and _depth < 8 and not is_shown(parent, answers, _depth + 1):
        return False
    return answers.get(parent_key) in allowed


def questions_for(route_key, enabled, section_key=None):
    """Yields (section, group, question) for one route with its sections switched on.
    A key such as citizenship-spouse asks the citizenship questions under its own limits."""
    route_key = route_key.partition("-")[0]
    for section in SECTIONS:
        if section_key and section.key != section_key:
            continue
        for group in section.groups:
            if not group_enabled(section, group, enabled):
                continue
            for question in group.questions:
                if not question.routes or route_key in question.routes:
                    yield section, group, question
