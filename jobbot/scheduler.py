"""Background work while JobBot is running (one thread, checks every ~20 seconds):

  * apply queue: start the next approved job when allowed (apply_queue.tick)
  * keep the laptop awake while queued work is pending, allow sleep otherwise
  * fetch new jobs every N hours (+ event feeds), tell the phone about new Fit jobs,
    and pre-build resumes for the best few so they're ready to approve
  * morning digest on Telegram at the chosen time
  * outbox: draft follow-ups and look (read-only) for recruiter replies every 2 hours
  * low-battery warning on Telegram

Everything is skipped quietly if it isn't set up. A problem in one task never stops the others.
"""
import logging
import threading
from datetime import date, datetime, timedelta, timezone

from . import apply_queue, db, digest, happenings, jobs, notify, outreach, power, state
from .apply import runner
from .config import load_config
from .profile import load_profile
from .resume.builder import build_resume

log = logging.getLogger(__name__)
TICK_SECONDS = 20
_thread: threading.Thread | None = None
_stop = threading.Event()
_battery_warned = False


def _due(setting: str, every: timedelta) -> bool:
    """True if `every` has passed since the time stored in settings[setting]."""
    last = db.get_setting(setting)
    if not last:
        return True
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(last) >= every
    except ValueError:
        return True


def _safe(name: str, fn, *args) -> None:
    try:
        fn(*args)
    except Exception:
        log.exception("scheduler task '%s' failed", name)


# ---------------- tasks ----------------
def task_queue(cfg: dict) -> None:
    result = apply_queue.tick(cfg, state.BASE_URL)
    if result and result.get("started"):
        j = result["started"]
        notify.send(f"▶️ Applying (from your queue): {j['title']} · {j['company']}")
    elif result and result.get("failed"):
        j = result["failed"]
        notify.send(f"⚠️ Couldn't start {j['title']} · {j['company']}: {result['error'][:200]}")


def task_keep_awake(cfg: dict) -> None:
    if not (cfg.get("power") or {}).get("keep_awake", True):
        power.keep_awake(False)
        return
    busy = any(s.is_alive() for s in runner.SESSIONS.values())
    pending = apply_queue.status(cfg)["queued"] > 0 and not (cfg.get("queue") or {}).get("paused")
    power.keep_awake(busy or pending)


def task_battery(cfg: dict) -> None:
    global _battery_warned
    b = power.battery()
    if not b:
        return
    low = int((cfg.get("power") or {}).get("low_battery_percent") or 20)
    if not b["plugged"] and b["percent"] <= low and not _battery_warned:
        _battery_warned = True
        notify.send(f"🔋 Laptop battery is at {b['percent']}% and not charging. Plug it in so JobBot keeps working.")
    elif b["plugged"] and _battery_warned:
        _battery_warned = False
        notify.send("🔌 Charger connected, JobBot keeps going.")


_fetch_thread: threading.Thread | None = None


def task_fetch(cfg: dict) -> None:
    """Start a background fetch when it's due. Fetching ~120 companies takes a few minutes, so it runs in its
    own thread and the apply queue keeps going meanwhile."""
    global _fetch_thread
    hours = float((cfg.get("schedule") or {}).get("fetch_every_hours") or 0)
    if hours <= 0 or not _due("last_fetch_at", timedelta(hours=hours)):
        return
    if _fetch_thread and _fetch_thread.is_alive():
        return
    _fetch_thread = threading.Thread(target=_safe, args=("fetch", _fetch_and_tell, cfg), daemon=True, name="fetch")
    _fetch_thread.start()


def _fetch_and_tell(cfg: dict) -> None:
    result = jobs.fetch_new_jobs(cfg, load_profile())
    ev = happenings.fetch_feeds((cfg.get("events") or {}).get("feeds") or [])
    log.info("scheduled fetch: %s new jobs, %s new events", result["added"], ev["added"])
    fits = [jobs.get_job(i) for i in result["new_ids"]]
    fits = sorted([j for j in fits if j["fit_label"] == "fit"], key=lambda j: -(j["fit_score"] or 0))
    if fits and (cfg.get("telegram") or {}).get("notify_new_jobs", True):
        lines = "\n".join(f"• #{j['id']} {j['title']} · {j['company']} ({j['fit_score']})" for j in fits[:8])
        notify.send(f"🆕 {len(fits)} new Fit job(s):\n{lines}\nSend /jobs to build resumes or queue them.")
    if ev["added"]:
        notify.send(f"📅 {ev['added']} new event(s). Send /events.")
    # Pre-build resumes for the best few, so they're ready to approve (uses AI if it's set up)
    n = int((cfg.get("schedule") or {}).get("auto_prepare_resumes") or 0)
    if n > 0 and fits:
        threading.Thread(target=_prepare, args=([j["id"] for j in fits[:n]],), daemon=True, name="prepare").start()


def _prepare(job_ids: list[int]) -> None:
    ready = []
    for job_id in job_ids:
        try:
            r = build_resume(job_id)
            ready.append((job_id, r["ats_score"]))
        except Exception as e:
            log.warning("auto-prepare resume for job %s failed: %s", job_id, e)
            break                           # e.g. AI usage limit: stop for now, try next fetch
    if ready:
        notify.send(f"📄 {len(ready)} resume(s) ready to approve: " +
                    ", ".join(f"#{j} (ATS {s}%)" for j, s in ready) + ". Send /jobs or open JobBot.")


def task_digest(cfg: dict) -> None:
    at = str((cfg.get("telegram") or {}).get("digest_time") or "").strip()
    if not at or db.get_setting("last_digest_day") == date.today().isoformat():
        return
    try:
        hh, mm = (int(x) for x in at.split(":"))
    except ValueError:
        return
    now = datetime.now()
    if (now.hour, now.minute) >= (hh, mm):
        db.set_setting("last_digest_day", date.today().isoformat())
        notify.send(digest.digest_text())


def task_outbox(cfg: dict) -> None:
    if not _due("last_outbox_check", timedelta(hours=2)):
        return
    db.set_setting("last_outbox_check", db.now())
    made = outreach.create_followup_drafts(cfg)
    if made:
        notify.send(f"✉️ {made} follow-up email(s) drafted. Review and send them: /outbox")
    try:
        replies = outreach.check_replies(cfg)
    except Exception as e:                  # e.g. wrong app password: say nothing every 2 hours, just log
        log.warning("reply check failed: %s", e)
        replies = []
    for r in replies:
        notify.send(f"📬 Reply from {r['to_addr']} about {r.get('title') or 'your application'}"
                    f" at {r.get('company') or ''}. Check your email!")


TASKS = [("queue", task_queue), ("keep-awake", task_keep_awake), ("battery", task_battery),
         ("fetch", task_fetch), ("digest", task_digest), ("outbox", task_outbox)]


def run_once() -> None:
    cfg = load_config()
    for name, fn in TASKS:
        _safe(name, fn, cfg)


def _loop() -> None:
    _stop.wait(15)                          # let the server finish starting first
    while not _stop.is_set():
        run_once()
        _stop.wait(TICK_SECONDS)
    power.keep_awake(False)


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, daemon=True, name="scheduler")
    _thread.start()


def stop() -> None:
    _stop.set()
