"""Tests for the fabrication validator (hard rule 1), resume assembly, PDF rendering and form matching."""
import pytest

from jobbot.apply import fields as F
from jobbot.jd import analyse
from jobbot.playbooks import get_playbook
from jobbot.resume import tailor
from jobbot.resume.validator import Validator
from jobbot.skills import build_vocabulary

PROFILE = {
    "name": "Test Person", "email": "t@example.com", "phone": "+91 90000 00000", "city": "Pune",
    "headline": "Backend Engineer", "total_experience_years": 3, "notice_period": "30 days",
    "links": {"linkedin": "https://linkedin.com/in/test", "github": "", "portfolio": ""},
    "skills": {"core": ["Python", "Django", "PostgreSQL"]},
    "experience": [
        {"company": "Real Co", "title": "Engineer", "start": "2022-01", "end": "present",
         "bullets": ["Built a Django API used by 200 clients", "Cut query time by 30% with PostgreSQL indexes"]},
    ],
    "projects": [{"name": "Tool", "tools": ["Python"], "bullets": ["Automated 5 reports"]}],
    "education": [{"degree": "B.Tech", "institution": "Uni", "start": 2017, "end": 2021}],
    "standard_answers": {"why_looking_for_change": "Growth", "strengths": "Ownership", "willing_to_relocate": "Yes"},
}
JD = "Requirements:\n- Python, Django\n- Kubernetes and Kafka\n- PostgreSQL"


@pytest.fixture
def vocab():
    return build_vocabulary(PROFILE, [get_playbook("software-engineer")])


def test_unknown_skills_are_removed_and_listed(vocab):
    v = Validator(PROFILE, vocab)
    assert v.skills(["Python", "Kubernetes", "django", "Kafka"]) == ["Python", "Django"]
    assert "Kubernetes" in v.missing_skills and "Kafka" in v.missing_skills
    assert len(v.removed) == 2


def test_rewrite_that_adds_numbers_or_skills_falls_back_to_original(vocab):
    v = Validator(PROFILE, vocab)
    original = PROFILE["experience"][0]["bullets"][0]
    # adds a number (500) -> original kept
    assert v.bullet("e0.0", "Built a Django API used by 500 clients", "e0.") == original
    # adds a skill (Kubernetes) -> original kept
    assert v.bullet("e0.0", "Built a Django API on Kubernetes used by 200 clients", "e0.") == original
    # "REST API" is a skill this profile doesn't list -> also rejected (strict on purpose)
    assert v.bullet("e0.0", "Developed a Django REST API serving 200 clients", "e0.") == original
    # honest rewording -> accepted
    assert v.bullet("e0.0", "Developed a Django API serving 200 clients", "e0.") == "Developed a Django API serving 200 clients"


def test_made_up_bullets_and_jobs_are_dropped(vocab):
    v = Validator(PROFILE, vocab)
    out = v.entries([{"i": 0, "bullets": [{"id": "e0.9", "text": "Invented"}, {"id": "e0.1", "text": "Cut query time by 30%"}]},
                     {"i": 3, "bullets": [{"id": "e3.0", "text": "Fake job"}]}], "experience", 1)
    assert out == {0: ["Cut query time by 30%"]}
    assert len(v.removed) == 2


def test_summary_sentences_with_unknown_facts_are_dropped(vocab):
    v = Validator(PROFILE, vocab)
    text = "Engineer with 3 years of Python. Led 40 engineers. Expert in Kafka."
    assert v.free_text(text, "Summary") == "Engineer with 3 years of Python."


def test_ai_tailoring_never_changes_employers_or_dates(vocab):
    info = analyse("Backend Engineer", JD, vocab)
    raw = {"summary": "Backend engineer skilled in Python and Django.", "skills": ["Kubernetes", "Python"],
           "experience": [{"i": 0, "bullets": [{"id": "e0.0", "text": "Built a Django API used by 200 clients at Google"}]}],
           "projects": []}
    content, v = tailor.tailor_with_ai(raw, PROFILE, get_playbook("software-engineer"), "experienced", 1, info, vocab)
    assert content["experience"][0]["company"] == "Real Co"
    assert content["experience"][0]["dates"] == "Jan 2022 – Present"
    assert "Kubernetes" not in content["skills"]
    assert content["skills"][0] == "Python"


def test_local_tailoring_uses_only_profile_facts(vocab):
    info = analyse("Backend Engineer", JD, vocab)
    content = tailor.tailor_local(PROFILE, get_playbook("software-engineer"), "experienced", 1, info, vocab)
    all_bullets = [b for e in content["experience"] for b in e["bullets"]]
    assert set(all_bullets) <= set(PROFILE["experience"][0]["bullets"])
    assert "Kubernetes" not in content["skills"] and content["summary"]
    note, answers = tailor.cover_local({"title": "Backend Engineer", "company": "Acme"}, PROFILE, content)
    assert len(note.split()) <= 150 and "Acme" in note


