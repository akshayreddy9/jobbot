"""The Apply button (Phase 4).

Supported forms (Greenhouse, Lever, and the local demo form) are filled in a VISIBLE browser:
  open page -> fill known fields -> ask the user about unknown ones -> user reviews ->
  user clicks "Confirm submit" in the dashboard -> we click Submit -> detect success -> screenshot.
Everything else (LinkedIn, Naukri, company sites...) is a manual apply: we open the page,
the dashboard copies the resume path + cover note, and the user clicks "Mark as applied".

Each apply runs in its own background thread. The dashboard talks to it through the
methods answer() / confirm() / resolve() / cancel(), and reads its state from the database.
"""
import json
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from .. import db, paths
from ..config import load_config
from ..jobs import get_job, is_blocked_site, set_stage
from ..profile import load_profile
from ..resume.builder import build_resume, latest_resume
from .. import notify
from . import email_code
from . import fields as F

log = logging.getLogger(__name__)

SUCCESS_TEXT = re.compile(
    r"thank you for (applying|your application|your interest)|application (has been |was )?(received|submitted)|"
    r"we('ve| have) received your application|successfully (submitted|applied)|your application is in", re.I)
FINISHED = {"submitted", "marked_applied", "cancelled", "failed"}
APPLIED_STAGES = ("applied", "interview", "offer", "rejected", "closed")
NORMAL_BROWSER_HINT = (
    "This site keeps asking for captchas (or rejects the application after them) because it can tell this window "
    "is controlled by JobBot. Best fix: apply in your normal Chrome with the JobBot Helper extension (Settings → "
    "Chrome extension); it fills the form there and the captcha works normally. Or click \"Open in my normal "
    "browser\" and paste the copied answers. Then tell JobBot whether it was submitted.")

SESSIONS: dict[int, "ApplySession"] = {}
_lock = threading.Lock()


class Cancelled(Exception):
    pass


def form_type(url: str) -> str | None:
    """Which kind of form we can fill automatically, or None for a manual apply."""
    host = urlparse(url).netloc.lower()
    if is_blocked_site(url):
        return None                                   # hard rule 3: never automate these
    if host.endswith("greenhouse.io"):
        return "greenhouse_form"
    if host == "jobs.lever.co":
        return "lever_form"
    if paths.DEMO and host.split(":")[0] in ("localhost", "127.0.0.1") and "/demo-form/" in url:
        return "demo_form"
    return None


def _update(app_id: int, **values) -> None:
    values["updated_at"] = db.now()
    if "pending_questions" in values:
        values["pending_questions"] = json.dumps(values["pending_questions"], ensure_ascii=False)
    cols = ", ".join(f"{k} = ?" for k in values)
    with db.connect() as conn:
        conn.execute(f"UPDATE applications SET {cols} WHERE id = ?", (*values.values(), app_id))


def get_application(app_id: int) -> dict:
    with db.connect() as conn:
        row = conn.execute("""SELECT a.*, j.company, j.title, j.url AS job_url, j.apply_url,
                                     r.pdf_path AS resume_path, r.cover_note
                              FROM applications a JOIN jobs j ON j.id = a.job_id
                              LEFT JOIN resumes r ON r.id = a.resume_id WHERE a.id = ?""", (app_id,)).fetchone()
    if not row:
        raise LookupError("Application not found")
    app = dict(row)
    app["pending_questions"] = json.loads(app["pending_questions"] or "[]")
    s = SESSIONS.get(app_id)
    app["message"] = s.message if s else ""
    app["running"] = bool(s and s.is_alive())
    app["filled"] = dict(s.filled) if s else {}
    return app


def active_application() -> dict | None:
    """The newest application that still needs the user, if any."""
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM applications WHERE status NOT IN ('submitted','marked_applied','cancelled','failed') "
                           "ORDER BY id DESC LIMIT 1").fetchone()
    return get_application(row["id"]) if row else None


