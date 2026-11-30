"""Storing, filtering, de-duplicating and scoring jobs."""
import json
import logging
import re
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import db, paths
from .fetchers import BOARD_FETCHERS, fetch_all
from .location import canonical_country, detect, open_to_country
from .playbooks import classify_title, get_playbook, load_playbooks, pick_playbook
from .scoring import score_job
from .skills import build_vocabulary

log = logging.getLogger(__name__)

# Sites whose terms forbid bots: JobBot never automates them (hard rule 3)
BLOCKED_HOSTS = ("linkedin.", "naukri.", "indeed.", "glassdoor.", "monster.", "foundit.", "shine.com", "instahyre.")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def dedupe_key(company: str, title: str, location: str) -> str:
    """'Acme Inc.', 'Sr. Python Dev', 'Bengaluru' -> 'acme inc|sr python dev|bengaluru'."""
    return "|".join(_norm(x) for x in (company, title, location))


def is_blocked_site(url: str) -> bool:
    host = urlparse(url or "").netloc.lower()
    return any(b in host for b in BLOCKED_HOSTS)


# ---------- understanding a job's location and role type ----------
def annotate(job: dict) -> dict:
    """Add job["_loc"] (remote / countries / regions, see location.detect) and job["category"] (role type)."""
    if "_loc" not in job:
        info = job.get("location_info")
        if isinstance(info, str):
            info = json.loads(info or "{}")
        if info and "countries" in info:
            job["_loc"] = {**info, "remote": bool(job.get("remote"))}
        else:
            job["_loc"] = detect(job.get("location", ""), job.get("title", ""), job.get("remote_flag"),
                                 job.get("extra_countries"), job.get("description", ""))
    if not job.get("category"):
        job["category"] = classify_title(job.get("title", ""))
    return job


def _word_in(word: str, text: str) -> bool:
    """'intern' matches 'Intern' and 'Internship' but not 'Internal' or 'International'."""
    return re.search(r"(?<![a-z0-9])" + re.escape(word.lower()) + r"(s|ship|ships)?(?![a-z0-9])", text) is not None


CITY_ALIASES = {"bengaluru": "bangalore", "bangalore": "bengaluru", "gurugram": "gurgaon", "gurgaon": "gurugram",
                "mumbai": "bombay", "chennai": "madras"}


# ---------- filters ----------
def passes_filters(job: dict, cfg: dict, profile: dict) -> tuple[bool, str]:
    """Does a fetched job match the user's filters? Returns (ok, reason it was dropped)."""
    f = cfg.get("filters") or {}
    annotate(job)
    title = (job.get("title") or "").lower()
    loc_text = (job.get("location") or "").lower()
    loc = job["_loc"]

    for word in f.get("exclude_words") or []:
        if str(word).strip() and _word_in(str(word).strip(), title):
            return False, f"title contains '{word}'"

    # Role: a chosen category (e.g. "frontend-developer") OR a title keyword / preferred role
    categories = f.get("categories") or []
    keywords = [str(k).lower() for k in (f.get("title_keywords") or ([] if categories else profile.get("preferred_roles")) or [])]
    if categories or keywords:
        ok = bool(categories) and job["category"] in categories
        for k in keywords:
            words = [w for w in k.split() if len(w) > 2]
            if k in title or (words and all(w in title for w in words)):
                ok = True
                break
        if not ok:
            return False, "title doesn't match your roles"

    # Remote: include (default) | only | exclude
    remote_mode = f.get("remote", "include")
    if remote_mode == "only" and not loc["remote"]:
        return False, "not remote"
    if remote_mode == "exclude" and loc["remote"]:
        return False, "remote"

    # Places: countries (from the Countries filter, or country names among your locations) and cities
    raw_places = [str(p).strip() for p in (f.get("locations") or profile.get("preferred_cities") or []) if str(p).strip()]
    countries = {c for c in (canonical_country(x) for x in list(f.get("countries") or []) + raw_places) if c}
    cities = [p.lower() for p in raw_places if not canonical_country(p) and p.lower() != "remote"]
    if loc["remote"] and remote_mode != "exclude":
        # For a remote job the city doesn't matter, but it must be open to one of your countries
        if countries and not any(open_to_country(loc, c) for c in countries):
            return False, "remote job not open to your countries"
    elif (countries or cities) and loc_text:
        wanted = set(cities) | {CITY_ALIASES[c] for c in cities if c in CITY_ALIASES}
        if not (any(c in loc_text for c in wanted) or (countries & set(loc["countries"]))):
            return False, "location doesn't match"

    days = f.get("posted_within_days")
    if days and job.get("posted_at"):
        try:
            posted = date.fromisoformat(job["posted_at"][:10])
            if posted < date.today() - timedelta(days=int(days)):
                return False, f"older than {days} days"
        except ValueError:
            pass
    return True, ""


