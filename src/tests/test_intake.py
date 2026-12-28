import json
from io import BytesIO

import pikepdf
import pytest
from django.core import mail
from django.db import connection
from django.utils import timezone

from core.management.commands.seed_demo import spouse_answers
from intake import schema, services, values
from intake.models import Docket, Questionnaire, RouteTemplate


@pytest.fixture
def form(matter):
    return matter.questionnaire


def complete(form):
    return services.save_answers(form, spouse_answers(timezone.localdate()))


def submit(form, commit):
    with commit():
        return services.submit(form, "Priya Sharma", "priya@example.com")


def test_every_follow_up_points_at_a_real_question_and_answer():
    for question in schema.QUESTIONS.values():
        if question.show_if:
            parent = schema.QUESTIONS[question.show_if[0]]
            allowed = ("yes", "no") if parent.type == "yesno" else parent.options
            assert set(question.show_if[1:]) <= set(allowed), question.key


def test_follow_ups_are_available_wherever_their_parent_is():
    for route in ("spouse", "skilled_worker", "ilr", "citizenship", "student", "visitor"):
        keys = {q.key for _, _, q in schema.questions_for(route, schema.TOGGLE_KEYS)}
        for key in keys:
            parent = schema.QUESTIONS[key].show_if[:1]
            assert not parent or parent[0] in keys, f"{key} on {route}"


def test_spouse_citizenship_asks_the_same_questions_under_its_own_limits(reference):
    route = RouteTemplate.objects.get(key="citizenship-spouse")
    assert (route.travel_years, route.total_limit, route.final_year_limit) == (3, 270, 90)
    same = [[q.key for _, _, q in schema.questions_for(key, schema.TOGGLE_KEYS)] for key in ("citizenship", route.key)]
    assert same[0] == same[1] and "settled_on" in same[1]


def test_seven_sections_and_kids_switch_separately():
    assert len(schema.SECTIONS) == 7
    without = {q.key for _, _, q in schema.questions_for("spouse", schema.TOGGLE_KEYS - {"family.kids"})}
    assert "relationship" in without and "children" not in without


def test_progress_moves_and_hidden_questions_do_not_count(form):
    assert services.progress(form, {})["percent"] == 0
    _, _, state = services.save_answers(form, {"other_names": "yes"})
    more = state["sections"]["identity"]["total"]
    _, _, state = services.save_answers(form, {"other_names": "no"})
    assert state["sections"]["identity"]["total"] == more - 1


def test_complete_form_reaches_100(form):
    form, _, state = complete(form)
    assert state["problems"] == [] and form.progress == 100


def test_address_gap_blocks_submission(form, commit):
    complete(form)
    rows = services.answers_for(form)["addresses"]
    services.save_answers(form, {"addresses": rows[:1]})
    with pytest.raises(services.Incomplete) as caught:
        submit(form, commit)
    assert "gap in your address history" in caught.value.problems[0]["error"]


def test_answers_are_encrypted_in_the_database(form):
    services.save_answers(form, {"full_name": "Priya Anjali Sharma"})
    with connection.cursor() as cursor:
        cursor.execute("SELECT value FROM intake_answer")
        assert "Priya" not in cursor.fetchone()[0]
    assert services.answers_for(form)["full_name"] == "Priya Anjali Sharma"


def test_submission_locks_the_form_and_files_a_pdf(form, commit, tmp_path):
    complete(form)
    docket = submit(form, commit)
    docket.refresh_from_db()
    form.refresh_from_db()
    assert form.status == "submitted" and docket.file.sync == "synced"
    path = tmp_path / "dropbox-demo" / docket.file.cloud_path.lstrip("/")
    assert path.parent.name == "Client Information Form" and path.name == f"IMM-1_Priya-Sharma_Client-Information-Form_v1_{timezone.localdate():%Y%m%d}.pdf"
    with pikepdf.open(path) as document:
        assert len(document.pages) >= 3
    with pytest.raises(services.NotEditable):
        services.save_answers(form, {"full_name": "Someone Else"})
    assert any("completed the information form" in m.subject for m in mail.outbox)


def test_question_sent_back_reopens_only_that_answer(form, commit, solicitor, tmp_path):
    complete(form)
    submit(form, commit)
    form.refresh_from_db()
    with commit():
        services.flag(form, "employment", "Your payslips show a different employer.", solicitor)
        services.send_flags(form, solicitor)
    form.refresh_from_db()
    assert form.status == "queried"
    assert "different employer" in mail.outbox[-1].body and "/portal/open/" in mail.outbox[-1].body
    editable = services.editable_keys(form)
    assert {"employment", "employer", "salary"} <= editable and "full_name" not in editable
    with pytest.raises(services.NotEditable):
        services.save_answers(form, {"full_name": "Someone Else"})
    services.save_answers(form, {"employer": "New Employer Ltd"})
    second = submit(form, commit)
    assert second.version == 2
    first = Docket.objects.get(version=1)
    assert "/Archive/" in first.file.cloud_path
    assert first.snapshot["answers"]["employer"] == "Example Analytics Ltd", "the first declaration is unchanged"
    form.refresh_from_db()
    services.accept(form, solicitor)
    assert Questionnaire.objects.get().status == "accepted"


