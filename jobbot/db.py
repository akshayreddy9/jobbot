"""SQLite database: schema and small helper functions.

All tables are created automatically the first time JobBot starts.
JSON lists/objects are stored as TEXT and converted with json.loads / json.dumps.
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import paths

SCHEMA_VERSION = 4

# Columns added to `jobs` after the first version. init_db() adds any that an older database is missing.
JOB_COLUMNS_ADDED = {
    "warnings": "TEXT NOT NULL DEFAULT '[]'",            # v2: deal-breakers found in the posting
    "remote": "INTEGER NOT NULL DEFAULT 0",              # v4: 1 = remote job
    "location_info": "TEXT NOT NULL DEFAULT '{}'",       # v4: {"hybrid", "countries", "regions", "worldwide"}
    "category": "TEXT",                                  # v4: role category from the title (a playbook name)
    "via": "TEXT NOT NULL DEFAULT ''",                   # v4: job board to credit, e.g. "Remotive"
}

SCHEMA = """
-- One row per job posting (fetched from a job board or added by hand)
CREATE TABLE IF NOT EXISTS jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,              -- greenhouse | lever | manual | demo
    source_job_id   TEXT,                       -- the job's id on the job board (NULL for manual)
    company         TEXT NOT NULL,
    title           TEXT NOT NULL,
    location        TEXT NOT NULL DEFAULT '',
    url             TEXT NOT NULL DEFAULT '',   -- posting page
    apply_url       TEXT NOT NULL DEFAULT '',   -- application form (often same as url)
    description     TEXT NOT NULL DEFAULT '',   -- job description as plain text
    posted_at       TEXT,                       -- ISO date the job was posted
    fetched_at      TEXT NOT NULL,
    dedupe_key      TEXT NOT NULL UNIQUE,       -- normalised "company|title|location"
    playbook        TEXT,                       -- e.g. software-engineer
    fit_score       INTEGER,                    -- 0-100, computed locally without AI
    fit_label       TEXT,                       -- fit | stretch | skip
    matched_skills  TEXT NOT NULL DEFAULT '[]', -- JSON list
    missing_skills  TEXT NOT NULL DEFAULT '[]', -- JSON list
    warnings        TEXT NOT NULL DEFAULT '[]', -- JSON list, e.g. deal-breakers found in the posting
    stage          TEXT NOT NULL DEFAULT 'new',-- new|ready|applied|interview|offer|rejected|closed|skipped
    notes           TEXT NOT NULL DEFAULT '',
    stage_changed_at TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_stage ON jobs(stage);
CREATE INDEX IF NOT EXISTS idx_jobs_fit   ON jobs(fit_score);

-- Every tailored resume we generate (several versions per job are allowed)
CREATE TABLE IF NOT EXISTS resumes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id            INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    version           INTEGER NOT NULL DEFAULT 1,
    profile_version   TEXT NOT NULL,            -- fingerprint of profile.yaml used
    playbook          TEXT,
    template          TEXT NOT NULL,            -- fresher | experienced | senior
    content_json      TEXT NOT NULL,            -- the tailored resume content
    pdf_path          TEXT,
    ats_score         INTEGER,                  -- keyword coverage % vs the job description
    missing_keywords  TEXT NOT NULL DEFAULT '[]',
    removed_items     TEXT NOT NULL DEFAULT '[]', -- things the fabrication validator removed
    cover_note        TEXT NOT NULL DEFAULT '',
    screening_answers TEXT NOT NULL DEFAULT '{}',
    approved          INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL,
    UNIQUE(job_id, version)
);