# ---------- scoring ----------
def make_vocab(profile: dict):
    """Build the skill vocabulary once and reuse it for many jobs (building it is the slow part)."""
    return build_vocabulary(profile, list(load_playbooks().values()))


def score_for(job: dict, profile: dict, vocab=None) -> dict:
    vocab = vocab or make_vocab(profile)
    pb_name = job.get("playbook") or pick_playbook(job["title"], job.get("description", ""), profile)
    result = score_job(job["title"], job.get("description", ""), profile, get_playbook(pb_name), vocab)
    result["playbook"] = pb_name
    return result


def normalize_apply_url(url: str) -> str:
    """Pasted Greenhouse/Lever links -> the page that actually has the application form."""
    url = (url or "").strip()
    m = re.search(r"greenhouse\.io/([\w-]+)/jobs/(\d+)", url)
    if m:
        return f"https://boards.greenhouse.io/embed/job_app?for={m.group(1)}&token={m.group(2)}"
    m = re.match(r"(https://jobs\.lever\.co/[\w-]+/[\w-]+)/?(\?.*)?$", url)
    if m:
        return m.group(1) + "/apply"
    return url


def _exists(key: str, db_path: Path | None = None) -> bool:
    with db.connect(db_path) as conn:
        return conn.execute("SELECT 1 FROM jobs WHERE dedupe_key = ?", (key,)).fetchone() is not None


