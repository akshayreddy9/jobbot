"""The local web server: serves the dashboard and the /api/... endpoints it calls.

Only listens on 127.0.0.1, so nobody else on your network can open it.
Every error is returned as {"error": "<friendly message>"}; full details go to data/logs/jobbot.log.
"""
import logging
import re
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, File, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, ai, apply_queue, brief, coach, db, digest, happenings, jobs, outreach, paths, power, tracker, usage
from . import telegram_bot
from .ai.json_utils import generate_json
from .apply import email_code
from .apply import fields as apply_fields
from .apply import runner
from . import extension_api
from .config import load_config, save_config
from . import company_directory, fetchers
from .location import ALL_COUNTRIES, canonical_country
from .playbooks import categories, load_playbooks
from .profile import ProfileError, load_profile, load_profile_text, parse_profile, profile_version, save_profile_text
from .profile_draft import draft_profile
from .resume import builder
from .resume.render import RenderError

log = logging.getLogger(__name__)

# Which fields each AI provider shows in Settings. "secret" fields are never sent back to the browser.
PROVIDER_FIELDS = {
    "claude_code": [("command", "Command (or full path to claude)", "text"), ("model", "Model (optional, e.g. sonnet)", "text")],
    "ollama": [("base_url", "Ollama URL", "text"), ("model", "Model", "text")],
    "lmstudio": [("base_url", "LM Studio URL", "text"), ("model", "Model (optional)", "text")],
    "openai_compatible": [("base_url", "Base URL", "text"), ("model", "Model", "text"), ("api_key", "API key (optional)", "secret")],
    "gemini": [("model", "Model", "text"), ("api_key", "API key", "secret")],
    "groq": [("model", "Model", "text"), ("api_key", "API key", "secret")],
    "demo": [],
}
PROVIDER_LABELS = {
    "claude_code": "Claude Code (your Claude Pro/Max login)",
    "ollama": "Ollama (free, on this computer)",
    "lmstudio": "LM Studio (free, on this computer)",
    "openai_compatible": "Other OpenAI-compatible server",
    "gemini": "Google Gemini (free API key)",
    "groq": "Groq (free API key)",
    "demo": "Demo (fake AI, for testing)",
}


def startup_tasks() -> None:
    """Run once when JobBot starts: tidy up, demo jobs, optional scheduled fetch."""
    cfg = load_config()
    # Browser sessions don't survive a restart, so unfinished automatic applies are closed.
    # (Manual applies stay open - they only need your "Mark as applied" click.)
    with db.connect() as conn:
        conn.execute("UPDATE applications SET status = 'cancelled', error = 'JobBot was closed during this application', "
                     "pending_questions = '[]', updated_at = ? WHERE status NOT IN "
                     "('submitted', 'marked_applied', 'cancelled', 'failed', 'manual')", (db.now(),))
    filled = jobs.backfill_annotations()       # older jobs get remote / country / category info once
    if filled:
        log.info("Added remote/country/category info to %d saved jobs", filled)
    if paths.DEMO and db.summary_counts()["jobs"] == 0:
        jobs.fetch_new_jobs(cfg, load_profile())
    elif (cfg.get("job_sources") or {}).get("fetch_on_startup"):
        def fetch():
            try:
                result = jobs.fetch_new_jobs(cfg, load_profile())
                log.info("Startup fetch: %s", result)
            except Exception:
                log.exception("Startup fetch failed")
        threading.Thread(target=fetch, daemon=True, name="startup-fetch").start()


def _err(message: str, status: int, kind: str) -> JSONResponse:
    return JSONResponse({"error": message, "kind": kind}, status_code=status)


LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def create_app() -> FastAPI:
    app = FastAPI(title="JobBot", version=__version__)

    # ---------- safety guard ----------
    # Any website open in your browser could try to send requests to localhost:8765 (e.g. "confirm submit").
    # Browsers don't let other websites add custom headers without JobBot's permission, so every action
    # from our own dashboard carries "X-JobBot: 1" and anything without it is refused.
    # Checking the Host header also blocks "DNS rebinding" tricks.
    @app.middleware("http")
    async def _guard(request: Request, call_next):
        host = request.headers.get("host", "").rsplit(":", 1)[0].lower()
        if host not in LOCAL_HOSTS:
            return _err("JobBot only accepts requests from this computer.", 403, "forbidden")
        if (request.method not in SAFE_METHODS and request.url.path.startswith("/api/")
                and request.headers.get("x-jobbot") != "1"):
            return _err("Request blocked: actions must come from the JobBot dashboard.", 403, "forbidden")
        return await call_next(request)

    # ---------- error handling: friendly messages, never stack traces ----------
    @app.exception_handler(ai.AIUsageLimitError)
    async def _usage_limit(_r: Request, exc: ai.AIUsageLimitError):
        return _err(str(exc), 429, "usage_limit")

    @app.exception_handler(ai.AIError)
    async def _ai_error(_r: Request, exc: ai.AIError):
        return _err(str(exc), 502, "ai")

    @app.exception_handler(ProfileError)
    async def _profile_error(_r: Request, exc: ProfileError):
        return _err(str(exc), 400, "profile")

    @app.exception_handler(RenderError)
    async def _render_error(_r: Request, exc: RenderError):
        return _err(str(exc), 500, "render")

    @app.exception_handler(LookupError)
    async def _not_found(_r: Request, exc: LookupError):
        return _err(str(exc).strip("'\""), 404, "not_found")

    @app.exception_handler(ValueError)
    async def _bad_value(_r: Request, exc: ValueError):
        return _err(str(exc), 400, "bad_value")

    @app.exception_handler(RuntimeError)
    async def _conflict(_r: Request, exc: RuntimeError):
        return _err(str(exc), 409, "conflict")

    @app.exception_handler(RequestValidationError)
    async def _bad_request(_r: Request, _exc: RequestValidationError):
        return _err("The dashboard sent a request JobBot could not read. Reload the page and try again.", 422, "bad_request")

    @app.exception_handler(Exception)
    async def _unexpected(_r: Request, exc: Exception):
        log.exception("Unexpected error")
        return _err(f"Something went wrong: {exc}. Details are in data/logs/jobbot.log", 500, "internal")

    # ---------- pages ----------
    app.mount("/static", StaticFiles(directory=paths.WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(paths.WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    # ---------- general ----------
    @app.get("/api/status")
    def status():
        cfg = load_config()
        return {
            "version": __version__,
            "demo": paths.DEMO,
            "ai_provider": cfg["ai"]["provider"],
            "daily_target": cfg.get("daily_target", 5),
            "setup_done": paths.DEMO or db.get_setting("setup_done") == "1",
            "last_fetch_at": db.get_setting("last_fetch_at"),
            "counts": db.summary_counts(),
            "queue": apply_queue.status(cfg),
            "battery": power.battery(),
            "telegram": bool(telegram_bot.BOT and telegram_bot.BOT.running() and telegram_bot.BOT.paired()),
            "paths": {
                "data": str(paths.DATA_DIR), "profile": str(paths.PROFILE_PATH), "config": str(paths.CONFIG_PATH),
                "resumes": str(paths.RESUME_DIR), "screenshots": str(paths.SCREENSHOT_DIR), "log": str(paths.LOG_FILE),
                "browser cookies": str(paths.BROWSER_PROFILE_DIR),
                "extension": str(paths.ROOT / "extension"),
            },
        }

    @app.post("/api/setup/done")
    def setup_done():
        db.set_setting("setup_done", "1")
        return {"ok": True}

    # ---------- AI settings ----------
    @app.get("/api/settings/ai")
    def get_ai_settings():
        ai_cfg = load_config()["ai"]
        providers = {}
        for name, flds in PROVIDER_FIELDS.items():
            current = ai_cfg.get(name) or {}
            providers[name] = {
                "label": PROVIDER_LABELS[name],
                "fields": [
                    {"key": key, "label": label, "type": ftype,
                     "value": "" if ftype == "secret" else str(current.get(key) or ""),
                     "is_set": bool(current.get(key)) if ftype == "secret" else None}
                    for key, label, ftype in flds
                ],
            }
        return {"provider": ai_cfg["provider"], "timeout_seconds": ai_cfg.get("timeout_seconds", 180), "providers": providers}

    @app.post("/api/settings/ai")
    def save_ai_settings(body: dict = Body(...)):
        cfg = load_config()
        provider = body.get("provider")
        if provider not in PROVIDER_FIELDS:
            raise ValueError(f"Unknown provider '{provider}'")
        cfg["ai"]["provider"] = provider
        try:
            cfg["ai"]["timeout_seconds"] = max(10, int(body.get("timeout_seconds") or 180))
        except (TypeError, ValueError):
            raise ValueError("Timeout must be a number of seconds.") from None
        section = cfg["ai"].setdefault(provider, {})
        for key, _label, ftype in PROVIDER_FIELDS[provider]:
            value = str((body.get("values") or {}).get(key, "")).strip()
            if ftype == "secret" and not value:
                continue  # empty secret box = keep the saved key
            section[key] = value
        save_config(cfg)
        db.log_event("settings_changed", f"AI provider set to {provider}")
        return {"ok": True}

    @app.post("/api/ai/test")
    def test_ai():
        provider = ai.get_provider()
        started = time.time()
        reply = generate_json(
            provider,
            prompt='This is a connection test. Reply with JSON: {"ok": true, "message": "<one short friendly sentence>"}',
            system="You are a helpful assistant that always answers in strict JSON.",
        )
        return {"ok": isinstance(reply, dict) and reply.get("ok") is True, "provider": provider.name,
                "model": provider.model or "(default)", "seconds": round(time.time() - started, 1), "reply": reply}

    # ---------- general settings (job sources, filters, apply mode) ----------
    @app.get("/api/settings/general")
    def get_general():
        cfg = load_config()
        src, flt = cfg.get("job_sources") or {}, cfg.get("filters") or {}
        return {
            **{k: src.get(k) or [] for k in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee")},
            "boards": {b: bool((src.get("boards") or {}).get(b)) for b in fetchers.BOARD_FETCHERS},
            "board_names": fetchers.BOARD_NAMES,
            "fetch_on_startup": bool(src.get("fetch_on_startup")),
            "categories": flt.get("categories") or [], "countries": flt.get("countries") or [],
            "remote": flt.get("remote") or "include",
            "title_keywords": flt.get("title_keywords") or [], "locations": flt.get("locations") or [],
            "exclude_words": flt.get("exclude_words") or [], "posted_within_days": flt.get("posted_within_days") or 0,
            "submit_mode": (cfg.get("apply") or {}).get("submit_mode", "confirm"),
            "daily_target": cfg.get("daily_target", 5),
        }

    @app.post("/api/settings/general")
    def save_general(body: dict = Body(...)):
        def as_list(v):
            if isinstance(v, str):
                v = v.replace(",", "\n").splitlines()
            return [str(x).strip() for x in v or [] if str(x).strip()]

        def slugs(v):
            # Accept full links too: boards.greenhouse.io/acme -> acme, jobs.lever.co/acme -> acme,
            # acme.recruitee.com -> acme
            out = []
            for s in as_list(v):
                s = re.sub(r"^https?://", "", s.rstrip("/").split("?")[0])
                m = re.match(r"([\w-]+)\.recruitee\.com", s)
                s = m.group(1) if m else (s.split("/")[-1] if "/" in s else s)
                if s and s not in out:
                    out.append(s)
            return out

        cfg = load_config()
        boards = body.get("boards") or {}
        cfg["job_sources"] = {**{k: slugs(body.get(k)) for k in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee")},
                              "boards": {b: bool(boards.get(b)) for b in fetchers.BOARD_FETCHERS},
                              "fetch_on_startup": bool(body.get("fetch_on_startup"))}
        bad = [c for c in as_list(body.get("countries")) if not canonical_country(c)]
        if bad:
            raise ValueError(f"Unknown country: {', '.join(bad)}. Use names like India, United States, Germany.")
        remote_mode = body.get("remote") if body.get("remote") in ("include", "only", "exclude") else "include"
        known = set(load_playbooks())
        categories = [c for c in (body.get("categories") or []) if c in known]
        try:
            days = int(body.get("posted_within_days") or 0)
            target = max(1, int(body.get("daily_target") or 5))
        except (TypeError, ValueError):
            raise ValueError("Days and daily target must be whole numbers.") from None
        cfg["filters"] = {"title_keywords": as_list(body.get("title_keywords")), "locations": as_list(body.get("locations")),
                          "exclude_words": as_list(body.get("exclude_words")), "posted_within_days": days,
                          "categories": categories, "remote": remote_mode,
                          "countries": [canonical_country(c) for c in as_list(body.get("countries"))]}
        mode = body.get("submit_mode", "confirm")
        cfg.setdefault("apply", {})["submit_mode"] = mode if mode in ("confirm", "direct") else "confirm"
        cfg["daily_target"] = target
        save_config(cfg)
        return {"ok": True}

    # ---------- email (reading emailed security codes, optional) ----------
    @app.get("/api/settings/email")
    def get_email_settings():
        s = email_code.settings(load_config())
        return {"enabled": bool(s.get("enabled")), "address": s.get("address") or "",
                "imap_server": s.get("imap_server") or "imap.gmail.com",
                "password_set": bool(s.get("app_password"))}      # the password itself is never sent back

    @app.post("/api/settings/email")
    def save_email_settings(body: dict = Body(...)):
        cfg = load_config()
        s = cfg.setdefault("email_code", {})
        s["enabled"] = bool(body.get("enabled"))
        s["address"] = str(body.get("address") or "").strip()
        s["imap_server"] = str(body.get("imap_server") or "").strip() or "imap.gmail.com"
        password = str(body.get("app_password") or "").strip()
        if password:                    # empty box = keep the saved password
            s["app_password"] = password
        if body.get("forget_password"):
            s["app_password"], s["enabled"] = "", False
        if s["enabled"] and not (s["address"] and s.get("app_password")):
            raise ValueError("To turn this on, enter your email address and an app password.")
        save_config(cfg)
        db.log_event("settings_changed", "Email code reading " + ("turned on" if s["enabled"] else "turned off"))
        return {"ok": True}

    @app.post("/api/email/test")
    def test_email():
        try:
            return {"ok": True, "message": email_code.test_connection(load_config())}
        except email_code.EmailCodeError as e:
            raise ValueError(str(e)) from None

    # ---------- Telegram (phone control) ----------
    @app.get("/api/settings/telegram")
    def get_telegram():
        t = load_config().get("telegram") or {}
        bot = telegram_bot.BOT
        paired = bool(t.get("chat_id"))
        return {"enabled": bool(t.get("enabled")), "token_set": bool(t.get("bot_token")), "paired": paired,
                "digest_time": t.get("digest_time") or "", "notify_new_jobs": bool(t.get("notify_new_jobs", True)),
                "running": bool(bot and bot.running()), "username": bot.username if bot else "",
                "pair_code": "" if paired else telegram_bot.pair_code()}

    @app.post("/api/settings/telegram")
    def save_telegram(body: dict = Body(...)):
        cfg = load_config()
        t = cfg.setdefault("telegram", {})
        t["enabled"] = bool(body.get("enabled"))
        token = str(body.get("bot_token") or "").strip()
        if token:                           # empty box = keep the saved token
            t["bot_token"] = token
        digest_time = str(body.get("digest_time") or "").strip()
        if digest_time and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", digest_time):
            raise ValueError("Digest time should look like 08:30 (24-hour clock).")
        t["digest_time"] = digest_time
        t["notify_new_jobs"] = bool(body.get("notify_new_jobs", True))
        if body.get("unpair"):
            t["chat_id"] = ""
            telegram_bot.new_pair_code()
        if t["enabled"] and not t.get("bot_token"):
            raise ValueError("Paste the bot token from @BotFather first.")
        save_config(cfg)
        bot = telegram_bot.start_bot(cfg)
        if t["enabled"] and not bot:
            raise ValueError("Saved, but the bot didn't start. Check the token (it looks like 123456:ABC-...) "
                             "and your internet connection.")
        db.log_event("settings_changed", "Telegram " + ("turned on" if t["enabled"] else "turned off"))
        return {"ok": True}

    @app.post("/api/telegram/test")
    def test_telegram():
        bot = telegram_bot.BOT
        if not bot or not bot.running():
            raise ValueError("The Telegram bot isn't running. Turn it on and save first.")
        if not bot.paired():
            raise ValueError(f"Not paired yet. In Telegram, send /start {telegram_bot.pair_code()} to @{bot.username}.")
        bot.send("👋 Test from JobBot: your phone is connected.")
        return {"ok": True, "message": "Test message sent. Check Telegram."}

    # ---------- automation settings (queue, schedule, outreach, events, power) ----------
    @app.get("/api/settings/automation")
    def get_automation():
        cfg = load_config()
        return {k: cfg.get(k) or {} for k in ("queue", "schedule", "outreach", "events", "power")}

    @app.post("/api/settings/automation")
    def save_automation(body: dict = Body(...)):
        cfg = load_config()
        for section in ("queue", "schedule", "outreach", "events", "power"):
            cfg.setdefault(section, {})

        def num(section, key, lo, hi):
            try:
                v = int(float((body.get(section) or {}).get(key, cfg[section].get(key))))
            except (TypeError, ValueError):
                raise ValueError(f"'{key.replace('_', ' ')}' must be a number.") from None
            if not lo <= v <= hi:
                raise ValueError(f"'{key.replace('_', ' ')}' must be between {lo} and {hi}.")
            cfg[section][key] = v

        q, o, pw = body.get("queue") or {}, body.get("outreach") or {}, body.get("power") or {}
        num("queue", "max_per_day", 1, 100)
        num("queue", "min_gap_minutes", 0, 240)
        num("queue", "start_hour", 0, 23)
        num("queue", "end_hour", 1, 24)
        if cfg["queue"]["end_hour"] <= cfg["queue"]["start_hour"]:
            raise ValueError("The queue's end hour must be after its start hour.")
        cfg["queue"]["submit_mode"] = "direct" if q.get("submit_mode") == "direct" else "confirm"
        if "paused" in q:
            cfg["queue"]["paused"] = bool(q["paused"])
        num("schedule", "fetch_every_hours", 0, 48)
        num("schedule", "auto_prepare_resumes", 0, 20)
        cfg["outreach"]["enabled"] = bool(o.get("enabled"))
        cfg["outreach"]["check_replies"] = bool(o.get("check_replies", True))
        cfg["outreach"]["smtp_server"] = str(o.get("smtp_server") or "smtp.gmail.com").strip()
        num("outreach", "max_per_day", 1, 50)
        num("outreach", "followup_after_days", 0, 60)
        feeds = (body.get("events") or {}).get("feeds", cfg["events"].get("feeds") or [])
        if isinstance(feeds, str):
            feeds = feeds.splitlines()
        cfg["events"]["feeds"] = [f.strip() for f in feeds if f.strip().startswith(("http://", "https://"))]
        cfg["power"]["keep_awake"] = bool(pw.get("keep_awake", True))
        num("power", "low_battery_percent", 5, 90)
        if cfg["outreach"]["enabled"] and not email_code.has_login(cfg):
            raise ValueError("To send emails, first save your email address and app password in the Email card.")
        save_config(cfg)
        return {"ok": True}

    @app.get("/api/usage")
    def ai_usage():
        return usage.report()

    # ---------- apply queue ----------
    @app.get("/api/queue")
    def get_queue():
        cfg = load_config()
        return {"items": apply_queue.list_queue(include_finished=True)[:60], "status": apply_queue.status(cfg),
                "waiting_reason": apply_queue.why_waiting(cfg)}

    @app.post("/api/queue/{job_id}")
    def queue_add(job_id: int):
        return apply_queue.add(job_id)

    @app.post("/api/queue/{job_id}/remove")
    def queue_remove(job_id: int):
        apply_queue.remove(job_id)
        return {"ok": True}

    @app.post("/api/queue-pause")
    def queue_pause(body: dict = Body(...)):
        cfg = load_config()
        cfg.setdefault("queue", {})["paused"] = bool(body.get("paused"))
        save_config(cfg)
        return {"ok": True}

    # ---------- job brief + written-question coach ----------
    @app.get("/api/jobs/{job_id}/brief")
    def job_brief(job_id: int, ai_pitch: bool = False):
        return brief.build_brief(job_id, use_ai=ai_pitch)

    @app.post("/api/coach")
    def coach_question(body: dict = Body(...)):
        job_id = body.get("job_id")
        return coach.coach(str(body.get("question") or ""), int(job_id) if job_id else None)

    # ---------- outbox (application emails) ----------
    @app.get("/api/outbox")
    def get_outbox():
        cfg = load_config()
        o = cfg.get("outreach") or {}
        return {"items": outreach.list_outbox(), "summary": outreach.summary(), "enabled": bool(o.get("enabled")),
                "max_per_day": o.get("max_per_day", 15), "login_set": email_code.has_login(cfg)}

    @app.post("/api/jobs/{job_id}/email")
    def draft_email(job_id: int, body: dict = Body(default={})):
        try:
            return outreach.draft_for_job(job_id, body.get("to"))
        except outreach.OutreachError as e:
            raise ValueError(str(e)) from None

    @app.put("/api/outbox/{outbox_id}")
    def edit_email(outbox_id: int, body: dict = Body(...)):
        try:
            return outreach.update_draft(outbox_id, body.get("to_addr"), body.get("subject"), body.get("body"))
        except outreach.OutreachError as e:
            raise ValueError(str(e)) from None

    @app.post("/api/outbox/{outbox_id}/send")
    def send_email(outbox_id: int):
        try:
            return outreach.send(outbox_id, load_config())     # only ever because the user clicked Send
        except outreach.OutreachError as e:
            raise ValueError(str(e)) from None

    @app.post("/api/outbox/{outbox_id}/discard")
    def discard_email(outbox_id: int):
        try:
            outreach.discard(outbox_id)
        except outreach.OutreachError as e:
            raise ValueError(str(e)) from None
        return {"ok": True}

    @app.post("/api/outbox-check")
    def check_outbox():
        cfg = load_config()
        made = outreach.create_followup_drafts(cfg)
        try:
            replies = outreach.check_replies(cfg)
        except email_code.EmailCodeError as e:
            raise ValueError(str(e)) from None
        return {"followups_drafted": made, "replies": len(replies)}

    # ---------- Chrome extension (fills forms in the user's own browser) ----------
    @app.get("/api/extension/ping")
    def extension_ping():
        return {"ok": True, "app": "JobBot", "version": extension_api.EXTENSION_VERSION}

    @app.post("/api/extension/plan")
    def extension_plan(body: dict = Body(...)):
        return extension_api.plan_for_page(str(body.get("url") or ""), body.get("fields") or [],
                                           build_resume_if_missing=body.get("build_resume", True) is not False)

    @app.get("/api/extension/file")
    def extension_file(job_id: int, kind: str = "resume"):
        path, media = extension_api.file_for(job_id, kind)
        return FileResponse(path, media_type=media, filename=path.name)

    @app.post("/api/extension/applied")
    def extension_applied(body: dict = Body(...)):
        return extension_api.mark_applied(str(body.get("url") or ""), body.get("answers") or {}, bool(body.get("remember")))

    # ---------- events board ----------
    @app.get("/api/events")
    def list_events(when: str = "upcoming"):
        return {"items": happenings.list_events(when)}

    @app.post("/api/events")
    def add_event(body: dict = Body(...)):
        new_id = happenings.add(str(body.get("title") or ""), str(body.get("kind") or ""), body.get("starts_on") or None,
                                str(body.get("organizer") or ""), str(body.get("location") or ""),
                                str(body.get("url") or ""), str(body.get("notes") or ""))
        if not new_id:
            raise ValueError("That event is already on the board.")
        return {"ok": True, "id": new_id}

    @app.post("/api/events/{event_id}/delete")
    def delete_event(event_id: int):
        happenings.delete(event_id)
        return {"ok": True}

    @app.post("/api/events-refresh")
    def refresh_events():
        return happenings.fetch_feeds((load_config().get("events") or {}).get("feeds") or [])

    @app.get("/api/digest")
    def get_digest():
        return {"text": digest.digest_text()}

    # ---------- profile ----------
    @app.get("/api/profile")
    def get_profile():
        text = load_profile_text()
        try:
            parse_profile(text)
            problem = None
        except ProfileError as e:
            problem = str(e)
        return {"text": text, "version": profile_version(text), "problem": problem}

    @app.post("/api/profile")
    def put_profile(body: dict = Body(...)):
        text = body.get("text") or ""
        data = save_profile_text(text)
        db.log_event("profile_saved", "Profile updated")
        rescored = jobs.rescore_all(data)
        return {"ok": True, "version": profile_version(text), "rescored": rescored}

    @app.post("/api/profile/draft")
    async def profile_draft(file: UploadFile = File(...)):
        data = await file.read()
        if len(data) > 10_000_000:
            raise ValueError("That file is too big (max 10 MB).")
        text = await run_in_threadpool(draft_profile, file.filename or "resume", data)
        return {"text": text}

    @app.get("/api/saved-answers")
    def saved_answers():
        return {"answers": apply_fields.load_saved_answers()}

    @app.post("/api/saved-answers/delete")
    def delete_saved_answer(body: dict = Body(...)):
        apply_fields.delete_saved_answer(str(body.get("label", "")))
        return {"ok": True}

    @app.get("/api/playbooks")
    def playbooks():
        return {"playbooks": [{"name": k, "title": v.get("title", k)} for k, v in load_playbooks().items()]}

    # ---------- jobs ----------
    @app.get("/api/jobs")
    def list_jobs(stage: str | None = None, all: bool = False, remote: str = "", country: str = "",
                  category: str = "", label: str = "", q: str = ""):
        queued = {r["job_id"] for r in apply_queue.list_queue()}
        rows = jobs.list_jobs(stage, include_skipped=all, remote=remote, country=country, category=category, label=label, q=q)
        return {"jobs": [_job_card(j, queued) for j in rows]}

    @app.get("/api/jobs-facets")
    def jobs_facets():
        return {**jobs.facets(), "all_categories": categories(), "all_countries": ALL_COUNTRIES}

    @app.post("/api/sources/add-directory")
    def add_directory():
        cfg = load_config()
        added = company_directory.merge_into(cfg.setdefault("job_sources", {}))
        save_config(cfg)
        return {"added": added, "total": company_directory.total()}

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: int):
        job = jobs.get_job(job_id)
        job["events"] = jobs.job_events(job_id)
        r = builder.latest_resume(job_id)
        job["resume"] = _resume_summary(r) if r else None
        return job

    @app.post("/api/jobs/fetch")
    def fetch_jobs():
        return jobs.fetch_new_jobs(load_config(), load_profile())

    @app.post("/api/jobs/manual")
    def add_job(body: dict = Body(...)):
        job_id = jobs.add_manual_job(body, load_profile())
        return {"ok": True, "job": _job_card(jobs.get_job(job_id))}

    @app.post("/api/jobs/{job_id}/stage")
    def change_stage(job_id: int, body: dict = Body(...)):
        jobs.set_stage(job_id, str(body.get("stage")), str(body.get("note") or "").strip())
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/note")
    def add_note(job_id: int, body: dict = Body(...)):
        note = str(body.get("note") or "").strip()
        if not note:
            raise ValueError("The note is empty.")
        jobs.add_note(job_id, note)
        return {"ok": True}

    # ---------- resumes ----------
    @app.post("/api/jobs/{job_id}/resume")
    def make_resume(job_id: int, body: dict = Body(default={})):
        r = builder.build_resume(job_id, force=bool(body.get("force")), use_ai=body.get("use_ai", True) is not False)
        return _resume_full(r)

    @app.get("/api/resumes/{resume_id}")
    def get_resume(resume_id: int):
        return _resume_full(builder.get_resume(resume_id))

    @app.put("/api/resumes/{resume_id}")
    def edit_resume(resume_id: int, body: dict = Body(...)):
        return _resume_full(builder.update_resume(resume_id, body))

    @app.post("/api/resumes/{resume_id}/approve")
    def approve(resume_id: int):
        return _resume_full(builder.approve_resume(resume_id))

    @app.get("/api/resumes/{resume_id}/pdf")
    def resume_pdf(resume_id: int):
        r = builder.get_resume(resume_id)
        path = Path(r["pdf_path"] or "")
        if not path.exists():
            raise LookupError("The PDF file is missing - click Regenerate.")
        return FileResponse(path, media_type="application/pdf", headers={"Cache-Control": "no-store"},
                            content_disposition_type="inline", filename=path.name)

    # ---------- applying ----------
    @app.post("/api/jobs/{job_id}/apply")
    def apply(job_id: int, request: Request):
        return runner.start_apply(job_id, str(request.base_url))

    @app.get("/api/applications/active")
    def active_application():
        return {"application": runner.active_application()}

    @app.get("/api/applications/{app_id}")
    def application(app_id: int):
        return runner.get_application(app_id)

    @app.post("/api/applications/{app_id}/answers")
    def answer(app_id: int, body: dict = Body(...)):
        runner.session_for(app_id).answer(body.get("answers") or {}, bool(body.get("save")))
        return {"ok": True}

    @app.post("/api/applications/{app_id}/continue")
    def continue_(app_id: int):
        runner.session_for(app_id).answer({}, False)
        return {"ok": True}

    @app.post("/api/applications/{app_id}/code")
    def give_code(app_id: int, body: dict = Body(...)):
        """The security code the site emailed to the user, typed in the dashboard."""
        code = str(body.get("code") or "").strip()
        if not code:
            raise ValueError("Type the code from your email first.")
        runner.session_for(app_id).give_code(code)
        return {"ok": True}

    @app.post("/api/applications/{app_id}/confirm")
    def confirm(app_id: int):
        runner.session_for(app_id).confirm()
        return {"ok": True}

    @app.post("/api/applications/{app_id}/resolve")
    def resolve(app_id: int, body: dict = Body(...)):
        runner.session_for(app_id).resolve(bool(body.get("submitted")))
        return {"ok": True}

    @app.post("/api/applications/{app_id}/cancel")
    def cancel(app_id: int):
        s = runner.SESSIONS.get(app_id)
        if s and s.is_alive():
            s.cancel()
        else:
            runner._update(app_id, status="cancelled", pending_questions=[])
        return {"ok": True}

    @app.post("/api/applications/{app_id}/mark-applied")
    def mark_applied(app_id: int):
        return runner.mark_applied(app_id)

    @app.get("/api/applications/{app_id}/screenshot")
    def screenshot(app_id: int):
        path = Path(runner.get_application(app_id).get("screenshot_path") or "")
        if not path.exists():
            raise LookupError("No screenshot for this application.")
        return FileResponse(path, media_type="image/png")

    # ---------- today / tracker ----------
    @app.get("/api/today")
    def today():
        return tracker.today(int(load_config().get("daily_target", 5)))

    @app.get("/api/stats")
    def stats():
        return tracker.stats()

    @app.get("/api/export.csv")
    def export():
        return Response(tracker.export_csv(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="jobbot_tracker.csv"'})

    # ---------- demo application form (demo mode only, for testing Apply offline) ----------
    if paths.DEMO:
        @app.get("/demo-form/{n}", response_class=HTMLResponse, include_in_schema=False)
        def demo_form(n: int):
            return (paths.DEMO_DIR / "demo_form.html").read_text(encoding="utf-8").replace("{{N}}", str(n))

        @app.post("/demo-form/{n}/submit", response_class=HTMLResponse, include_in_schema=False)
        async def demo_submit(n: int, request: Request):
            # Like Greenhouse, the demo first asks for a security code "sent by email". There is no real
            # email in demo mode, so the page shows the code (DEMO1234) to type into the dashboard.
            form = await request.form()
            # Demo job 2 also shows a pretend captcha first, to test that JobBot waits for the person.
            # Click "I am a person", or wait: like Cloudflare's check, it passes by itself after 12 seconds.
            if n == 2 and form.get("captcha_ok") != "1":
                return ("<!doctype html><html><body style='font-family:sans-serif;padding:40px'>"
                        f"<form method='post' action='/demo-form/{n}/submit'><input type='hidden' name='captcha_ok' id='ok'></form>"
                        "<h2>One more step</h2><p>Please verify you are human.</p>"
                        "<iframe title='Demo captcha challenge' style='width:320px;height:160px;border:1px solid #999' srcdoc=\""
                        "<body style='font-family:sans-serif'><p>(Demo captcha - not a real one)</p>"
                        "<button onclick='done()' style='font-size:18px'>I am a person</button>"
                        "<script>function done(){parent.document.getElementById(&quot;ok&quot;).value=&quot;1&quot;;"
                        "parent.document.forms[0].submit();} setTimeout(done, 12000);</script></body>\"></iframe>"
                        "</body></html>")
            code = str(form.get("security_code") or "").strip().upper()
            if code != "DEMO1234":
                error = "<p style='color:#c00'>That code is not right. Try again.</p>" if code else ""
                return ("<!doctype html><html><body style='font-family:sans-serif;padding:40px'>"
                        f"<form method='post' action='/demo-form/{n}/submit'>"
                        "<input type='hidden' name='captcha_ok' value='1'>"
                        "<h2>Check your email</h2><p>We sent a security code to your email address. "
                        "Enter it below to finish your application.</p>"
                        "<p style='color:#888'>(Demo mode: no email is sent. The code is DEMO1234.)</p>" + error +
                        "<label for='security_code'>Security code</label> "
                        "<input id='security_code' name='security_code' autocomplete='one-time-code'> "
                        "<button type='submit'>Submit Application</button></form></body></html>")
            return ("<!doctype html><html><body style='font-family:sans-serif;padding:40px'>"
                    "<h1>Thank you for applying!</h1><p>Your application has been received (demo form).</p></body></html>")

    return app


def _job_card(j: dict, queued: set | None = None) -> dict:
    keep = ("id", "source", "company", "title", "location", "url", "apply_url", "posted_at", "fit_score", "fit_label",
            "matched_skills", "missing_skills", "warnings", "stage", "notes", "playbook", "resume_id", "resume_approved",
            "stage_changed_at")
    card = {k: j.get(k) for k in keep}
    card["auto_apply"] = bool(runner.form_type(j.get("apply_url") or j.get("url") or "")) or \
        (paths.DEMO and str(j.get("apply_url", "")).startswith("/demo-form/"))
    card["blocked_site"] = jobs.is_blocked_site(j.get("apply_url") or j.get("url") or "")
    card["queued"] = bool(queued and j.get("id") in queued)
    for k in ("remote", "hybrid", "countries", "regions", "worldwide", "category", "via"):
        card[k] = j.get(k)
    card["hr_emails"] = outreach.find_emails(j.get("description") or "")[:3]
    return card


def _resume_summary(r: dict) -> dict:
    return {"id": r["id"], "version": r["version"], "template": r["template"], "ats_score": r["ats_score"],
            "approved": bool(r["approved"]), "created_at": r["created_at"]}


def _resume_full(r: dict) -> dict:
    c = r["content"]
    return {
        **_resume_summary(r),
        "job_id": r["job_id"], "playbook": r["playbook"], "pdf_path": r["pdf_path"], "pages": r["pages"],
        "used_ai": r["used_ai"], "missing_keywords": r["missing_keywords"], "missing_skills": r["missing_skills"],
        "removed_items": r["removed_items"], "cover_note": r["cover_note"], "screening_answers": r["screening_answers"],
        "target_ats": r["target_ats"], "best_ats": r["best_ats"], "blocked_keywords": r["blocked_keywords"],
        "outdated": r["profile_version"] != profile_version(),
        "content": {k: v for k, v in c.items() if not k.startswith("_")},
        "analysis": c.get("_analysis"),
    }
