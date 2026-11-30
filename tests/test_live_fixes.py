"""Fixes for problems seen on the live app (2026-11-30)."""
import threading

import pytest

from jobbot import apply_queue, db, jobs
from jobbot.apply import fields as F
from jobbot.apply import runner
from jobbot.profile import load_profile, parse_profile, years_from_dates


# ---- 1. Greenhouse's emailed-code boxes have no "code" in their names: found because they are NEW boxes ----
@pytest.fixture(scope="module")
def page():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:
            pytest.skip(f"Chromium not available: {e}")
        yield browser.new_page()
        browser.close()


def test_code_boxes_without_code_in_their_names(page):
    page.set_content("""<form>
        <input data-jobbot-id="jb0_1" value="Akshay"> <input data-jobbot-id="jb0_2" value="me@example.com">
        <input data-jobbot-id="jb0_3" value="">
        <p>A verification code was sent to me@example.com. To submit your application, enter the 8-character code.</p>
        <label>Security code</label>""" + "".join(f'<input maxlength="1" class="c{i}">' for i in range(8)) + "</form>")
    assert page.evaluate(F.CODE_INPUTS_JS) == 8       # the 8 new boxes, not the application fields
    assert page.locator("[data-jobbot-code]").count() == 8


def test_no_code_boxes_without_code_text(page):
    page.set_content("<form><input><input></form><p>Thanks!</p>")
    assert page.evaluate(F.CODE_INPUTS_JS) == 0


# ---- 2. never apply twice ----
def _job(title="Backend Engineer", url="https://jobs.lever.co/acme/1"):
    return jobs.insert_job({"source": "manual", "company": "Acme", "title": title, "location": "Hyderabad",
                            "url": url, "apply_url": url, "description": "Python"}, load_profile())


def test_already_applied_job_is_not_applied_again(sandbox):
    job_id = _job()
    jobs.set_stage(job_id, "applied")
    with pytest.raises(RuntimeError, match="already applied"):
        runner.start_apply(job_id, "http://127.0.0.1:8765/")


def test_queue_skips_jobs_applied_in_the_meantime(sandbox, monkeypatch):
    job_id = _job()
    apply_queue.add(job_id)
    jobs.set_stage(job_id, "applied")                   # e.g. the user clicked Apply themselves
    monkeypatch.setattr(apply_queue.runner, "start_apply", lambda *a, **k: pytest.fail("must not apply twice"))
    apply_queue.tick({"queue": {"start_hour": 0, "end_hour": 24, "min_gap_minutes": 0}}, "http://x/")
    with db.connect() as conn:
        row = conn.execute("SELECT status, note FROM apply_queue WHERE job_id = ?", (job_id,)).fetchone()
    assert (row["status"], row["note"]) == ("done", "already applied")


# ---- 3. one fetch at a time + why jobs were filtered out ----
def test_only_one_fetch_at_a_time(sandbox, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow_fetch(*a, **k):
        started.set()
        release.wait(5)
        return [], [], {}
    monkeypatch.setattr(jobs, "fetch_all", slow_fetch)
    monkeypatch.setattr(jobs.paths, "DEMO", False)
    cfg = {"job_sources": {"greenhouse": ["x"]}, "filters": {}}
    t = threading.Thread(target=jobs.fetch_new_jobs, args=(cfg, load_profile()))
    t.start()
    started.wait(5)
    second = jobs.fetch_new_jobs(cfg, load_profile())
    release.set()
    t.join(5)
    assert second["busy"] is True and "already running" in second["warnings"][0]


def test_fetch_reports_filter_reasons(sandbox, monkeypatch):
    found = [{"source": "greenhouse", "company": "A", "title": t, "location": loc, "description": ""}
             for t, loc in [("Senior Software Engineer", "Hyderabad"), ("Accountant", "Hyderabad"),
                            ("Software Engineer", "Berlin, Germany"), ("Software Engineer", "Hyderabad, India")]]
    monkeypatch.setattr(jobs, "fetch_all", lambda *a, **k: (found, [], {"greenhouse/a": 4}))
    monkeypatch.setattr(jobs.paths, "DEMO", False)
    cfg = {"job_sources": {"greenhouse": ["a"]},
           "filters": {"exclude_words": ["senior"], "title_keywords": ["software engineer"], "locations": ["Hyderabad"]}}
    r = jobs.fetch_new_jobs(cfg, load_profile())
    assert r["added"] == 1 and r["filtered_out"] == 3
    assert r["reasons"] == {"title contains an excluded word": 1, "title doesn't match your roles": 1,
                            "location doesn't match": 1}


# ---- 4. years of experience ----
def test_written_years_are_kept_even_zero():
    p = parse_profile("name: A\nemail: a@b.c\ntotal_experience_years: 0\nexperience:\n- start: '2020'\n  end: present\n")
    assert p["total_experience_years"] == 0                # only the user knows which jobs count


def test_missing_years_come_from_dates_without_overstating():
    p = parse_profile("name: A\nemail: a@b.c\nexperience:\n- start: 2023-01\n  end: 2025-06\n")
    assert p["total_experience_years"] == 2.0 and p["_years_from_dates"]
    assert years_from_dates([{"start": "2025", "end": "2035"}]) <= 2.0     # future months don't count