# ---------- database ----------
def insert_job(job: dict, profile: dict, db_path: Path | None = None, vocab=None) -> int | None:
    """Add a job unless the same (company, title, location) is already saved. Returns the new id or None."""
    key = dedupe_key(job["company"], job["title"], job.get("location", ""))
    if _exists(key, db_path):          # check first: scoring a duplicate would be wasted work
        return None
    s = score_for(job, profile, vocab)
    annotate(job)
    loc = job["_loc"]
    now = db.now()
    with db.connect(db_path) as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO jobs(source, source_job_id, company, title, location, url, apply_url, description,
                   posted_at, fetched_at, dedupe_key, playbook, fit_score, fit_label, matched_skills, missing_skills,
                   warnings, remote, location_info, category, via, stage, stage_changed_at, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)""",
            (job["source"], job.get("source_job_id"), job["company"], job["title"], job.get("location", ""),
             job.get("url", ""), normalize_apply_url(job.get("apply_url") or job.get("url", "")), job.get("description", ""),
             job.get("posted_at"), now, key, s["playbook"], s["fit_score"], s["fit_label"],
             json.dumps(s["matched_skills"]), json.dumps(s["missing_skills"]), json.dumps(s["warnings"]),
             int(loc["remote"]), json.dumps({k: loc[k] for k in ("hybrid", "countries", "regions", "worldwide")}),
             job["category"], job.get("via") or "", now, now),
        )
        new_id = cur.lastrowid if cur.rowcount else None
    if new_id:
        db.log_event("job_added", f"{job['title']} at {job['company']} ({job['source']})", job_id=new_id, db_path=db_path)
    return new_id


def rescore_all(profile: dict, db_path: Path | None = None) -> int:
    """Recompute fit scores, e.g. after the profile changed."""
    vocab = make_vocab(profile)
    with db.connect(db_path) as conn:
        rows = [dict(r) for r in conn.execute("SELECT id, title, description, playbook FROM jobs")]
        for job in rows:
            s = score_for(job, profile, vocab)
            conn.execute("UPDATE jobs SET fit_score=?, fit_label=?, matched_skills=?, missing_skills=?, warnings=? WHERE id=?",
                         (s["fit_score"], s["fit_label"], json.dumps(s["matched_skills"]),
                          json.dumps(s["missing_skills"]), json.dumps(s["warnings"]), job["id"]))
    return len(rows)


_fetch_lock = threading.Lock()


def fetch_new_jobs(cfg: dict, profile: dict) -> dict:
    """Fetch from all configured companies, filter, de-duplicate and save.
    Only one fetch runs at a time: start-up, the scheduler and the Fetch button used to overlap and download
    everything 2-3 times. A second request while one is running returns straight away with busy=True."""
    if not _fetch_lock.acquire(blocking=False):
        return {"found": 0, "added": 0, "filtered_out": 0, "duplicates": 0, "new_ids": [], "sources": {},
                "reasons": {}, "busy": True,
                "warnings": ["A job fetch is already running. New jobs will appear when it finishes (1-3 minutes)."]}
    try:
        return _fetch_new_jobs(cfg, profile)
    finally:
        _fetch_lock.release()


def _fetch_new_jobs(cfg: dict, profile: dict) -> dict:
    counts: dict = {}
    if paths.DEMO:
        found, warnings = load_demo_jobs(), []
    else:
        sources = cfg.get("job_sources") or {}
        boards = [b for b, on in (sources.get("boards") or {}).items() if on and b in BOARD_FETCHERS and _board_due(b)]
        # Filtering early means SmartRecruiters only downloads descriptions for jobs that match
        found, warnings, counts = fetch_all(sources, boards, prefilter=lambda j: passes_filters(j, cfg, profile)[0])
        for b in boards:
            db.set_setting(f"board_last_fetch:{b}", db.now())
    added, filtered = 0, 0
    new_ids: list[int] = []
    reasons: dict[str, int] = {}            # why jobs were dropped, so the user can loosen the right filter
    vocab = make_vocab(profile)
    for job in found:
        ok, why = passes_filters(job, cfg, profile) if not paths.DEMO else (True, "")
        if not ok:
            filtered += 1
            key = "title contains an excluded word" if why.startswith("title contains") else why
            reasons[key] = reasons.get(key, 0) + 1
            continue
        new_id = insert_job(job, profile, vocab=vocab)
        if new_id:
            added += 1
            new_ids.append(new_id)
    db.set_setting("last_fetch_at", db.now())
    sources = cfg.get("job_sources") or {}
    any_source = any(sources.get(k) for k in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee"))
    if not paths.DEMO and not any_source and not any((sources.get("boards") or {}).values()):
        warnings.append("No job sources set up yet. In Settings → Job sources, click 'Add verified companies' "
                        "or switch on some remote job boards.")
    return {"found": len(found), "added": added, "filtered_out": filtered, "duplicates": len(found) - added - filtered,
            "warnings": warnings, "new_ids": new_ids, "sources": counts,
            "reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1]))}


BOARD_MIN_HOURS = 6     # job boards ask not to be fetched too often (Remotive: max ~4 times a day)


def _board_due(board: str) -> bool:
    last = db.get_setting(f"board_last_fetch:{board}")
    if not last:
        return True
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(last) >= timedelta(hours=BOARD_MIN_HOURS)
    except ValueError:
        return True


def find_by_url(url: str) -> dict | None:
    """Which saved job is this application page for? (used by the Chrome extension)
    Matches the job id inside Greenhouse / Lever / Ashby / SmartRecruiters / Workable links, else the exact link."""
    url = (url or "").strip()
    if not url:
        return None
    ids = []
    for pattern in (r"[?&](?:token|gh_jid)=(\d+)", r"greenhouse\.io/[\w-]+/jobs/(\d+)",
                    r"jobs\.lever\.co/[\w-]+/([0-9a-f-]{36})", r"jobs\.ashbyhq\.com/[^/]+/([0-9a-f-]{36})",
                    r"smartrecruiters\.com/[^/]+/(\d+)", r"apply\.workable\.com/(?:[\w-]+/)?j/(\w+)"):
        m = re.search(pattern, url, re.I)
        if m:
            ids.append(m.group(1))
    with db.connect() as conn:
        for job_id in ids:
            row = conn.execute("SELECT * FROM jobs WHERE source_job_id = ? OR apply_url LIKE ? OR url LIKE ? "
                               "ORDER BY id DESC LIMIT 1", (job_id, f"%{job_id}%", f"%{job_id}%")).fetchone()
            if row:
                return row_to_job(row)
        base = url.split("#")[0].split("?")[0].rstrip("/")
        if len(base) > 15:
            row = conn.execute("SELECT * FROM jobs WHERE apply_url LIKE ? OR url LIKE ? ORDER BY id DESC LIMIT 1",
                               (f"{base}%", f"{base}%")).fetchone()
            if row:
                return row_to_job(row)
        path = urlparse(base).path                   # demo jobs store local links like "/demo-form/1"
        if path.startswith("/demo-form/"):
            row = conn.execute("SELECT * FROM jobs WHERE apply_url = ? OR url = ? ORDER BY id DESC LIMIT 1",
                               (path, path)).fetchone()
            if row:
                return row_to_job(row)
    return None


def add_manual_job(data: dict, profile: dict) -> int:
    """A job the user found themselves (LinkedIn, Naukri, a company site...)."""
    title = (data.get("title") or "").strip()
    company = (data.get("company") or "").strip()
    description = (data.get("description") or "").strip()
    if not title or not company:
        raise ValueError("Please enter at least the job title and the company.")
    if len(description) < 50:
        raise ValueError("Please paste the full job description (it is needed to tailor your resume).")
    job = {
        "source": "manual", "source_job_id": None, "company": company, "title": title,
        "location": (data.get("location") or "").strip(), "url": (data.get("url") or "").strip(),
        "apply_url": normalize_apply_url(data.get("url") or ""), "description": description,
        "posted_at": date.today().isoformat(),
    }
    new_id = insert_job(job, profile)
    if not new_id:
        raise ValueError("This job (same company, title and location) is already in your list.")
    return new_id


def load_demo_jobs() -> list[dict]:
    data = json.loads((paths.DEMO_DIR / "sample_jobs.json").read_text(encoding="utf-8"))
    today = date.today()
    for i, job in enumerate(data):
        job["posted_at"] = (today - timedelta(days=job.pop("days_ago", i))).isoformat()
        job["source"] = "demo"
    return data


def row_to_job(row) -> dict:
    job = dict(row)
    job["matched_skills"] = json.loads(job.get("matched_skills") or "[]")
    job["missing_skills"] = json.loads(job.get("missing_skills") or "[]")
    job["warnings"] = json.loads(job.get("warnings") or "[]")
    info = json.loads(job.get("location_info") or "{}")
    job["countries"] = info.get("countries", [])
    job["regions"] = info.get("regions", [])
    job["worldwide"] = bool(info.get("worldwide"))
    job["hybrid"] = bool(info.get("hybrid"))
    job["remote"] = bool(job.get("remote"))
    return job


def list_jobs(stage: str | None = None, include_skipped: bool = False, remote: str = "", country: str = "",
              category: str = "", label: str = "", q: str = "", limit: int = 500) -> list[dict]:
    """Jobs for the dashboard, best fit first. remote = "" | "remote" | "onsite"; country = a country name
    (remote jobs open to that country count too); category = a playbook name; q = words in title/company."""
    sql = """SELECT j.*, (SELECT id FROM resumes r WHERE r.job_id = j.id ORDER BY version DESC LIMIT 1) AS resume_id,
                    (SELECT approved FROM resumes r WHERE r.job_id = j.id ORDER BY version DESC LIMIT 1) AS resume_approved
             FROM jobs j WHERE 1 = 1"""
    args: list = []
    if stage:
        sql += " AND j.stage = ?"
        args.append(stage)
    elif not include_skipped:
        sql += " AND j.stage != 'skipped'"
    if remote == "remote":
        sql += " AND j.remote = 1"
    elif remote == "onsite":
        sql += " AND j.remote = 0"
    if category:
        sql += " AND j.category = ?"
        args.append(category)
    if label:
        sql += " AND j.fit_label = ?"
        args.append(label)
    for word in (q or "").split()[:5]:
        sql += " AND (j.title LIKE ? OR j.company LIKE ?)"
        args += [f"%{word}%", f"%{word}%"]
    sql += " ORDER BY j.fit_score DESC, j.posted_at DESC LIMIT ?"
    args.append(5000 if country else limit)
    with db.connect() as conn:
        rows = [row_to_job(r) for r in conn.execute(sql, args)]
    if country:
        rows = [j for j in rows if open_to_country({"remote": j["remote"], "countries": j["countries"],
                                                    "regions": j["regions"], "worldwide": j["worldwide"]}, country)]
    return rows[:limit]


def facets() -> dict:
    """Counts for the Jobs page filters: remote vs on-site, countries, role categories (skipped jobs not counted)."""
    out = {"remote": 0, "onsite": 0, "countries": {}, "categories": {}}
    with db.connect() as conn:
        for r in conn.execute("SELECT remote, location_info, category FROM jobs WHERE stage != 'skipped'"):
            out["remote" if r["remote"] else "onsite"] += 1
            for c in json.loads(r["location_info"] or "{}").get("countries", []):
                out["countries"][c] = out["countries"].get(c, 0) + 1
            if r["category"]:
                out["categories"][r["category"]] = out["categories"].get(r["category"], 0) + 1
    out["countries"] = dict(sorted(out["countries"].items(), key=lambda kv: -kv[1]))
    return out


def backfill_annotations(db_path: Path | None = None) -> int:
    """Jobs saved before remote/country/category detection existed get them now (runs once at start-up)."""
    with db.connect(db_path) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, title, location, description FROM jobs WHERE location_info = '{}' OR category IS NULL")]
        for job in rows:
            annotate(job)
            loc = job["_loc"]
            conn.execute("UPDATE jobs SET remote = ?, location_info = ?, category = ? WHERE id = ?",
                         (int(loc["remote"]), json.dumps({k: loc[k] for k in ("hybrid", "countries", "regions", "worldwide")}),
                          job["category"] or "", job["id"]))
    return len(rows)


def get_job(job_id: int) -> dict:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise LookupError(f"Job {job_id} not found")
    return row_to_job(row)


def set_stage(job_id: int, stage: str, note: str = "") -> None:
    if stage not in db.STAGES:
        raise ValueError(f"Unknown stage '{stage}'")
    job = get_job(job_id)
    now = db.now()
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET stage=?, stage_changed_at=?, updated_at=? WHERE id=?", (stage, now, now, job_id))
    if job["stage"] != stage:
        db.log_event("stage_changed", f"{job['stage']} → {stage}", job_id=job_id, data={"from": job["stage"], "to": stage})
    if note:
        add_note(job_id, note)


def add_note(job_id: int, note: str) -> None:
    get_job(job_id)
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET notes = CASE WHEN notes = '' THEN ? ELSE notes || char(10) || ? END, updated_at=? WHERE id=?",
                     (note, note, db.now(), job_id))
    db.log_event("note", note, job_id=job_id)


def job_events(job_id: int) -> list[dict]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT kind, message, created_at FROM events WHERE job_id = ? ORDER BY id DESC LIMIT 50", (job_id,))]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