def start_apply(job_id: int, base_url: str, from_queue: bool = False) -> dict:
    """Called when the user clicks Apply, or by the apply queue (from_queue=True) for a job the user queued."""
    with _lock:
        for s in SESSIONS.values():
            if s.is_alive():
                raise RuntimeError("Another application is still in progress. Finish or cancel it first.")
        job = get_job(job_id)
        if job["stage"] in APPLIED_STAGES:
            raise RuntimeError(f"You already applied to this job (it's in '{job['stage']}'). If that's wrong, "
                               "change its stage in the Tracker first.")
        # Step 1: use the resume you approved; otherwise the current one (made now if there is none yet)
        latest = latest_resume(job_id)
        resume = latest if latest and latest["approved"] else build_resume(job_id)
        url = job.get("apply_url") or job.get("url") or ""
        if url.startswith("/"):
            url = urljoin(base_url, url)                               # demo jobs use local links
        method = form_type(url) if url else None
        now = db.now()
        with db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO applications(job_id, resume_id, method, status, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                (job_id, resume["id"], method or "manual", "starting" if method else "manual", now, now))
            app_id = cur.lastrowid
        db.log_event("apply_started", f"Apply started ({method or 'manual'})", job_id=job_id, application_id=app_id)
        if method:
            session = ApplySession(app_id, job, resume, url, from_queue=from_queue)
            SESSIONS[app_id] = session
            session.start()
        app = get_application(app_id)
        app["open_url"] = url
        app["resume_path"] = resume["pdf_path"]
        app["cover_note"] = resume["cover_note"]
        return app


def mark_applied(app_id: int) -> dict:
    """Manual applies (and 'it was submitted' after a check) end here."""
    app = get_application(app_id)
    _update(app_id, status="marked_applied", applied_at=db.now(), pending_questions=[])
    set_stage(app["job_id"], "applied")
    db.log_event("applied", "Marked as applied by you", job_id=app["job_id"], application_id=app_id)
    return get_application(app_id)


def session_for(app_id: int) -> "ApplySession":
    s = SESSIONS.get(app_id)
    if not s or not s.is_alive():
        raise RuntimeError("This application's browser session has ended. Click Apply again if needed.")
    return s


