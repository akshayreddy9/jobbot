"""Tests for skill matching, fit scoring, filters and job de-duplication."""
from jobbot import db, jobs
from jobbot.jd import analyse, years_required
from jobbot.playbooks import get_playbook, pick_playbook
from jobbot.scoring import label_for, score_job
from jobbot.skills import Vocabulary, build_vocabulary, norm

PROFILE = {
    "name": "Test Person", "email": "t@example.com", "total_experience_years": 3,
    "headline": "Backend Engineer",
    "skills": {"languages": ["Python", "SQL"], "tools": ["Docker", "PostgreSQL", "FastAPI"]},
    "experience": [{"company": "A", "title": "Engineer", "bullets": ["Built APIs on AWS serving 1M users"]}],
    "preferred_roles": ["Backend Engineer", "Python Developer"],
}

JD_GOOD = """We need a backend engineer.
Requirements:
- 3+ years with Python and FastAPI
- PostgreSQL and Docker
- AWS
Nice to have:
- Kubernetes
"""
JD_BAD = """Requirements:
- SAP FICO and SAP S/4HANA implementation
- IDOC, BAPI
"""


def test_whole_word_matching():
    v = Vocabulary()
    found = v.find("We use JavaScript and Node.js, not Java. C++ and C# welcome.")
    assert "javascript" in found and "node.js" in found and "c++" in found and "c#" in found
    assert "java" in found  # 'Java' appears on its own once
    assert v.find("javascript only").get("java") is None


def test_aliases_are_normalised():
    assert norm("Postgres") == "postgresql"
    assert norm("  K8s ") == "kubernetes"
    assert "postgresql" in Vocabulary().find("experience with postgres")


def test_years_and_sections():
    assert years_required("3-5 years of experience") == 3
    assert years_required("no numbers here") is None
    info = analyse("Backend Engineer", JD_GOOD, build_vocabulary(PROFILE))
    assert "python" in info["required_skills"]
    assert "kubernetes" in info["nice_skills"]
    assert len(info["keywords"]) <= 15


def test_fit_score_high_for_matching_job():
    vocab = build_vocabulary(PROFILE, [get_playbook("software-engineer")])
    s = score_job("Backend Engineer", JD_GOOD, PROFILE, get_playbook("software-engineer"), vocab)
    assert s["fit_score"] >= 60 and s["fit_label"] == "fit"
    assert "Kubernetes" in s["missing_skills"]
    assert "Python" in s["matched_skills"]


def test_fit_score_low_for_unrelated_job():
    vocab = build_vocabulary(PROFILE, [get_playbook("sap-consultant")])
    s = score_job("SAP FICO Consultant", JD_BAD, PROFILE, get_playbook("sap-consultant"), vocab)
    assert s["fit_score"] < 40 and s["fit_label"] == "skip"


def test_labels():
    assert label_for(60) == "fit" and label_for(59) == "stretch" and label_for(40) == "stretch" and label_for(39) == "skip"


def test_playbook_picking():
    assert pick_playbook("Senior SAP FICO Consultant") == "sap-consultant"
    assert pick_playbook("Data Analyst - Power BI") == "data-analyst"
    assert pick_playbook("Backend Developer") == "software-engineer"
    assert pick_playbook("Something Odd", profile={"preferred_roles": ["Digital Marketing Executive"]}) == "digital-marketing"


def test_dedupe_key_ignores_case_and_punctuation():
    assert jobs.dedupe_key("Acme, Inc.", "Sr. Python Dev", "Bengaluru") == jobs.dedupe_key("ACME INC", "sr python dev", " bengaluru ")
    assert jobs.dedupe_key("Acme", "Python Dev", "Pune") != jobs.dedupe_key("Acme", "Python Dev", "Bengaluru")


def test_insert_job_skips_duplicates(tmp_path):
    path = tmp_path / "t.db"
    db.init_db(path)
    job = {"source": "manual", "company": "Acme", "title": "Backend Engineer", "location": "Pune", "description": JD_GOOD}
    first = jobs.insert_job(job, PROFILE, db_path=path)
    again = jobs.insert_job({**job, "company": "ACME", "title": "backend engineer"}, PROFILE, db_path=path)
    assert first and again is None
    with db.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_filters():
    cfg = {"filters": {"exclude_words": ["intern"], "title_keywords": [], "locations": ["Bengaluru"], "posted_within_days": 30}}
    ok = {"title": "Python Developer", "location": "Bangalore, India", "posted_at": None}
    assert jobs.passes_filters(ok, cfg, PROFILE)[0]                    # Bangalore = Bengaluru
    assert not jobs.passes_filters({**ok, "title": "Python Developer Intern"}, cfg, PROFILE)[0]
    assert not jobs.passes_filters({**ok, "title": "Accountant"}, cfg, PROFILE)[0]   # not a preferred role
    assert not jobs.passes_filters({**ok, "location": "London"}, cfg, PROFILE)[0]
    assert not jobs.passes_filters({**ok, "posted_at": "2001-01-01"}, cfg, PROFILE)[0]


def test_blocked_sites_are_never_automated():
    from jobbot.apply.runner import form_type
    assert jobs.is_blocked_site("https://www.linkedin.com/jobs/view/1")
    assert jobs.is_blocked_site("https://www.naukri.com/job-listings-x")
    assert form_type("https://www.linkedin.com/jobs/view/1") is None
    assert form_type("https://job-boards.greenhouse.io/acme/jobs/1") == "greenhouse_form"
    assert form_type("https://jobs.lever.co/acme/abc") == "lever_form"
    assert form_type("https://careers.example.com/job/1") is None