def test_pdf_rendering(tmp_path, vocab):
    pytest.importorskip("playwright")
    from jobbot.resume.render import RenderError, ats_score, render_pdf
    info = analyse("Backend Engineer", JD, vocab)
    content = tailor.tailor_local(PROFILE, get_playbook("software-engineer"), "experienced", 1, info, vocab)
    out = tmp_path / "r.pdf"
    try:
        rendered, pages = render_pdf(content, out)
    except RenderError as e:
        pytest.skip(f"Chromium not installed: {e}")
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and pages == 1
    from io import BytesIO

    from pypdf import PdfReader
    text = PdfReader(BytesIO(data)).pages[0].extract_text()
    assert "Test Person" in text and "Real Co" in text      # text is selectable (ATS-safe)
    score, missing = ats_score(rendered, info["keywords"], vocab)
    assert 0 <= score <= 100 and "Kubernetes" in missing


def test_form_label_matching():
    ctx = {"profile": PROFILE, "company": "Acme", "resume_path": "r.pdf", "cover_note": "Hello", "cover_path": "c.txt",
           "screening": {}, "saved": {"are you authorized to work in india": "Yes"}}
    fields = [
        {"id": "a", "type": "text", "name": "fn", "label": "First Name *", "option_label": "", "required": True, "value": "", "options": []},
        {"id": "b", "type": "email", "name": "em", "label": "Email", "option_label": "", "required": True, "value": "", "options": []},
        {"id": "c", "type": "file", "name": "cv", "label": "Resume/CV", "option_label": "", "required": True, "value": "", "options": []},
        {"id": "d", "type": "select", "name": "auth", "label": "Are you authorized to work in India?", "option_label": "",
         "required": True, "value": "", "options": ["Select...", "Yes", "No"]},
        {"id": "e", "type": "select", "name": "visa", "label": "Will you need visa sponsorship?", "option_label": "",
         "required": True, "value": "", "options": ["Yes", "No"]},
        {"id": "f", "type": "text", "name": "sal", "label": "Expected salary", "option_label": "", "required": True, "value": "", "options": []},
    ]
    fills, questions, _ = F.plan(fields, ctx)
    filled = {f["id"]: v for f, v in fills}
    assert filled["a"] == "Test" and filled["b"] == "t@example.com" and filled["c"] == "r.pdf"
    assert filled["d"] == "Yes"                    # from a saved answer
    asked = {q["fid"] for q in questions}
    assert "e" in asked and "f" in asked          # never guessed: visa + salary not in profile


def test_choose_option():
    assert F.choose_option("Yes, within India", ["Select...", "Yes", "No"]) == "Yes"
    assert F.choose_option("no", ["Yes", "No"]) == "No"
    assert F.choose_option("Maybe", ["Yes", "No"]) is None
    assert F.choose_option("India", ["United States +1", "India +91"]) == "India +91"
    assert F.choose_option("1", ["10+ years", "1 year"]) == "1 year"    # "1" must not pick "10+ years"
    assert F.choose_option("1", ["10+ years"]) is None


def test_yes_no_questions_never_get_profile_facts():
    """'Are you subject to agreements with your current employer?' must not be answered 'Real Co'."""
    ctx = {"profile": {**PROFILE, "city": "Pune, Maharashtra, India"}, "company": "Acme", "resume_path": "r.pdf",
           "cover_note": "", "cover_path": "c.txt", "screening": {}, "saved": {}}
    def field(fid, kind, label, options=()):
        return {"id": fid, "type": kind, "name": fid, "label": label, "option_label": "", "required": True,
                "value": "", "options": list(options)}
    fields = [
        field("a", "combobox", "Are you subject to any restrictions with your current or previous employer?", ["Yes", "No"]),
        field("b", "text", "Current company"),
        field("c", "combobox", "What is your current country of residence?", ["Afghanistan", "India", "Indonesia"]),
        field("d", "combobox", "Location (City)"),                    # search box: choices appear after typing
    ]
    fills, questions, _ = F.plan(fields, ctx)
    filled = {f["id"]: v for f, v in fills}
    assert "a" not in filled and "a" in {q["fid"] for q in questions}
    assert questions[0]["kind"] == "choice"                           # the dashboard shows Yes/No to pick from
    assert filled["b"] == "Real Co"
    assert filled["c"] == "India"                                    # country taken from the profile's city
    assert filled["d"] == "Pune, Maharashtra, India"