class ApplySession(threading.Thread):
    def __init__(self, app_id: int, job: dict, resume: dict, url: str, from_queue: bool = False):
        super().__init__(daemon=True, name=f"apply-{app_id}")
        self.app_id, self.job, self.resume, self.url = app_id, job, resume, url
        self.from_queue = from_queue
        self.cfg = load_config()
        self.message = "Starting…"
        self._wake = threading.Event()
        self._answers: dict | None = None
        self._save_answers = False
        self._confirmed = False
        self._resolution: str | None = None
        self._cancelled = False
        self._fields: dict[str, dict] = {}
        self._frames: dict[str, object] = {}
        self._combo_options: dict[str, list[str]] = {}
        self._code: str | None = None       # emailed security code (typed by the user, or read from their email)
        self._tried_codes: set[str] = set()
        self._submitted_at = datetime.now(timezone.utc)
        self._email_problem: str | None = None
        self.filled: dict[str, str] = {}    # label -> value JobBot typed, so the user can copy them if needed
        self.captchas_seen = 0

    # ----- called from the dashboard (other threads) -----
    def answer(self, answers: dict, save: bool) -> None:
        self._answers, self._save_answers = answers, save
        self._wake.set()

    def confirm(self) -> None:
        self._confirmed = True
        self._wake.set()

    def give_code(self, code: str) -> None:
        self._code = code
        self._wake.set()

    def resolve(self, submitted: bool) -> None:
        self._resolution = "yes" if submitted else "no"
        self._wake.set()

    def cancel(self) -> None:
        self._cancelled = True
        self._wake.set()

    # ----- helpers -----
    def _status(self, status: str, message: str, **extra) -> None:
        self.message = message
        _update(self.app_id, status=status, **extra)
        log.info("apply %s: %s - %s", self.app_id, status, message)
        # Tell the user's phone when JobBot needs them (or finished). Never blocks the apply.
        notify.application_update(self.app_id, status, message, self.job, extra.get("pending_questions"))

    def _wait(self, page) -> None:
        """Wait for the user, while keeping the browser responsive. Closing the window = cancel."""
        self._wake.clear()
        while not self._wake.is_set():
            page.wait_for_timeout(400)     # raises if the user closed the browser
        if self._cancelled:
            raise Cancelled()

    def _context(self, profile: dict) -> dict:
        cover_path = paths.RESUME_DIR / (Path(self.resume["pdf_path"]).stem + "_cover.txt")
        cover_path.write_text(self.resume["cover_note"] or "", encoding="utf-8")
        return {
            "profile": profile, "company": self.job["company"], "resume_path": self.resume["pdf_path"],
            "cover_note": self.resume["cover_note"], "cover_path": str(cover_path),
            "screening": self.resume["screening_answers"] or {}, "saved": F.load_saved_answers(),
        }

    def _scan(self, page) -> tuple[list[dict], bool]:
        all_fields, has_password = [], False
        self._frames = {}
        for n, frame in enumerate(page.frames):
            if n and not re.search(r"greenhouse|lever|demo-form", frame.url or ""):
                continue                    # only look inside job-board frames
            try:
                result = frame.evaluate(F.SCAN_JS, f"jb{n}_")
            except Exception:
                continue
            has_password = has_password or result["hasPassword"]
            for f in result["fields"]:
                self._frames[f["id"]] = frame
                all_fields.append(f)
        # Searchable dropdowns only show their choices after a click, so open each one once and read them
        for f in all_fields:
            if f["type"] == "combobox" and not f["value"]:
                if f["id"] not in self._combo_options:
                    self._combo_options[f["id"]] = self._read_combo_options(f)
                f["options"] = self._combo_options[f["id"]]
        return all_fields, has_password

    def _read_combo_options(self, f: dict) -> list[str]:
        """Open a searchable dropdown, read its choices, close it. Empty list = it only shows choices after typing."""
        frame = self._frames[f["id"]]
        try:
            frame.locator(f'[data-jobbot-id="{f["id"]}"]').click(timeout=3000)
            frame.page.wait_for_timeout(500)
            options = frame.evaluate(F.VISIBLE_OPTIONS_JS)
            frame.page.keyboard.press("Escape")
            return options
        except Exception as e:
            log.info("could not read the choices of %r: %s", f["label"], e)
            return []

    def _pick_combo_option(self, f: dict, value: str) -> None:
        """Type into a searchable dropdown and click the matching choice. Raises if nothing matches,
        so the field becomes a question for the user instead of a wrong answer."""
        frame = self._frames[f["id"]]
        loc = frame.locator(f'[data-jobbot-id="{f["id"]}"]')
        # A list we could read: type the full choice. A search box (e.g. "Location (City)"): type
        # only the first part ("Hyderabad"), because the full "Hyderabad, Telangana, India" finds nothing.
        typed = value if f["options"] else value.split(",")[0].strip()
        loc.click()
        loc.fill("")
        loc.press_sequentially(typed, delay=40)
        shown: list[str] = []
        for _ in range(8):                  # search results can take a few seconds to arrive
            frame.page.wait_for_timeout(500)
            shown = frame.evaluate(F.VISIBLE_OPTIONS_JS)
            if shown:
                break
        pick = F.choose_option(value, shown)
        if pick is None and not f["options"]:
            # Search box: choose the result that contains every part of the profile value,
            # e.g. "Hyderabad, Telangana, India" (and not "Hyderabad, Sindh, Pakistan")
            parts = [p.strip().lower() for p in value.split(",") if p.strip()]
            pick = next((o for o in shown if all(p in o.lower() for p in parts)), None)
        if pick is None:
            frame.page.keyboard.press("Escape")
            raise ValueError(f"no choice matching '{value}'")
        options = frame.locator("[role=option], .select__option")
        for i in range(options.count()):
            opt = options.nth(i)
            if opt.is_visible() and opt.inner_text().strip() == pick:
                opt.click()
                return
        frame.page.keyboard.press("Escape")
        raise ValueError(f"could not click the choice '{pick}'")

    def _fill(self, f: dict, value: str) -> None:
        frame = self._frames[f["id"]]
        loc = frame.locator(f'[data-jobbot-id="{f["id"]}"]')
        kind = f["type"]
        if kind == "file":
            loc.set_input_files(value)
        elif kind == "select":
            option = F.choose_option(value, f["options"]) or value
            loc.select_option(label=option)
        elif kind in ("radio", "checkbox") and f.get("option_ids"):
            if f.get("single_checkbox"):
                if value.lower().startswith("y"):
                    loc.check(force=True)
                return
            for opt, oid in zip(f["options"], f["option_ids"]):
                if opt == value or opt.lower() == value.lower():
                    frame.locator(f'[data-jobbot-id="{oid}"]').check(force=True)
                    return
            raise ValueError(f"no option '{value}'")
        elif kind == "combobox":
            self._pick_combo_option(f, value)
        else:
            loc.fill(value)

    def _fill_all(self, fills) -> list[dict]:
        problems = []
        for f, value in fills:
            try:
                self._fill(f, value)
                label = F.norm_label(f.get("label") or f.get("name") or "")
                if f.get("type") != "file" and label:
                    self.filled[label] = str(value)      # for "copy my answers" (normal-browser fallback)
            except Exception as e:
                log.info("could not fill %r: %s", f["label"], e)
                problems.append(F._question(f, "manual", "JobBot couldn't fill this one - please fill it in the browser."))
        return problems

    def _submit_button(self, page):
        pattern = re.compile(r"^\s*(submit( application)?|send application|apply( now)?)\s*$", re.I)
        for frame in page.frames:
            for role in ("button", "link"):
                loc = frame.get_by_role(role, name=pattern)
                for i in range(loc.count()):
                    if loc.nth(i).is_visible():
                        return loc.nth(i)
            loc = frame.locator("button[type=submit], input[type=submit]")
            for i in range(loc.count()):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
        return None

    def _succeeded(self, page) -> bool:
        if re.search(r"thank|confirm|success|submitted", page.url, re.I):
            return True
        for frame in page.frames:
            try:
                if SUCCESS_TEXT.search(frame.inner_text("body", timeout=2000)):
                    return True
            except Exception:
                pass
        return False

    # ----- captchas ("prove you're a person") -----
    def _captcha(self, page) -> dict:
        """{'challenge': bool, 'checkbox': bool} for the page and its job-board frames."""
        found = {"challenge": False, "checkbox": False}
        for n, frame in enumerate(page.frames):
            url = frame.url or ""
            # Look from the form's side; the captcha's own frames are what we're looking FOR
            if re.search(r"recaptcha|hcaptcha|challenges\.cloudflare", url):
                continue
            if n and not re.search(r"greenhouse|lever|demo-form", url):
                continue
            try:
                r = frame.evaluate(F.CAPTCHA_JS)
            except Exception:
                continue
            found["challenge"] = found["challenge"] or bool(r.get("challenge"))
            found["checkbox"] = found["checkbox"] or bool(r.get("checkbox"))
        return found

    def _wait_for_captcha(self, page) -> bool:
        """A captcha appeared. JobBot does NOT solve it: it shows the browser to the user and waits
        until the person has solved it. Returns True if the user chose to finish in the browser."""
        try:
            page.bring_to_front()
        except Exception:
            pass
        self._status("captcha_needed", "The site wants to check that a real person is applying. "
                     "Solve the check in the browser window (it's now in front). If the page doesn't continue by itself "
                     "afterwards, click Submit in that window. JobBot follows along.",
                     pending_questions=[])
        db.log_event("captcha", "Captcha shown - waiting for you to solve it", job_id=self.job["id"],
                     application_id=self.app_id)
        self._resolution = None
        waited = 0.0
        while self._captcha(page)["challenge"]:
            page.wait_for_timeout(1000)     # keeps the browser responsive; raises if the window was closed
            waited += 1
            if self._cancelled:
                raise Cancelled()
            if self._resolution is not None:        # "I'll finish in the browser myself"
                self._ask_user_to_check(page, "Finish the check and submit in the browser window, "
                                              "then tell JobBot whether it was submitted.")
                return True
            if waited > 15 * 60:            # 15 minutes: the user has probably walked away
                self._ask_user_to_check(page, "The check was still showing after 15 minutes. If you finished it and "
                                              "submitted in the browser, tell JobBot what happened.")
                return True
        self._status("submitting", "Check done. Waiting for the site's confirmation…")
        return False

    def _finish_success(self, page, how: str) -> None:
        shot = paths.SCREENSHOT_DIR / f"application_{self.app_id}_{re.sub(r'[^A-Za-z0-9]+', '-', self.job['company'])}.png"
        try:
            page.screenshot(path=str(shot), full_page=True)
        except Exception:
            shot = None
        self._status("submitted", "Application submitted.", applied_at=db.now(),
                     screenshot_path=str(shot) if shot else None, pending_questions=[])
        set_stage(self.job["id"], "applied")
        db.log_event("applied", f"Application submitted ({how})", job_id=self.job["id"], application_id=self.app_id,
                     data={"screenshot": str(shot) if shot else None})

    # ----- the main flow -----
    def _open_browser(self, p):
        """A visible Chromium window that keeps its cookies between applications, like a normal browser.
        Logins you do yourself are remembered, and sites see a returning visitor instead of a brand-new
        one every time, so they show "are you a person?" checks less often. Nothing is faked: the browser
        still says it is automated. The folder (paths.BROWSER_PROFILE_DIR) holds cookies, so it stays on
        this computer, outside the project folder."""
        profile_dir = paths.BROWSER_PROFILE_DIR
        profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            return p.chromium.launch_persistent_context(str(profile_dir), headless=False, no_viewport=True,
                                                        args=["--start-maximized"])
        except Exception as e:
            # e.g. the profile is still locked by a window that didn't close properly
            log.warning("Saved browser profile unavailable (%s); using a fresh browser", str(e).splitlines()[0])
            browser = p.chromium.launch(headless=False, args=["--start-maximized"])
            return browser.new_context(no_viewport=True)

    def run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                context = self._open_browser(p)
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    self._run(page)
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
        except Cancelled:
            self._status("cancelled", "Cancelled.", pending_questions=[])
            db.log_event("apply_cancelled", "Apply cancelled", job_id=self.job["id"], application_id=self.app_id)
        except Exception as e:
            closed = "closed" in str(e).lower() or "target page" in str(e).lower()
            if closed and not self._cancelled:
                msg = "The browser window was closed before submitting."
            else:
                log.exception("apply failed")
                msg = f"Something went wrong while applying: {str(e).splitlines()[0][:200]}"
            self._status("failed" if not closed else "cancelled", msg, error=msg, pending_questions=[])

    def _run(self, page) -> None:
        self._status("filling", "Opening the application page…")
        page.goto(self.url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        if self.cfg_type == "lever_form" and "/apply" not in page.url:
            page.goto(page.url.rstrip("/") + "/apply", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
        # Some sites show a "checking you're a person" screen before the form even appears
        if self._captcha(page)["challenge"]:
            if self._wait_for_captcha(page):
                return
            page.wait_for_timeout(2500)

        profile = load_profile()
        ctx = self._context(profile)
        asked: set[str] = set()
        saw_form = False

        for _round in range(4):
            found, has_password = self._scan(page)
            saw_form = saw_form or bool(found)
            if has_password:
                # hard rule 5: never type passwords - the user logs in themselves
                self._status("login_needed", "This site needs you to log in. Log in yourself in the browser window, "
                             "then click Continue in the dashboard.")
                self._wait(page)
                continue
            fills, questions, self._fields = F.plan(found, ctx, asked)
            self._status("filling", f"Filling {len(fills)} fields…")
            questions = self._fill_all(fills) + questions
            if not questions:
                break
            self._status("waiting_user", f"{len(questions)} question(s) need your answer.", pending_questions=questions)
            self._answers = None
            self._wait(page)
            answers = self._answers or {}
            for q in questions:
                asked.add(F.norm_label(q["label"]))
                value = str(answers.get(q["fid"], "")).strip()
                if not value or q["kind"] == "manual":
                    continue
                if self._save_answers:      # the user ticked "save my answers for next time"
                    F.save_answer(q["label"], value)
                f = self._fields.get(q["fid"])
                if f:
                    for problem in self._fill_all([(f, value)]):
                        log.info("answer not filled: %s", problem["label"])
            page.wait_for_timeout(800)   # new fields can appear after an answer

        if not saw_form:
            # The job may have closed, or the page needs a click first. Never pretend: let the user handle it.
            self._ask_user_to_check(page, "JobBot couldn't find an application form on this page (the job may be closed). "
                                          "If you can, fill it in and submit in the browser, then tell JobBot what happened.")
            return

        # Review & submit
        # Queued jobs use the queue's own setting (the user approved them when queueing)
        mode_cfg = self.cfg.get("queue" if self.from_queue else "apply", {}) or {}
        if mode_cfg.get("submit_mode", "confirm") != "direct":
            msg = "Check the filled form in the browser window. When it looks right, click \"Confirm submit\" here."
            if self._captcha(page)["checkbox"]:
                msg = ("This form has an \"I'm not a robot\" box. Tick it yourself in the browser window, check the "
                       "filled form, then click \"Confirm submit\" here.")
            self._status("ready_to_submit", msg, pending_questions=[])
            self._confirmed = False
            while not self._confirmed:
                self._wait(page)

        self._status("submitting", "Submitting…")
        button = self._submit_button(page)
        if button is None:
            self._ask_user_to_check(page, "JobBot couldn't find the Submit button. Please submit in the browser yourself.")
            return
        self._submitted_at = datetime.now(timezone.utc)   # only emails after this moment are looked at
        button.click()
        codes_entered = 0
        code_box_checks = 0                 # how many checks in a row the code box was still showing
        waited = 0
        while waited < 45:                  # up to ~90 seconds, not counting time spent on a captcha or code
            page.wait_for_timeout(2000)
            waited += 1
            if self._succeeded(page):
                self._finish_success(page, "auto")
                page.wait_for_timeout(2500)
                return
            # A captcha: the person solves it in the browser; JobBot waits, then carries on.
            if self._captcha(page)["challenge"]:
                self.captchas_seen += 1
                if self.captchas_seen >= 3:
                    # Sites can tell this window is controlled by JobBot, and some then ask again and again.
                    # Don't loop: let the person finish here or in their normal browser (answers copied).
                    self._ask_user_to_check(page, NORMAL_BROWSER_HINT)
                    return
                if self._wait_for_captcha(page):
                    return                  # the user chose to finish in the browser and told us the result
                # JobBot does NOT press Submit again here: on Lever that started a brand-new captcha every time.
                # The site continues by itself; if it doesn't, the person clicks Submit in the window.
                waited = 0
                continue
            # Some sites (e.g. Greenhouse) email a security code after Submit. The user reads their own
            # email and types the code in the dashboard; JobBot never opens the user's inbox.
            if codes_entered < 3 and self._code_boxes(page):
                code_box_checks += 1
                # Ask right away the first time. After a code was entered, give the site ~6 seconds
                # before deciding the code was wrong and asking again.
                if codes_entered == 0 or code_box_checks >= 3:
                    if self._enter_code(page, again=codes_entered > 0):
                        return              # the user chose to finish in the browser and told us the result
                    codes_entered += 1
                    code_box_checks = 0
                    waited = 0
            else:
                code_box_checks = 0
        self._ask_user_to_check(page, "JobBot couldn't see a confirmation. If the form shows errors or a captcha, "
                                "fix it and submit in the browser, then tell JobBot what happened.")

    # ----- emailed security code -----
    def _code_boxes(self, page):
        """(frame, number of boxes) if the page is asking for an emailed code, else None."""
        for n, frame in enumerate(page.frames):
            if n and not re.search(r"greenhouse|lever|demo-form", frame.url or ""):
                continue
            try:
                count = frame.evaluate(F.CODE_INPUTS_JS)
            except Exception:
                continue
            if count:
                return frame, count
        return None

    def _read_code_from_email(self) -> None:
        """Runs in its own thread: wait for the code email, then hand the code over like a typed one."""
        stop = lambda: self._code is not None or self._resolution is not None or self._cancelled
        try:
            code = email_code.wait_for_code(self.cfg, self._submitted_at, self._tried_codes, stop)
            if code is None and not stop():
                self._email_problem = "JobBot couldn't find the code email (it can take a few minutes)."
            elif code and not stop():
                self.give_code(code)
                return
        except email_code.EmailCodeError as e:
            self._email_problem = f"Couldn't read your email: {e}"
        except Exception as e:
            log.info("reading the code email failed: %s", e)
            self._email_problem = "Couldn't read your email."
        self._wake.set()

    def _enter_code(self, page, again: bool) -> bool:
        """Ask the user for the code in the dashboard, type it into the form, and submit again.
        Returns True if the user chose to finish in the browser instead (the flow is then over)."""
        auto = email_code.is_enabled(self.cfg)
        if auto:
            msg = ("That code didn't work. JobBot is checking your email for a newer one… (or type it here)"
                   if again else
                   "The site emailed you a security code. JobBot is reading it from your email… (or type it here)")
        else:
            msg = ("That code didn't work. Check your email for the newest code and type it here."
                   if again else
                   "The site emailed you a security code. Open your email, copy the code and type it here.")
        self._status("code_needed", msg, pending_questions=[])
        self._code, self._resolution, self._email_problem = None, None, None
        if auto:
            threading.Thread(target=self._read_code_from_email, daemon=True, name=f"email-code-{self.app_id}").start()
        while not self._code and self._resolution is None:
            # Short polling (not _wait): the code can come from the dashboard or from the email thread
            page.wait_for_timeout(400)      # keeps the browser responsive; raises if the window was closed
            if self._cancelled:
                raise Cancelled()
            if self._email_problem and not self._code:
                # Reading the email didn't work: say why, and let the user type the code
                self._status("code_needed", self._email_problem + " Open your email and type the code here.")
                self._email_problem = None
        if not self._code:                  # "I'll finish in the browser myself"
            self._ask_user_to_check(page, "Type the code and submit in the browser window, "
                                          "then tell JobBot whether it was submitted.")
            return True
        code = re.sub(r"\s+", "", self._code)
        self._tried_codes.add(code)
        found = self._code_boxes(page)
        if not found:                       # the user may have typed it in the browser already
            self._status("submitting", "Checking whether the application went through…")
            return False
        frame, count = found
        if count > 1 and len(code) == count:
            # One box per character (common for codes): type one character into each box
            for i, ch in enumerate(code):
                frame.locator(f'[data-jobbot-code="{i}"]').fill(ch)
        else:
            frame.locator('[data-jobbot-code="0"]').fill(code)
        self._status("submitting", "Code entered. Submitting again…")
        page.wait_for_timeout(1500)
        if not self._succeeded(page):
            button = self._submit_button(page)
            if button is not None:
                button.click()
        return False

    def _ask_user_to_check(self, page, message: str) -> None:
        warned = False
        while True:
            self._status("check_browser", message, pending_questions=[])
            self._resolution = None
            while self._resolution is None:     # wait for "It was submitted" / "Not submitted"
                self._wait(page)
            if self._resolution == "no":
                raise Cancelled()
            # Double-check before recording an application that didn't go through (seen on GitLab: the page was
            # still waiting for the emailed security code when "It was submitted" was clicked).
            try:
                still_code = bool(self._code_boxes(page)) and not self._succeeded(page)
            except Exception:
                still_code = False
            if still_code and not warned:
                warned = True
                message = ("The page is still asking for the security code from your email, so it isn't submitted yet. "
                           "Type the code in the browser window and click Submit there, then tell JobBot.")
                continue
            break
        self._finish_success(page, "confirmed by you")

    @property
    def cfg_type(self) -> str | None:
        return form_type(self.url)
