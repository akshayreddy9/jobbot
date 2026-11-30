"""The apply queue: jobs YOU approved are applied to one at a time, spread through the day.

Adding a job to the queue is your OK to apply to it (hard rule 2). The scheduler then starts the
next one when: nothing else is being applied to, the queue isn't paused, it's within your hours,
enough minutes passed since the last one, and today's limit isn't reached.
Each apply still stops for anything it can't answer, for captchas and for emailed codes, and
(in "confirm" mode) asks you before the final submit - on Telegram that's one tap.
"""
import logging
from datetime import date, datetime, timedelta, timezone

from . import db
from .apply import runner
from .jobs import get_job

log = logging.getLogger(__name__)
FINISHED_APP = {"submitted", "marked_applied", "cancelled", "failed"}


def settings(cfg: dict) -> dict:
    return cfg.get("queue") or {}


def add(job_id: int) -> dict:
    job = get_job(job_id)
    url = job.get("apply_url") or job.get("url") or ""
    demo_link = url.startswith("/demo-form/")
    if not demo_link and not runner.form_type(url):
        raise ValueError("This job can't be applied to automatically (it isn't a Greenhouse or Lever form). "
                         "Use 'Apply (manual)' or email the recruiter from the Outbox instead.")
    if job["stage"] in ("applied", "interview", "offer", "rejected", "closed"):
        raise ValueError("You've already applied to this job.")
    with db.connect() as conn:
        row = conn.execute("SELECT status FROM apply_queue WHERE job_id = ?", (job_id,)).fetchone()
        if row and row["status"] in ("queued", "running"):
            raise ValueError("This job is already in the queue.")
        conn.execute("INSERT INTO apply_queue(job_id, status, added_at) VALUES(?, 'queued', ?) "
                     "ON CONFLICT(job_id) DO UPDATE SET status = 'queued', added_at = excluded.added_at, "
                     "application_id = NULL, note = '', started_at = NULL, finished_at = NULL", (job_id, db.now()))
    db.log_event("queued", "Added to the apply queue", job_id=job_id)
    return {"ok": True}


def remove(job_id: int) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE apply_queue SET status = 'removed' WHERE job_id = ? AND status = 'queued'", (job_id,))


def list_queue(include_finished: bool = False) -> list[dict]:
    sql = """SELECT q.*, j.title, j.company, j.fit_score, j.fit_label, a.status AS app_status
             FROM apply_queue q JOIN jobs j ON j.id = q.job_id LEFT JOIN applications a ON a.id = q.application_id"""
    if not include_finished:
        sql += " WHERE q.status IN ('queued', 'running')"
    sql += " ORDER BY CASE q.status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, q.id DESC LIMIT 200"
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(sql)]
    # queued items in the order they will run (oldest first)
    running = [r for r in rows if r["status"] == "running"]
    queued = sorted([r for r in rows if r["status"] == "queued"], key=lambda r: r["id"])
    return running + queued + [r for r in rows if r["status"] not in ("running", "queued")]


def _started_today() -> int:
    start = datetime.combine(date.today(), datetime.min.time()).astimezone(timezone.utc).isoformat()
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM apply_queue WHERE started_at >= ?", (start,)).fetchone()[0]


def _last_finished() -> datetime | None:
    with db.connect() as conn:
        row = conn.execute("SELECT MAX(COALESCE(finished_at, started_at)) FROM apply_queue WHERE started_at IS NOT NULL").fetchone()
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def status(cfg: dict) -> dict:
    s = settings(cfg)
    return {"paused": bool(s.get("paused")), "queued": len([r for r in list_queue() if r["status"] == "queued"]),
            "started_today": _started_today(), "max_per_day": int(s.get("max_per_day") or 20),
            "hours": f"{int(s.get('start_hour', 9)):02d}:00-{int(s.get('end_hour', 21)):02d}:00"}


def why_waiting(cfg: dict, now: datetime | None = None) -> str | None:
    """None if the next queued job may start now, otherwise a short reason."""
    s = settings(cfg)
    now = now or datetime.now().astimezone()
    if s.get("paused"):
        return "the queue is paused"
    if not (int(s.get("start_hour", 9)) <= now.hour < int(s.get("end_hour", 21))):
        return f"outside your hours ({int(s.get('start_hour', 9)):02d}:00-{int(s.get('end_hour', 21)):02d}:00)"
    if _started_today() >= int(s.get("max_per_day") or 20):
        return "today's limit is reached"
    last = _last_finished()
    gap = timedelta(minutes=int(s.get("min_gap_minutes") or 10))
    if last and now - last < gap:
        mins = int((gap - (now - last)).total_seconds() // 60) + 1
        return f"waiting {mins} more minute(s) between applications"
    if any(sess.is_alive() for sess in runner.SESSIONS.values()):
        return "another application is in progress"
    return None


def tick(cfg: dict, base_url: str) -> dict | None:
    """Called by the scheduler every few seconds. Finishes running items and maybe starts the next one.
    Returns {'started': job} when an apply was started."""
    # 1) close items whose application has ended
    with db.connect() as conn:
        running = [dict(r) for r in conn.execute(
            "SELECT q.*, a.status AS app_status FROM apply_queue q LEFT JOIN applications a ON a.id = q.application_id "
            "WHERE q.status = 'running'")]
    for r in running:
        if r["app_status"] in FINISHED_APP or r["application_id"] is None:
            ok = r["app_status"] in ("submitted", "marked_applied")
            with db.connect() as conn:
                conn.execute("UPDATE apply_queue SET status = ?, finished_at = ? WHERE id = ?",
                             ("done" if ok else "failed", db.now(), r["id"]))
    # 2) jobs applied to in the meantime (e.g. by clicking Apply) are done: never apply twice
    with db.connect() as conn:
        conn.execute("""UPDATE apply_queue SET status = 'done', note = 'already applied', finished_at = ?
                        WHERE status = 'queued' AND job_id IN (SELECT id FROM jobs WHERE stage IN
                        ('applied', 'interview', 'offer', 'rejected', 'closed'))""", (db.now(),))
    # 3) start the next one?
    if why_waiting(cfg):
        return None
    with db.connect() as conn:
        nxt = conn.execute("SELECT * FROM apply_queue WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
    if not nxt:
        return None
    job_id = nxt["job_id"]
    try:
        app = runner.start_apply(job_id, base_url, from_queue=True)
    except Exception as e:                  # e.g. the resume couldn't be built (AI limit)
        log.warning("queue: could not start job %s: %s", job_id, e)
        with db.connect() as conn:
            conn.execute("UPDATE apply_queue SET status = 'failed', note = ?, started_at = ?, finished_at = ? WHERE id = ?",
                         (str(e)[:300], db.now(), db.now(), nxt["id"]))
        return {"failed": get_job(job_id), "error": str(e)}
    with db.connect() as conn:
        conn.execute("UPDATE apply_queue SET status = 'running', application_id = ?, started_at = ? WHERE id = ?",
                     (app["id"], db.now(), nxt["id"]))
    return {"started": get_job(job_id), "application_id": app["id"]}