-- One row per attempt to apply to a job
CREATE TABLE IF NOT EXISTS applications (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id            INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    resume_id         INTEGER REFERENCES resumes(id) ON DELETE SET NULL,
    method            TEXT NOT NULL,            -- greenhouse_form | lever_form | manual
    status            TEXT NOT NULL,            -- filling | waiting_user | ready_to_submit | submitted | marked_applied | failed
    pending_questions TEXT NOT NULL DEFAULT '[]', -- questions waiting for the user's answer
    screenshot_path   TEXT,
    error             TEXT,
    applied_at        TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

-- Timeline of everything that happened (also an audit log)
CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          INTEGER REFERENCES jobs(id) ON DELETE CASCADE,
    application_id  INTEGER REFERENCES applications(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,              -- e.g. job_added, stage_changed, resume_generated, note
    message         TEXT NOT NULL DEFAULT '',
    data            TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id);

-- Small key/value store for app state (first-run done, last fetch time, ...)
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Cached AI answers so the same thing is never generated twice
CREATE TABLE IF NOT EXISTS ai_cache (
    cache_key       TEXT PRIMARY KEY,           -- hash of task + job + profile version + prompt
    task            TEXT NOT NULL,
    job_id          INTEGER,
    profile_version TEXT,
    provider        TEXT NOT NULL,
    response        TEXT NOT NULL,              -- JSON text
    created_at      TEXT NOT NULL
);

-- Jobs the user approved for automatic applying, one at a time (schema v3)
CREATE TABLE IF NOT EXISTS apply_queue (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          INTEGER NOT NULL UNIQUE REFERENCES jobs(id) ON DELETE CASCADE,
    status          TEXT NOT NULL DEFAULT 'queued', -- queued | running | done | failed | removed
    application_id  INTEGER REFERENCES applications(id) ON DELETE SET NULL,
    note            TEXT NOT NULL DEFAULT '',
    added_at        TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT
);

-- Application emails to HR / recruiters. Nothing is sent until the user clicks Send.
CREATE TABLE IF NOT EXISTS outbox (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
    kind            TEXT NOT NULL DEFAULT 'initial',  -- initial | followup
    parent_id       INTEGER REFERENCES outbox(id) ON DELETE SET NULL,  -- the email a follow-up follows
    to_addr         TEXT NOT NULL,
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    attach_path     TEXT,
    status          TEXT NOT NULL DEFAULT 'draft',    -- draft | sent | failed | discarded | replied
    error           TEXT,
    message_id      TEXT,
    created_at      TEXT NOT NULL,
    sent_at         TEXT,
    replied_at      TEXT
);

-- Hackathons, walk-ins, meetups... added by the user or read from RSS feeds they chose
CREATE TABLE IF NOT EXISTS happenings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL DEFAULT 'event',    -- hackathon | walk-in | event
    title           TEXT NOT NULL,
    organizer       TEXT NOT NULL DEFAULT '',
    starts_on       TEXT,                              -- YYYY-MM-DD (may be empty if unknown)
    location        TEXT NOT NULL DEFAULT '',
    url             TEXT NOT NULL DEFAULT '',
    source          TEXT NOT NULL DEFAULT 'manual',   -- manual | feed URL
    notes           TEXT NOT NULL DEFAULT '',
    dedupe_key      TEXT NOT NULL UNIQUE,
    added_at        TEXT NOT NULL
);

-- How much AI was used (for the /usage command and Settings)
CREATE TABLE IF NOT EXISTS ai_usage (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    day             TEXT NOT NULL,                     -- local date YYYY-MM-DD
    provider        TEXT NOT NULL,
    model           TEXT NOT NULL DEFAULT '',
    ok              INTEGER NOT NULL DEFAULT 1,
    seconds         REAL NOT NULL DEFAULT 0,
    chars_in        INTEGER NOT NULL DEFAULT 0,
    chars_out       INTEGER NOT NULL DEFAULT 0,
    tokens_in       INTEGER,                           -- only when the provider reports them
    tokens_out      INTEGER,
    cost_usd        REAL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_day ON ai_usage(day);
"""

STAGES = ["new", "ready", "applied", "interview", "offer", "rejected", "closed", "skipped"]


def now() -> str:
    """Current time as an ISO string (UTC)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open the database. Rows behave like dicts: row["title"]."""
    conn = sqlite3.connect(db_path or paths.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path | None = None) -> None:
    """Create all tables (safe to run every start)."""
    path = db_path or paths.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        # Upgrades for databases made by older JobBot versions (add new columns, keep the data)
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
        for name, ddl in JOB_COLUMNS_ADDED.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_remote ON jobs(remote)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_category ON jobs(category)")
        conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES('schema_version', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION), now()),
        )


def get_setting(key: str, default: str | None = None, db_path: Path | None = None) -> str | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str, db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value, now()),
        )


def log_event(kind: str, message: str = "", job_id: int | None = None,
              application_id: int | None = None, data: dict | None = None,
              db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO events(job_id, application_id, kind, message, data, created_at) VALUES(?, ?, ?, ?, ?, ?)",
            (job_id, application_id, kind, message, json.dumps(data or {}), now()),
        )


def summary_counts(db_path: Path | None = None) -> dict:
    """Numbers for the dashboard: jobs per stage and totals."""
    with connect(db_path) as conn:
        stages = {s: 0 for s in STAGES}
        for row in conn.execute("SELECT stage, COUNT(*) AS n FROM jobs GROUP BY stage"):
            stages[row["stage"]] = row["n"]
        resumes = conn.execute("SELECT COUNT(*) FROM resumes").fetchone()[0]
        applications = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
    return {"stages": stages, "jobs": sum(stages.values()), "resumes": resumes, "applications": applications}
