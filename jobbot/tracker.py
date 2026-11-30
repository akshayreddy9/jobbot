"""Today tab, tracker statistics and CSV export (Phase 5)."""
import csv
import io
import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import db

FOLLOW_UP_DAYS = 7


def _local_date(iso: str | None) -> date | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso).astimezone().date()
    except ValueError:
        return None


def _applied_dates(conn) -> dict[int, str]:
    """job_id -> when it was first applied (from the event log).
    Moving a job straight to interview/offer also counts (you must have applied somewhere)."""
    out: dict[int, str] = {}
    for r in conn.execute("SELECT job_id, kind, data, created_at FROM events WHERE job_id IS NOT NULL "
                          "AND kind IN ('applied', 'stage_changed') ORDER BY id"):
        if r["kind"] == "stage_changed" and json.loads(r["data"] or "{}").get("to") not in ("applied", "interview", "offer"):
            continue
        out.setdefault(r["job_id"], r["created_at"])
    return out


def _reached_interview(conn) -> set[int]:
    jobs = set()
    for r in conn.execute("SELECT job_id, data FROM events WHERE kind = 'stage_changed' AND job_id IS NOT NULL"):
        if json.loads(r["data"] or "{}").get("to") in ("interview", "offer"):
            jobs.add(r["job_id"])
    jobs |= {r[0] for r in conn.execute("SELECT id FROM jobs WHERE stage IN ('interview', 'offer')")}
    return jobs


def today(daily_target: int) -> dict:
    with db.connect() as conn:
        applied = _applied_dates(conn)
        today_count = sum(1 for d in applied.values() if _local_date(d) == date.today())
        do_next = [dict(r) for r in conn.execute(
            """SELECT j.id, j.company, j.title, j.location, j.fit_score, j.fit_label, j.posted_at, j.stage,
                      (SELECT id FROM resumes r WHERE r.job_id = j.id ORDER BY version DESC LIMIT 1) AS resume_id
               FROM jobs j WHERE j.stage IN ('new', 'ready') AND j.fit_label IN ('fit', 'stretch')
               ORDER BY (j.stage = 'ready') DESC, j.fit_score DESC, j.posted_at DESC LIMIT 10""")]
        cutoff = (datetime.now(timezone.utc) - timedelta(days=FOLLOW_UP_DAYS)).isoformat()
        follow_ups = [dict(r) for r in conn.execute(
            """SELECT j.id, j.company, j.title, j.stage_changed_at,
                      (SELECT MAX(created_at) FROM events e WHERE e.job_id = j.id) AS last_update
               FROM jobs j WHERE j.stage = 'applied'""")]
    follow_ups = [f for f in follow_ups if (f["last_update"] or f["stage_changed_at"]) < cutoff]
    for f in follow_ups:
        d = _local_date(f["last_update"] or f["stage_changed_at"])
        f["days"] = (date.today() - d).days if d else None
    return {"applied_today": today_count, "daily_target": daily_target, "do_next": do_next, "follow_ups": follow_ups}


def stats() -> dict:
    with db.connect() as conn:
        applied = _applied_dates(conn)
        applied_ids = set(applied) | {r[0] for r in conn.execute("SELECT id FROM jobs WHERE stage IN ('applied','interview','offer')")}
        interviews = _reached_interview(conn) & applied_ids
        jobs = {r["id"]: dict(r) for r in conn.execute("SELECT id, playbook FROM jobs")}
        template_for: dict[int, str] = {}
        for r in conn.execute("""SELECT j.id AS job_id,
                     COALESCE((SELECT r.template FROM applications a JOIN resumes r ON r.id = a.resume_id
                               WHERE a.job_id = j.id ORDER BY a.id DESC LIMIT 1),
                              (SELECT template FROM resumes r WHERE r.job_id = j.id ORDER BY version DESC LIMIT 1)) AS template
                     FROM jobs j"""):
            template_for[r["job_id"]] = r["template"] or "none"

    # applications per week (last 8 weeks, Monday-start)
    monday = date.today() - timedelta(days=date.today().weekday())
    weeks = [monday - timedelta(weeks=i) for i in range(7, -1, -1)]
    per_week = {w.isoformat(): 0 for w in weeks}
    for d in applied.values():
        ld = _local_date(d)
        if ld:
            wk = (ld - timedelta(days=ld.weekday())).isoformat()
            if wk in per_week:
                per_week[wk] += 1

    def rate_table(key_of) -> list[dict]:
        groups = defaultdict(lambda: [0, 0])
        for jid in applied_ids:
            k = key_of(jid) or "unknown"
            groups[k][0] += 1
            groups[k][1] += jid in interviews
        return sorted(({"name": k, "applied": a, "interviews": i, "rate": round(100 * i / a) if a else 0}
                       for k, (a, i) in groups.items()), key=lambda x: -x["applied"])

    total = len(applied_ids)
    return {
        "applied_total": total,
        "interviews_total": len(interviews),
        "interview_rate": round(100 * len(interviews) / total) if total else 0,
        "per_week": [{"week": k, "count": v} for k, v in per_week.items()],
        "by_playbook": rate_table(lambda j: (jobs.get(j) or {}).get("playbook")),
        "by_template": rate_table(lambda j: template_for.get(j)),
    }


def export_csv() -> str:
    with db.connect() as conn:
        applied = _applied_dates(conn)
        rows = [dict(r) for r in conn.execute(
            """SELECT j.*, (SELECT pdf_path FROM resumes r WHERE r.job_id = j.id ORDER BY version DESC LIMIT 1) AS resume_pdf,
                      (SELECT ats_score FROM resumes r WHERE r.job_id = j.id ORDER BY version DESC LIMIT 1) AS ats_score
               FROM jobs j ORDER BY j.updated_at DESC""")]
    cols = ["company", "title", "location", "stage", "fit_score", "fit_label", "playbook", "source", "url",
            "posted_at", "applied_at", "resume_pdf", "ats_score", "notes"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        r["applied_at"] = (applied.get(r["id"]) or "")[:10]
        w.writerow(r)
    return buf.getvalue()
