"""Application emails to HR / recruiters (the Outbox).

How it works:
  * JobBot DRAFTS an email for a job: your cover note + your tailored resume PDF attached,
    to an address written in the job posting (or one you type in).
  * Nothing is sent until YOU click Send (in the dashboard or on Telegram). Hard rule 2.
  * After N days without a reply, JobBot drafts ONE polite follow-up, which you also send yourself.
  * Replies are noticed by looking (read-only) for emails FROM the people you wrote to.

It uses the same email address + app password as Settings -> Email, over SMTP (sending) and IMAP (replies).
A daily limit keeps your Gmail account from being flagged as spam.
"""
import imaplib
import logging
import re
import smtplib
import ssl
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from . import db
from .apply import email_code
from .jobs import get_job, set_stage
from .profile import load_profile
from .resume.builder import build_resume, latest_resume

log = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Addresses that are never the right place for an application
SKIP_ADDR = re.compile(r"^(no-?reply|do-?not-?reply|privacy|legal|security|abuse|support|accommodations?|"
                       r"dataprotection|gdpr|press|media|investors?|unsubscribe)@|@(example|sentry|email)\.(com|io)$", re.I)


class OutreachError(Exception):
    """A problem the user can fix. The message is shown in the dashboard / Telegram."""


def settings(cfg: dict) -> dict:
    return cfg.get("outreach") or {}


def find_emails(text: str) -> list[str]:
    """Email addresses written in a job posting that look like places to apply."""
    out = []
    for addr in EMAIL_RE.findall(text or ""):
        addr = addr.strip(".").lower()
        if not SKIP_ADDR.search(addr) and addr not in out:
            out.append(addr)
    return out


def _row(outbox_id: int) -> dict:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM outbox WHERE id = ?", (outbox_id,)).fetchone()
    if not row:
        raise LookupError("That email isn't in the outbox any more.")
    return dict(row)


def list_outbox(status: str | None = None) -> list[dict]:
    sql = """SELECT o.*, j.title, j.company FROM outbox o LEFT JOIN jobs j ON j.id = o.job_id"""
    args = []
    if status:
        sql += " WHERE o.status = ?"
        args.append(status)
    sql += " ORDER BY CASE o.status WHEN 'draft' THEN 0 ELSE 1 END, o.id DESC LIMIT 300"
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def _signature(profile: dict) -> str:
    links = profile.get("links") or {}
    parts = [str(profile.get("name") or ""), str(profile.get("phone") or ""), str(profile.get("email") or "")]
    parts += [str(v) for v in links.values() if v] if isinstance(links, dict) else []
    return "\n".join(p for p in parts if p)


def draft_for_job(job_id: int, to: str | None = None) -> dict:
    """Create a draft application email for a job. Nothing is sent."""
    job = get_job(job_id)
    to = (to or "").strip().lower()
    if not to:
        found = find_emails(job.get("description", ""))
        if not found:
            raise OutreachError("No email address in this job posting. Type the HR / recruiter email address.")
        to = found[0]
    if not EMAIL_RE.fullmatch(to):
        raise OutreachError(f"'{to}' doesn't look like an email address.")
    with db.connect() as conn:
        dup = conn.execute("SELECT id FROM outbox WHERE job_id = ? AND to_addr = ? AND kind = 'initial' "
                           "AND status != 'discarded'", (job_id, to)).fetchone()
    if dup:
        raise OutreachError("There is already an email to this address for this job in the Outbox.")

    profile = load_profile()
    latest = latest_resume(job_id)
    resume = latest if latest and latest["approved"] else build_resume(job_id)
    note = (resume.get("cover_note") or "").strip()
    if not re.match(r"(dear|hi|hello)\b", note, re.I):
        note = "Dear Hiring Team,\n\n" + note
    # The cover note may already end with a sign-off; replace it with a full signature
    note = re.sub(r"\n\s*(thank you[^\n]*|best regards|regards|sincerely)[,]?\s*\n[^\n]*$", "", note, flags=re.I).rstrip()
    body = f"{note}\n\nMy resume is attached.\n\nBest regards,\n{_signature(profile)}"
    subject = f"Application: {job['title']} - {profile.get('name', '')}".strip(" -")
    with db.connect() as conn:
        cur = conn.execute("INSERT INTO outbox(job_id, kind, to_addr, subject, body, attach_path, created_at) "
                           "VALUES(?, 'initial', ?, ?, ?, ?, ?)",
                           (job_id, to, subject, body, resume.get("pdf_path"), db.now()))
        new_id = cur.lastrowid
    db.log_event("email_drafted", f"Email drafted to {to}", job_id=job_id)
    return _row(new_id)


