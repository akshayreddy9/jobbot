"""Tests for the safety guard, deal-breakers, link normalisation and database upgrades."""
import sqlite3

from fastapi.testclient import TestClient

from jobbot import db
from jobbot.jobs import normalize_apply_url
from jobbot.playbooks import get_playbook
from jobbot.scoring import score_job
from jobbot.server import create_app
from jobbot.skills import build_vocabulary


def test_other_websites_cannot_trigger_actions():
    client = TestClient(create_app(), base_url="http://127.0.0.1:8765")
    # No X-JobBot header (what a malicious web page would send) -> refused before anything runs
    r = client.post("/api/applications/1/confirm")
    assert r.status_code == 403 and "dashboard" in r.json()["error"]
    # A request addressed to another host name (DNS rebinding) -> refused
    r = client.get("/static/app.js", headers={"host": "evil.example.com"})
    assert r.status_code == 403
    # Normal page loads still work
    assert client.get("/static/app.js").status_code == 200


def test_deal_breakers_force_skip():
    profile = {"name": "A", "email": "a@b.c", "skills": {"x": ["Python", "Django"]}, "preferred_roles": ["Python Developer"],
               "deal_breakers": ["night shift", "bond"]}
    vocab = build_vocabulary(profile)
    jd = "Requirements:\n- Python\n- Django\nThis role is a night shift position."
    s = score_job("Python Developer", jd, profile, get_playbook("software-engineer"), vocab)
    assert s["fit_label"] == "skip" and s["warnings"] == ["Deal-breaker: night shift"]
    # "bond" must match as a word, not inside "bonding"
    s2 = score_job("Python Developer", "Requirements:\n- Python, Django\nTeam bonding events", profile,
                   get_playbook("software-engineer"), vocab)
    assert s2["warnings"] == [] and s2["fit_label"] == "fit"


def test_pasted_links_point_to_the_form():
    assert normalize_apply_url("https://job-boards.greenhouse.io/acme/jobs/123?x=1") == \
        "https://boards.greenhouse.io/embed/job_app?for=acme&token=123"
    assert normalize_apply_url("https://jobs.lever.co/acme/abc-123") == "https://jobs.lever.co/acme/abc-123/apply"
    assert normalize_apply_url("https://www.linkedin.com/jobs/view/1") == "https://www.linkedin.com/jobs/view/1"


def test_old_database_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, source TEXT, company TEXT, title TEXT, location TEXT, "
                 "dedupe_key TEXT UNIQUE, stage TEXT, fit_score INTEGER, matched_skills TEXT, missing_skills TEXT)")
    conn.commit()
    conn.close()
    db.init_db(path)
    with db.connect(path) as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}
    assert "warnings" in cols
