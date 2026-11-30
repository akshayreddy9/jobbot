"""Backend of the Chrome extension: matching the page to a saved job, what to type, marking applied."""
import pytest

from jobbot import extension_api, jobs
from jobbot.apply import fields as F
from jobbot.profile import load_profile


def add(url, title="Backend Engineer", source_job_id=None):
    return jobs.insert_job({"source": "greenhouse", "source_job_id": source_job_id, "company": "Acme", "title": title,
                            "location": "Hyderabad", "url": url, "apply_url": url, "description": "Python"}, load_profile())


def test_find_by_url(sandbox):
    gh = add("https://job-boards.greenhouse.io/acme/jobs/8890971002", source_job_id="8890971002")
    lv = add("https://jobs.lever.co/acme/73db1822-f3de-4f9f-a2b3-944ea0b03702", title="Dev")
    assert jobs.find_by_url("https://boards.greenhouse.io/embed/job_app?for=acme&token=8890971002")["id"] == gh
    assert jobs.find_by_url("https://careers.acme.com/jobs?gh_jid=8890971002")["id"] == gh       # company site + iframe
    assert jobs.find_by_url("https://jobs.lever.co/acme/73db1822-f3de-4f9f-a2b3-944ea0b03702/apply")["id"] == lv
    assert jobs.find_by_url("https://example.com/careers/1") is None


FIELDS = [
    {"id": "e1", "type": "text", "name": "first_name", "label": "First Name *", "required": True, "value": ""},
    {"id": "e2", "type": "email", "name": "email", "label": "Email", "required": True, "value": ""},
    {"id": "e3", "type": "file", "name": "resume", "elid": "resume", "label": "Attach", "required": True, "value": ""},
    {"id": "e4", "type": "select", "name": "visa", "label": "Will you need visa sponsorship?", "required": True,
     "value": "", "options": ["Select...", "Yes", "No"]},
]


def test_plan_for_unknown_job_fills_details_but_no_resume(sandbox):
    plan = extension_api.plan_for_page("https://example.com/apply", FIELDS, build_resume_if_missing=False)
    filled = {f["id"]: f["value"] for f in plan["fills"]}
    assert filled == {"e1": "Priya", "e2": "priya.sharma@example.com"}       # no resume file for an unknown job
    assert [q["id"] for q in plan["questions"]] == ["e4"] and plan["job"] is None and plan["message"]


def test_plan_for_known_job_attaches_its_resume(sandbox, monkeypatch):
    job_id = add("https://jobs.lever.co/acme/73db1822-f3de-4f9f-a2b3-944ea0b03702")
    pdf = sandbox / "output" / "resumes" / "r.pdf"
    pdf.write_bytes(b"%PDF fake")
    fake = {"id": None, "approved": 1, "pdf_path": str(pdf), "cover_note": "Hello", "screening_answers": {}, "ats_score": 80}
    monkeypatch.setattr(extension_api, "latest_resume", lambda jid: fake)
    plan = extension_api.plan_for_page("https://jobs.lever.co/acme/73db1822-f3de-4f9f-a2b3-944ea0b03702/apply", FIELDS)
    assert plan["job"]["id"] == job_id and plan["resume"]["name"] == "r.pdf"
    assert {f["id"]: f["value"] for f in plan["fills"]}["e3"] == "FILE:resume"
    path, media = extension_api.file_for(job_id, "resume")
    assert path == pdf and media == "application/pdf"


def test_mark_applied_and_remember_answers(sandbox):
    job_id = add("https://jobs.lever.co/acme/73db1822-f3de-4f9f-a2b3-944ea0b03702")
    r = extension_api.mark_applied("https://jobs.lever.co/acme/73db1822-f3de-4f9f-a2b3-944ea0b03702/apply",
                                   {"Will you need visa sponsorship?": "No", "Password": "secret"}, remember=True)
    assert r["ok"] and jobs.get_job(job_id)["stage"] == "applied"
    saved = F.load_saved_answers()
    assert saved["will you need visa sponsorship"] == "No" and "password" not in saved   # never stores passwords
    with pytest.raises(LookupError):
        extension_api.mark_applied("https://example.com/unknown")