def update_draft(outbox_id: int, to: str | None = None, subject: str | None = None, body: str | None = None) -> dict:
    r = _row(outbox_id)
    if r["status"] != "draft":
        raise OutreachError("Only drafts can be edited.")
    to = (to if to is not None else r["to_addr"]).strip().lower()
    if not EMAIL_RE.fullmatch(to):
        raise OutreachError(f"'{to}' doesn't look like an email address.")
    with db.connect() as conn:
        conn.execute("UPDATE outbox SET to_addr = ?, subject = ?, body = ? WHERE id = ?",
                     (to, subject if subject is not None else r["subject"], body if body is not None else r["body"], outbox_id))
    return _row(outbox_id)


def discard(outbox_id: int) -> None:
    r = _row(outbox_id)
    if r["status"] != "draft":
        raise OutreachError("Only drafts can be discarded.")
    with db.connect() as conn:
        conn.execute("UPDATE outbox SET status = 'discarded' WHERE id = ?", (outbox_id,))


def sent_today() -> int:
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM outbox WHERE status IN ('sent', 'replied') AND sent_at >= ?",
                            (datetime.combine(date.today(), datetime.min.time()).astimezone(timezone.utc).isoformat(),)
                            ).fetchone()[0]


def _smtp_send(cfg: dict, msg: EmailMessage) -> None:
    creds = email_code.settings(cfg)
    if not (creds.get("address") and creds.get("app_password")):
        raise OutreachError("Set up your email address and app password in Settings -> Email first.")
    server = (settings(cfg).get("smtp_server") or "smtp.gmail.com").strip()
    try:
        with smtplib.SMTP_SSL(server, 465, context=ssl.create_default_context(), timeout=30) as s:
            s.login(creds["address"].strip(), re.sub(r"\s+", "", creds["app_password"]))
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise OutreachError("Email login failed. Check the app password in Settings -> Email.") from e
    except (smtplib.SMTPException, OSError) as e:
        raise OutreachError(f"Couldn't send the email: {e}") from e


def send(outbox_id: int, cfg: dict, transport=None) -> dict:
    """Send ONE draft. Only ever called because the user clicked Send. `transport` is for tests."""
    r = _row(outbox_id)
    if r["status"] != "draft":
        raise OutreachError("This email was already sent or discarded.")
    s = settings(cfg)
    if not s.get("enabled"):
        raise OutreachError("Sending emails is turned off. Turn it on in Settings → Apply queue & automatic work → Outbox.")
    limit = int(s.get("max_per_day") or 15)
    if sent_today() >= limit:
        raise OutreachError(f"Daily limit reached ({limit} emails). This keeps your email account safe; try tomorrow.")
    creds = email_code.settings(cfg)
    msg = EmailMessage()
    msg["From"] = creds.get("address", "").strip()
    msg["To"] = r["to_addr"]
    msg["Subject"] = r["subject"]
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(msg["From"].split("@")[-1] or "jobbot.local"))
    if r["kind"] == "followup" and r["parent_id"]:
        parent = _row(r["parent_id"])
        if parent.get("message_id"):
            msg["In-Reply-To"] = parent["message_id"]
            msg["References"] = parent["message_id"]
    msg.set_content(r["body"])
    if r["attach_path"] and Path(r["attach_path"]).exists():
        p = Path(r["attach_path"])
        msg.add_attachment(p.read_bytes(), maintype="application", subtype="pdf", filename=p.name)
    try:
        (transport or _smtp_send)(cfg, msg)
    except OutreachError as e:
        with db.connect() as conn:
            conn.execute("UPDATE outbox SET error = ? WHERE id = ?", (str(e), outbox_id))
        raise
    with db.connect() as conn:
        conn.execute("UPDATE outbox SET status = 'sent', sent_at = ?, message_id = ?, error = NULL WHERE id = ?",
                     (db.now(), msg["Message-ID"], outbox_id))
    db.log_event("email_sent", f"{'Follow-up' if r['kind'] == 'followup' else 'Application email'} sent to {r['to_addr']}",
                 job_id=r["job_id"])
    if r["kind"] == "initial" and r["job_id"]:
        _record_application(r)
    return _row(outbox_id)


