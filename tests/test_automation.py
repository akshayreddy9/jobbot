"""Tests for the apply queue, outbox (emails), events board, job brief, coach, usage report and digest."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from jobbot import apply_queue, brief, coach, db, digest, happenings, jobs, outreach, usage
from jobbot.config import load_config, save_config
from jobbot.profile import load_profile

JD = ("We need a Python developer with FastAPI, PostgreSQL and Docker. 3+ years. "
      "Night shift role. Send your CV to careers@acme.example.org (not to privacy@acme.example.org).")


def add_job(title="Backend Engineer", company="Acme", url="https://jobs.lever.co/acme/123", description=JD):
    return jobs.insert_job({"source": "manual", "company": company, "title": title, "location": "Pune",
                            "url": url, "apply_url": url, "description": description}, load_profile())


# ---------------- apply queue ----------------
def test_queue_only_accepts_auto_apply_jobs(sandbox):
    ok = add_job()
    manual = add_job(title="Other", url="https://www.linkedin.com/jobs/view/1")
    apply_queue.add(ok)
    with pytest.raises(ValueError, match="already in the queue"):
        apply_queue.add(ok)
    with pytest.raises(ValueError, match="can't be applied to automatically"):
        apply_queue.add(manual)
    assert [r["job_id"] for r in apply_queue.list_queue()] == [ok]


def test_queue_waits_for_hours_pause_and_limits(sandbox):
    cfg = load_config()
    cfg["queue"].update({"paused": False, "start_hour": 9, "end_hour": 21, "max_per_day": 1, "min_gap_minutes": 10})
    noon = datetime.now().astimezone().replace(hour=12, minute=0)
    assert apply_queue.why_waiting(cfg, noon) is None
    assert "outside your hours" in apply_queue.why_waiting(cfg, noon.replace(hour=23))
    cfg["queue"]["paused"] = True
    assert "paused" in apply_queue.why_waiting(cfg, noon)
    cfg["queue"]["paused"] = False
    job = add_job()
    with db.connect() as conn:   # pretend one apply already started a minute ago
        conn.execute("INSERT INTO apply_queue(job_id, status, added_at, started_at) VALUES(?, 'done', ?, ?)",
                     (job, db.now(), (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()))
    assert "limit" in apply_queue.why_waiting(cfg, datetime.now().astimezone().replace(hour=12))


def test_queue_tick_starts_next_and_closes_finished(sandbox, monkeypatch):
    cfg = load_config()
    cfg["queue"].update({"start_hour": 0, "end_hour": 24, "min_gap_minutes": 0})
    job = add_job()
    apply_queue.add(job)
    started = []

    def fake_start(job_id, base_url, from_queue=False):
        assert from_queue is True
        started.append(job_id)
        with db.connect() as conn:
            cur = conn.execute("INSERT INTO applications(job_id, method, status, created_at, updated_at) "
                               "VALUES(?, 'lever_form', 'filling', ?, ?)", (job_id, db.now(), db.now()))
        return {"id": cur.lastrowid}

    monkeypatch.setattr(apply_queue.runner, "start_apply", fake_start)
    r = apply_queue.tick(cfg, "http://127.0.0.1:8765/")
    assert started == [job] and r["started"]["id"] == job
    assert apply_queue.list_queue()[0]["status"] == "running"
    with db.connect() as conn:
        conn.execute("UPDATE applications SET status = 'submitted'")
    apply_queue.tick(cfg, "http://127.0.0.1:8765/")
    with db.connect() as conn:
        assert conn.execute("SELECT status FROM apply_queue").fetchone()[0] == "done"


# ---------------- outbox ----------------
def test_find_emails_skips_noreply_and_privacy():
    assert outreach.find_emails(JD + " noreply@acme.example.org") == ["careers@acme.example.org"]


@pytest.fixture
def fake_resume(sandbox, monkeypatch):
    pdf = sandbox / "output" / "resumes" / "r.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    # No real resume row is needed for these tests; id None = "unknown resume"
    resume = {"id": None, "approved": 1, "cover_note": "Dear Hiring Team,\n\nI'd like to apply.", "pdf_path": str(pdf)}
    monkeypatch.setattr(outreach, "latest_resume", lambda job_id: resume)
    monkeypatch.setattr(outreach, "build_resume", lambda job_id: resume)
    return resume


def test_email_is_only_drafted_until_send_is_clicked(sandbox, fake_resume):
    job = add_job(url="https://acme.example.org/careers/1")
    d = outreach.draft_for_job(job)
    assert d["status"] == "draft" and d["to_addr"] == "careers@acme.example.org" and d["attach_path"]
    assert "Best regards" in d["body"] and "Priya Sharma" in d["body"]
    with pytest.raises(outreach.OutreachError, match="already"):
        outreach.draft_for_job(job)

    cfg = load_config()
    with pytest.raises(outreach.OutreachError, match="turned off"):
        outreach.send(d["id"], cfg, transport=lambda c, m: None)
    cfg["outreach"]["enabled"] = True
    cfg["email_code"].update({"address": "me@example.com", "app_password": "abcd efgh"})
    sent_msgs = []
    r = outreach.send(d["id"], cfg, transport=lambda c, m: sent_msgs.append(m))
    assert r["status"] == "sent" and r["message_id"]
    msg = sent_msgs[0]
    assert msg["To"] == "careers@acme.example.org" and any(p.get_filename() == "r.pdf" for p in msg.iter_attachments())
    assert jobs.get_job(job)["stage"] == "applied"                 # an emailed application counts as applied
    with pytest.raises(outreach.OutreachError, match="already sent"):
        outreach.send(d["id"], cfg, transport=lambda c, m: None)


def test_daily_email_limit(sandbox, fake_resume):
    cfg = load_config()
    cfg["outreach"].update({"enabled": True, "max_per_day": 1})
    cfg["email_code"].update({"address": "me@example.com", "app_password": "x"})
    a = outreach.draft_for_job(add_job(title="A", url="https://x.example/1"))
    b = outreach.draft_for_job(add_job(title="B", url="https://x.example/2"))
    outreach.send(a["id"], cfg, transport=lambda c, m: None)
    with pytest.raises(outreach.OutreachError, match="Daily limit"):
        outreach.send(b["id"], cfg, transport=lambda c, m: None)


def test_followup_drafted_after_n_days(sandbox, fake_resume):
    cfg = load_config()
    cfg["outreach"]["followup_after_days"] = 7
    d = outreach.draft_for_job(add_job(url="https://x.example/1"))
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    with db.connect() as conn:
        conn.execute("UPDATE outbox SET status = 'sent', sent_at = ?, message_id = '<m1@x>' WHERE id = ?", (old, d["id"]))
    assert outreach.create_followup_drafts(cfg) == 1
    assert outreach.create_followup_drafts(cfg) == 0               # only one follow-up per email
    f = [m for m in outreach.list_outbox() if m["kind"] == "followup"][0]
    assert f["status"] == "draft" and f["subject"].startswith("Re: ") and f["parent_id"] == d["id"]


# ---------------- events ----------------
RSS = """<rss version="2.0"><channel><title>Hacks</title>
<item><title>Smart India Hackathon</title><link>https://example.org/sih</link><pubDate>Mon, 15 Dec 2031 09:00:00 +0530</pubDate>
<description>Big hackathon</description></item>
<item><title>Walk-in drive for freshers</title><link>https://example.org/walkin</link></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>PyCon meetup</title>
<link href="https://example.org/py"/><updated>2031-12-20T10:00:00Z</updated></entry></feed>"""


def test_feeds_are_parsed():
    items = happenings.parse_feed(RSS)
    assert items[0]["title"] == "Smart India Hackathon" and items[0]["date"] == "2031-12-15"
    assert happenings.parse_feed(ATOM)[0] == {"title": "PyCon meetup", "url": "https://example.org/py",
                                              "date": "2031-12-20", "summary": ""}


def test_events_board(sandbox):
    assert happenings.add("Smart India Hackathon", starts_on="2031-12-15")
    assert happenings.add("Smart India Hackathon", starts_on="2031-12-15") is None      # no duplicates
    happenings.add("Old walk-in drive", starts_on="2020-01-01")
    happenings.add("Some meetup")                                                        # no date yet
    up = happenings.list_events("upcoming")
    assert [e["title"] for e in up] == ["Smart India Hackathon", "Some meetup"]
    assert up[0]["kind"] == "hackathon"
    assert happenings.list_events("past")[0]["kind"] == "walk-in"
    with pytest.raises(ValueError):
        happenings.add("Bad date", starts_on="15/12/2031")


# ---------------- brief + coach ----------------
def test_brief_without_ai(sandbox):
    cfg = load_config()
    save_config(cfg)
    b = brief.build_brief(add_job())
    assert "3+ years" in b["experience"]
    labels = [w["label"] for w in b["watch_out"]]
    assert labels[0] == "Deal-breaker" and "Shift" in labels       # the demo profile lists "night shift"
    assert "Fit" in brief.as_text(b)


def test_coach_without_ai_uses_real_facts(sandbox):
    c = coach.coach("Tell us about a time you made a service faster with Redis")
    assert c["used_ai"] is False
    assert any("Redis" in f for f in c["facts"])                   # a real bullet from the profile
    with pytest.raises(ValueError):
        coach.coach("hi")


# ---------------- usage + digest ----------------
def test_usage_report(sandbox):
    today = date.today().isoformat()
    with db.connect() as conn:
        for ok in (1, 1, 0):
            conn.execute("INSERT INTO ai_usage(day, provider, ok, seconds, chars_in, chars_out, tokens_in, tokens_out, "
                         "cost_usd, created_at) VALUES(?, 'claude_code', ?, 2, 100, 50, 1000, 200, 0.01, ?)", (today, ok, db.now()))
    rep = usage.report()
    assert rep["today"][0]["calls"] == 3 and rep["today"][0]["failed"] == 1
    assert "claude_code: 3 calls (1 failed)" in usage.as_text(rep)


def test_digest_mentions_best_matches_and_queue(sandbox):
    job = add_job(description="Requirements:\n- Python\n- FastAPI\n- PostgreSQL\n- Docker\n- AWS\n- Redis")
    text = digest.digest_text()
    assert "Applied today" in text and "Queue: 0 waiting" in text
    if jobs.get_job(job)["fit_label"] == "fit":
        assert f"#{job}" in text
    json.dumps(text)                                               # plain text, safe to send anywhere