def test_hidden_answers_are_left_out_of_the_declaration(form, commit):
    complete(form)
    services.save_answers(form, {"partner_works": "no"})
    docket = submit(form, commit)
    assert "partner_salary" not in docket.snapshot["answers"]


def test_pdf_survives_hostile_and_foreign_text(form, commit):
    from intake.pdf import docket_pdf

    complete(form)
    services.save_answers(form, {"full_name": "<script>alert(1)</script> 李伟 प्रिया محمد", "met_place": '<img src="http://169.254.169.254/">'})
    docket = submit(form, commit)
    assert pikepdf.open(BytesIO(docket_pdf(docket))).pages


def test_autosave_endpoint(matter, client_browser):
    browser = client_browser("priya@example.com")
    url = f"/portal/matters/{matter.pk}/form/save/"

    def save(section, **answers):
        return browser.post(url, json.dumps({"section": section, "answers": answers}), content_type="application/json")

    reply = save("identity", full_name="Priya", dob="2099-01-01", ni_number="nonsense").json()
    assert reply["progress"] > 0 and reply["errors"]["full_name"] == "" and "future" in reply["errors"]["dob"]
    assert "National Insurance" in reply["errors"]["ni_number"]
    today = timezone.localdate()
    reply = save("addresses", addresses=[{"line": "1 Road", "from": today.replace(day=1).isoformat(), "evil": "x"}]).json()
    assert reply["insights"]["gaps"][0]["days"] > 1000
    assert "evil" not in services.answers_for(matter.questionnaire)["addresses"][0]
    assert browser.post(url, "not json", content_type="application/json").status_code == 400
    assert save("identity", not_a_question="x").status_code == 200


def test_form_answers_come_back_in_a_new_session(matter, client_browser):
    services.save_answers(matter.questionnaire, {"full_name": "Priya Resumed"})
    page = client_browser("priya@example.com").get(f"/portal/matters/{matter.pk}/form/identity/")
    assert b"Priya Resumed" in page.content


def test_family_matter_has_no_immigration_form(make_matter, client_browser):
    matter = make_matter("FAM-1", "Family - Matrimonial / Divorce", "sofia@example.com", "Sofia")
    assert not hasattr(matter, "questionnaire")
    page = client_browser("sofia@example.com").get(f"/portal/matters/{matter.pk}/documents/")
    assert b"information form" not in page.content


def test_ilr_absences_use_the_routes_own_settings(make_matter):
    matter = make_matter("ILR-1", "Immigration - ILR / Settlement", "d@example.com", "Daniel")
    form = matter.questionnaire
    today = timezone.localdate()
    from datetime import timedelta
    trips = [{"country": "Ghana", "from": (today - timedelta(days=300)).isoformat(), "to": (today - timedelta(days=100)).isoformat(), "purpose": "Work"}]
    assert not services.absences(form, {"travelled": "yes", "trips": trips}).ok
    RouteTemplate.objects.filter(key="ilr").update(rolling_limit=250, travel_years=10)
    form = Questionnaire.objects.get(pk=form.pk)
    report = services.absences(form, {"travelled": "yes", "trips": trips})
    assert report.ok and (today - report.start).days > 3600
    assert services.label(form, "last {travel_years} years") == "last 10 years"


@pytest.mark.parametrize("key, good, bad", [
    ("ni_number", "AB123456C", "QQ123456Z"), ("salary", "31500.50", "lots"), ("salary", "0", "NaN"), ("soc_code", "2134", "21"),
    ("contact_email", "a@b.co", "a@b"), ("contact_phone", "+44 7700 900123", "none"), ("home_bedrooms", "2", "2.5"), ("dob", "1990-02-28", "1990-02-30")])
def test_values(key, good, bad):
    question = schema.QUESTIONS[key]
    assert values.error_for(question, values.tidy(question, good)) == ""
    assert values.error_for(question, values.tidy(question, bad)) != ""


def test_row_dates_must_run_forwards():
    errors = values.row_errors(schema.QUESTIONS["trips"], [{"country": "France", "from": "2024-02-01", "to": "2024-01-01", "purpose": "Holiday"}])
    assert "before the start" in errors["0"]["to"]