def _record_application(r: dict) -> None:
    """An emailed application counts as applied (tracker, Today, stats)."""
    job = get_job(r["job_id"])
    resume = latest_resume(r["job_id"])
    now = db.now()
    with db.connect() as conn:
        conn.execute("INSERT INTO applications(job_id, resume_id, method, status, applied_at, created_at, updated_at) "
                     "VALUES(?, ?, 'email', 'marked_applied', ?, ?, ?)",
                     (r["job_id"], resume["id"] if resume else None, now, now, now))
    if job["stage"] in ("new", "ready"):
        set_stage(r["job_id"], "applied")


def create_followup_drafts(cfg: dict) -> int:
    """Draft one follow-up for each application email with no reply after N days. Returns how many."""
    days = int(settings(cfg).get("followup_after_days") or 0)
    if days <= 0:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    profile = load_profile()
    made = 0
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            """SELECT o.*, j.stage, j.title FROM outbox o LEFT JOIN jobs j ON j.id = o.job_id
               WHERE o.kind = 'initial' AND o.status = 'sent' AND o.sent_at < ?
                 AND NOT EXISTS (SELECT 1 FROM outbox f WHERE f.parent_id = o.id)""", (cutoff,))]
    for r in rows:
        if r.get("stage") in ("interview", "offer", "rejected", "closed"):
            continue                        # the tracker already shows an answer
        body = (f"Dear Hiring Team,\n\nI hope you're well. I wanted to follow up on my application for the "
                f"{r.get('title') or 'role'} position, which I sent on {r['sent_at'][:10]}. I'm still very interested "
                f"and would be glad to share anything else that helps.\n\nThank you for your time.\n\n"
                f"Best regards,\n{_signature(profile)}")
        subject = r["subject"] if r["subject"].lower().startswith("re:") else f"Re: {r['subject']}"
        with db.connect() as conn:
            conn.execute("INSERT INTO outbox(job_id, kind, parent_id, to_addr, subject, body, created_at) "
                         "VALUES(?, 'followup', ?, ?, ?, ?, ?)",
                         (r["job_id"], r["id"], r["to_addr"], subject, body, db.now()))
        made += 1
    return made


def check_replies(cfg: dict) -> list[dict]:
    """Look (read-only) for emails FROM the people we wrote to. Marks them 'replied'. Returns the new replies."""
    if not settings(cfg).get("check_replies", True) or not email_code.has_login(cfg):
        return []
    since = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    with db.connect() as conn:
        sent = [dict(r) for r in conn.execute(
            "SELECT o.*, j.company, j.title FROM outbox o LEFT JOIN jobs j ON j.id = o.job_id "
            "WHERE o.status = 'sent' AND o.sent_at >= ?", (since,))]
    if not sent:
        return []
    found = []
    box = email_code._connect(email_code.settings(cfg))
    try:
        if box.select("INBOX", readonly=True)[0] != "OK":
            return []
        for r in sent:
            day = datetime.fromisoformat(r["sent_at"]).strftime("%d-%b-%Y")
            try:
                status, data = box.search(None, "FROM", f'"{r["to_addr"]}"', "SINCE", day)
            except imaplib.IMAP4.error:
                continue
            if status == "OK" and data and data[0]:
                with db.connect() as conn:
                    # Mark this email and the rest of its thread as replied
                    conn.execute("UPDATE outbox SET status = 'replied', replied_at = ? WHERE status = 'sent' AND "
                                 "(id = ? OR parent_id = ? OR id = ?)", (db.now(), r["id"], r["id"], r["parent_id"] or -1))
                db.log_event("email_reply", f"Reply received from {r['to_addr']}", job_id=r["job_id"],
                             data={"outbox_id": r["id"]})
                found.append(r)
    finally:
        email_code._logout(box)
    return found


def as_text(rows: list[dict]) -> str:
    if not rows:
        return "Outbox is empty."
    return "\n".join(f"#{r['id']} [{r['status']}] {r['kind']} → {r['to_addr']} · {r.get('title') or ''} {r.get('company') or ''}"
                     for r in rows[:15])


def summary() -> dict:
    with db.connect() as conn:
        counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM outbox GROUP BY status")}
    return {"counts": counts, "sent_today": sent_today()}
