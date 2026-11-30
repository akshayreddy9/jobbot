"""Your private Telegram bot: control JobBot from your phone.

Setup (Settings -> Telegram): create a bot with @BotFather, paste its token, then send
"/start <pairing code>" to your bot. Only that one chat (your phone) can control JobBot;
everyone else is ignored.

How it works: JobBot asks Telegram for new messages ("long polling") from your laptop, so no
server, port forwarding or public address is needed. It only works while JobBot is running.

Safety: the phone can do what the dashboard can do, nothing more. Submitting still needs your
tap (Confirm submit / Send), captchas are still solved by you in the browser on the laptop.
"""
import html
import json
import logging
import secrets
import threading
from pathlib import Path

import httpx

from . import apply_queue, brief, coach, db, digest, happenings, jobs, outreach, power, state, usage
from .apply import runner
from .config import load_config, save_config
from .location import canonical_country
from .profile import load_profile
from .resume.builder import approve_resume, build_resume, latest_resume

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"
BOT: "TelegramBot | None" = None          # the running bot (None when Telegram is off)

HELP = """🤖 <b>JobBot on your phone</b>
/status - what JobBot is doing now
/today - today's digest
/jobs - best new jobs · /jobs remote · /jobs India · /jobs fit
/queue - the apply queue  · /pause · /resume
/apply 12 - apply to job #12 now (browser opens on the laptop)
/fetch - look for new jobs now
/outbox - application emails waiting for your Send
/email 12 hr@company.com - draft an email for job #12
/events - upcoming hackathons, walk-ins, events
/brief 12 - fit, gaps and red flags for job #12
/coach &lt;question&gt; - ideas for a written application question
/usage - AI usage · /battery - laptop battery
/activity - recent activity · /cancel - stop the current application"""


class TelegramError(Exception):
    pass


def esc(text) -> str:
    return html.escape(str(text if text is not None else ""), quote=False)


def pair_code() -> str:
    """The code the user sends as '/start <code>' to pair their phone (shown in Settings)."""
    code = db.get_setting("telegram_pair_code")
    if not code:
        code = new_pair_code()
    return code


def new_pair_code() -> str:
    code = f"{secrets.randbelow(900000) + 100000}"
    db.set_setting("telegram_pair_code", code)
    return code


class TelegramBot:
    def __init__(self, token: str, transport=None):
        self.token = token.strip()
        self._transport = transport          # tests pass a fake; None = real Telegram over HTTPS
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.offset = 0
        self.username = ""
        # What the next plain-text message from the user is for: ("answer", app_id, idx) | ("code", app_id) | ("coach",)
        self.awaiting: tuple | None = None
        # Questions being answered on the phone, per application: {"questions": [...], "answers": {}, "idx": 0}
        self.forms: dict[int, dict] = {}

    # ---------- talking to Telegram ----------
    def call(self, method: str, data: dict | None = None, files: dict | None = None, timeout: float = 40) -> dict:
        if self._transport:
            return self._transport(method, data or {}, files)
        url = API.format(token=self.token, method=method)
        try:
            if files:
                resp = httpx.post(url, data=data or {}, files=files, timeout=timeout)
            else:
                resp = httpx.post(url, json=data or {}, timeout=timeout)
            body = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TelegramError(f"Couldn't reach Telegram: {e}") from e
        if not body.get("ok"):
            raise TelegramError(body.get("description") or "Telegram refused the request")
        return body.get("result")

    def chat_id(self) -> str:
        return str((load_config().get("telegram") or {}).get("chat_id") or "")

    def paired(self) -> bool:
        return bool(self.chat_id())

    def send(self, text: str, buttons: list[list[tuple[str, str]]] | None = None, chat_id: str | None = None) -> None:
        chat = chat_id or self.chat_id()
        if not chat:
            return
        for start in range(0, max(len(text), 1), 3900):       # Telegram's limit is 4096 characters
            data = {"chat_id": chat, "text": text[start:start + 3900], "parse_mode": "HTML",
                    "disable_web_page_preview": True}
            if buttons and start + 3900 >= len(text):
                data["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row]
                                                            for row in buttons]}
            self.call("sendMessage", data)

    def send_async(self, text: str, buttons=None) -> None:
        threading.Thread(target=self._safe, args=(self.send, text, buttons), daemon=True).start()

    def send_document(self, path: str, caption: str = "", buttons=None) -> None:
        p = Path(path)
        data = {"chat_id": self.chat_id(), "caption": caption[:1000], "parse_mode": "HTML"}
        if buttons:
            data["reply_markup"] = json.dumps({"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row]
                                                                   for row in buttons]})
        with open(p, "rb") as f:
            self.call("sendDocument", data, files={"document": (p.name, f, "application/pdf")}, timeout=120)

    def _safe(self, fn, *args):
        try:
            fn(*args)
        except Exception as e:
            log.warning("Telegram: %s", e)

    # ---------- the polling loop ----------
    def start(self) -> None:
        try:
            me = self.call("getMe")
            self.username = me.get("username", "")
        except TelegramError as e:
            log.warning("Telegram bot not started: %s", e)
            raise
        self._thread = threading.Thread(target=self._loop, daemon=True, name="telegram")
        self._thread.start()
        log.info("Telegram bot @%s running", self.username)

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                updates = self.call("getUpdates", {"offset": self.offset, "timeout": 25,
                                                   "allowed_updates": ["message", "callback_query"]}, timeout=35)
            except TelegramError as e:
                log.info("Telegram polling problem (will retry): %s", e)
                self._stop.wait(10)
                continue
            for u in updates or []:
                self.offset = max(self.offset, u["update_id"] + 1)
                try:
                    self.handle_update(u)
                except Exception:
                    log.exception("Telegram update failed")

    # ---------- incoming messages ----------
    def handle_update(self, u: dict) -> None:
        if "callback_query" in u:
            cq = u["callback_query"]
            chat = str(cq.get("message", {}).get("chat", {}).get("id", ""))
            try:
                self.call("answerCallbackQuery", {"callback_query_id": cq["id"]})
            except TelegramError:
                pass
            if chat and chat == self.chat_id():
                self.on_button(cq.get("data") or "")
            return
        msg = u.get("message") or {}
        chat = str(msg.get("chat", {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not chat or not text:
            return
        if not self.paired() or chat != self.chat_id():
            self.on_stranger(chat, text)
            return
        if text.startswith("/"):
            parts = text.split(maxsplit=1)
            cmd = parts[0][1:].split("@")[0].lower()
            self.awaiting = None if cmd != "coach" else self.awaiting
            self.on_command(cmd, parts[1].strip() if len(parts) > 1 else "")
        else:
            self.on_text(text)

    def on_stranger(self, chat: str, text: str) -> None:
        """Only the paired phone may use the bot. Pairing = '/start <code from Settings>'."""
        parts = text.split()
        if parts and parts[0].startswith("/start") and len(parts) > 1 and not self.paired():
            if secrets.compare_digest(parts[1], pair_code()):
                cfg = load_config()
                cfg.setdefault("telegram", {})["chat_id"] = chat
                save_config(cfg)
                new_pair_code()                 # one-time code
                db.log_event("telegram_paired", "Telegram phone paired")
                self.send("✅ Paired! This chat now controls your JobBot.\n\n" + HELP, chat_id=chat)
                return
            self.send("That pairing code isn't right. Check Settings → Telegram in JobBot.", chat_id=chat)
            return
        if parts and parts[0].startswith("/start"):
            self.send("This is a private JobBot. It only answers its owner.", chat_id=chat)

    # ---------- commands ----------
    def on_command(self, cmd: str, arg: str) -> None:
        handlers = {
            "start": lambda: self.send(HELP), "help": lambda: self.send(HELP),
            "status": self.cmd_status, "today": lambda: self.send(esc(digest.digest_text())),
            "digest": lambda: self.send(esc(digest.digest_text())),
            "jobs": lambda: self.cmd_jobs(arg), "queue": self.cmd_queue,
            "pause": lambda: self.set_paused(True), "resume": lambda: self.set_paused(False),
            "apply": lambda: self.cmd_apply(arg), "fetch": self.cmd_fetch, "outbox": self.cmd_outbox,
            "email": lambda: self.cmd_email(arg),
            "events": lambda: self.send(esc(happenings.as_text(happenings.list_events("upcoming")))),
            "brief": lambda: self.cmd_brief(arg), "coach": lambda: self.cmd_coach(arg),
            "usage": lambda: self.send(esc(usage.as_text())), "battery": self.cmd_battery,
            "activity": self.cmd_activity, "cancel": self.cmd_cancel,
        }
        handler = handlers.get(cmd)
        if not handler:
            self.send("I don't know that command. Send /help.")
            return
        try:
            handler()
        except (ValueError, LookupError, RuntimeError, outreach.OutreachError) as e:
            self.send(f"⚠️ {esc(e)}")

    def cmd_status(self) -> None:
        cfg = load_config()
        q = apply_queue.status(cfg)
        lines = [f"Queue: {q['queued']} waiting · {q['started_today']}/{q['max_per_day']} started today"
                 + (" · ⏸ paused" if q["paused"] else f" · hours {q['hours']}")]
        reason = apply_queue.why_waiting(cfg)
        if q["queued"] and reason:
            lines.append(f"Next apply: {reason}")
        app = runner.active_application()
        if app:
            lines.append(f"Now: {app['title']} · {app['company']} - {app['status']}: {app.get('message') or ''}")
        b = power.battery()
        if b:
            lines.append(f"Battery: {b['percent']}% {'(charging)' if b['plugged'] else '(on battery)'}")
        last = db.get_setting("last_fetch_at")
        lines.append(f"Last job fetch: {last[:16].replace('T', ' ') if last else 'never'}")
        self.send(esc("\n".join(lines)))

    def job_buttons(self, j: dict) -> list[list[tuple[str, str]]]:
        row = [("📄 Resume", f"r:{j['id']}"), ("📝 Brief", f"b:{j['id']}")]
        row2 = [("⏭ Skip", f"s:{j['id']}")]
        if j.get("auto_apply", True):
            row2.insert(0, ("➕ Queue", f"q:{j['id']}"))
        return [row, row2]

    def cmd_jobs(self, arg: str) -> None:
        """/jobs · /jobs fit · /jobs remote · /jobs India · /jobs remote India"""
        words = arg.lower().split()
        label = next((w for w in words if w in ("fit", "stretch")), "")
        remote = "remote" if "remote" in words else ""
        rest = " ".join(w for w in words if w not in ("fit", "stretch", "remote"))
        country = canonical_country(rest) or ""
        rows = [j for j in jobs.list_jobs(remote=remote, country=country, label=label, limit=200)
                if j["stage"] in ("new", "ready") and j["fit_label"] != "skip"][:5]
        if not rows:
            self.send("No new matching jobs. Try /fetch, or fewer filters (e.g. /jobs remote, /jobs India).")
            return
        for j in rows:
            url = j.get("apply_url") or j.get("url") or ""
            j["auto_apply"] = url.startswith("/demo-form/") or bool(runner.form_type(url))
            where = ("🌍 Remote" + (" (worldwide)" if j.get("worldwide") else "")) if j.get("remote") else esc(j['location'] or '')
            text = (f"<b>#{j['id']} {esc(j['title'])}</b>\n{esc(j['company'])} · {where}"
                    + (f" · via {esc(j['via'])}" if j.get("via") else "") + "\n"
                    f"Fit {j['fit_score']} ({j['fit_label']})"
                    + (f"\n✅ {esc(', '.join(j['matched_skills'][:6]))}" if j["matched_skills"] else "")
                    + (f"\n❌ {esc(', '.join(j['missing_skills'][:6]))}" if j["missing_skills"] else "")
                    + ("" if j["auto_apply"] else "\n(manual site: apply yourself, or /email it)"))
            self.send(text, self.job_buttons(j))

    def cmd_queue(self) -> None:
        cfg = load_config()
        items = apply_queue.list_queue()
        q = apply_queue.status(cfg)
        head = f"Apply queue: {q['queued']} waiting" + (" · ⏸ paused" if q["paused"] else "")
        reason = apply_queue.why_waiting(cfg)
        if items and reason:
            head += f"\nNext: {reason}"
        self.send(esc(head), [[("▶ Resume" if q["paused"] else "⏸ Pause", "qu" if q["paused"] else "qp")]])
        for it in items[:8]:
            self.send(f"{'🔄' if it['status'] == 'running' else '⏳'} #{it['job_id']} {esc(it['title'])} · {esc(it['company'])}",
                      None if it["status"] == "running" else [[("❌ Remove", f"qr:{it['job_id']}")]])

    def set_paused(self, paused: bool) -> None:
        cfg = load_config()
        cfg.setdefault("queue", {})["paused"] = paused
        save_config(cfg)
        self.send("⏸ Queue paused." if paused else "▶ Queue resumed.")

    def _job_id(self, arg: str) -> int:
        token = (arg.split() or [""])[0].lstrip("#")
        if not token.isdigit():
            raise ValueError("Add the job number, e.g. /brief 12 (numbers are shown in /jobs).")
        return int(token)

    def cmd_apply(self, arg: str) -> None:
        job_id = self._job_id(arg)
        self.send("Starting… a browser window opens on your laptop.")
        app = runner.start_apply(job_id, state.BASE_URL)
        if app["status"] == "manual":
            self.send(f"This site can't be filled automatically. Apply here yourself:\n{esc(app.get('open_url') or '')}\n"
                      f"Resume file on your laptop: {esc(app.get('resume_path') or '')}",
                      [[("✅ I applied", f"m:{app['id']}"), ("✖ Cancel", f"x:{app['id']}")]])

    def cmd_fetch(self) -> None:
        self.send("🔎 Looking for new jobs…")
        cfg = load_config()
        r = jobs.fetch_new_jobs(cfg, load_profile())
        ev = happenings.fetch_feeds((cfg.get("events") or {}).get("feeds") or [])
        text = f"Found {r['found']}: {r['added']} new, {r['filtered_out']} filtered out."
        if ev["added"]:
            text += f"\n{ev['added']} new event(s)."
        if r["warnings"]:
            text += "\n" + "\n".join(r["warnings"][:3])
        self.send(esc(text) + ("\nSend /jobs to see them." if r["added"] else ""))

    def cmd_outbox(self) -> None:
        cfg = load_config()
        drafts = outreach.list_outbox("draft")
        s = outreach.summary()
        limit = (cfg.get("outreach") or {}).get("max_per_day", 15)
        self.send(esc(f"Outbox: {len(drafts)} draft(s) · sent today {s['sent_today']}/{limit}"
                      + ("" if (cfg.get("outreach") or {}).get("enabled") else "\nSending is OFF (Settings → Outreach).")))
        for d in drafts[:5]:
            self.send_draft(d)

    def send_draft(self, d: dict) -> None:
        body = d["body"] if len(d["body"]) < 900 else d["body"][:900] + "…"
        self.send(f"✉️ <b>{'Follow-up' if d['kind'] == 'followup' else 'Draft'} #{d['id']}</b> to {esc(d['to_addr'])}\n"
                  f"<b>{esc(d['subject'])}</b>\n\n{esc(body)}"
                  + ("\n📎 resume attached" if d.get("attach_path") else ""),
                  [[("📤 Send", f"es:{d['id']}"), ("🗑 Discard", f"ed:{d['id']}")]])

    def cmd_email(self, arg: str) -> None:
        parts = arg.split()
        job_id = self._job_id(arg)
        to = parts[1] if len(parts) > 1 else None
        self.send("Drafting… (the resume may need building first)")
        self.send_draft(outreach.draft_for_job(job_id, to))

    def cmd_brief(self, arg: str) -> None:
        job_id = self._job_id(arg)
        self.send(esc(brief.as_text(brief.build_brief(job_id, use_ai=True))))

    def cmd_coach(self, arg: str) -> None:
        if not arg:
            self.awaiting = ("coach",)
            self.send("Send me the question from the form (just paste it).")
            return
        self.send("💡 Thinking…")
        self.send(esc(coach.as_text(coach.coach(arg))))

    def cmd_battery(self) -> None:
        b = power.battery()
        self.send("No battery found (desktop?)." if not b else
                  f"🔋 {b['percent']}% {'(charging)' if b['plugged'] else '(on battery)'}")

    def cmd_activity(self) -> None:
        with db.connect() as conn:
            rows = conn.execute("SELECT e.created_at, e.message, j.company FROM events e LEFT JOIN jobs j ON j.id = e.job_id "
                                "ORDER BY e.id DESC LIMIT 15").fetchall()
        self.send(esc("\n".join(f"{r['created_at'][5:16].replace('T', ' ')} {r['message']}"
                                + (f" ({r['company']})" if r["company"] else "") for r in rows) or "No activity yet."))

    def cmd_cancel(self) -> None:
        app = runner.active_application()
        if not app:
            self.send("Nothing is being applied to right now.")
            return
        self.on_button(f"x:{app['id']}")

    # ---------- plain text (answers to what the bot asked) ----------
    def on_text(self, text: str) -> None:
        waiting, self.awaiting = self.awaiting, None
        if not waiting:
            self.send("Send /help to see what I can do.")
            return
        kind = waiting[0]
        try:
            if kind == "code":
                runner.session_for(waiting[1]).give_code(text)
                self.send("Got it - typing the code into the form…")
            elif kind == "answer":
                self.record_answer(waiting[1], waiting[2], text)
            elif kind == "coach":
                self.cmd_coach(text)
        except (ValueError, LookupError, RuntimeError) as e:
            self.send(f"⚠️ {esc(e)}")

    # ---------- buttons ----------
    def on_button(self, data: str) -> None:
        parts = data.split(":")
        kind, rest = parts[0], parts[1:]
        try:
            if kind == "r":
                threading.Thread(target=self._safe, args=(self.send_resume, int(rest[0])), daemon=True).start()
            elif kind == "ap":
                r = approve_resume(int(rest[0]))
                self.send(f"✅ Resume approved. Queue it?", [[("➕ Queue", f"q:{r['job_id']}")]])
            elif kind == "b":
                self.cmd_brief(rest[0])
            elif kind == "q":
                apply_queue.add(int(rest[0]))
                reason = apply_queue.why_waiting(load_config())
                self.send("➕ Queued." + (f" Next apply: {esc(reason)}." if reason else " Starting soon."))
            elif kind == "qr":
                apply_queue.remove(int(rest[0]))
                self.send("Removed from the queue.")
            elif kind in ("qp", "qu"):
                self.set_paused(kind == "qp")
            elif kind == "s":
                jobs.set_stage(int(rest[0]), "skipped")
                self.send("⏭ Skipped.")
            elif kind == "ok":
                runner.session_for(int(rest[0])).confirm()
                self.send("📤 Submitting…")
            elif kind == "x":
                app_id = int(rest[0])
                s = runner.SESSIONS.get(app_id)
                if s and s.is_alive():
                    s.cancel()
                else:
                    runner._update(app_id, status="cancelled", pending_questions=[])
                self.send("Cancelled.")
            elif kind in ("y", "n"):
                runner.session_for(int(rest[0])).resolve(kind == "y")
            elif kind == "c":
                runner.session_for(int(rest[0])).answer({}, False)
            elif kind == "m":
                runner.mark_applied(int(rest[0]))
                self.send("✅ Marked as applied.")
            elif kind == "a":
                self.choose_answer(int(rest[0]), int(rest[1]), int(rest[2]))
            elif kind == "ad":
                self.finish_answers(int(rest[0]), rest[1] == "1")
            elif kind == "es":
                outreach.send(int(rest[0]), load_config())
                self.send("📤 Sent.")
            elif kind == "ed":
                outreach.discard(int(rest[0]))
                self.send("🗑 Discarded.")
        except (ValueError, LookupError, RuntimeError, outreach.OutreachError) as e:
            self.send(f"⚠️ {esc(e)}")

    def send_resume(self, job_id: int) -> None:
        r = latest_resume(job_id)
        if not r:
            self.send("📄 Building a tailored resume… (up to a minute with AI)")
            r = build_resume(job_id)
        caption = f"ATS match {r['ats_score']}% · v{r['version']}" + (" · ✅ approved" if r["approved"] else "")
        buttons = [[("✅ Approve", f"ap:{r['id']}"), ("➕ Queue", f"q:{job_id}")]] if not r["approved"] else \
            [[("➕ Queue", f"q:{job_id}")]]
        self.send_document(r["pdf_path"], esc(caption), buttons)

    # ---------- the apply flow asking for help ----------
    def on_application_update(self, app_id: int, status: str, message: str, job: dict, questions: list) -> None:
        name = f"{esc(job.get('title'))} · {esc(job.get('company'))}"
        if status == "waiting_user" and questions:
            self.forms[app_id] = {"questions": questions, "answers": {}, "idx": 0}
            self.send_async(f"❓ <b>{name}</b>\nJobBot needs {len(questions)} answer(s). I'll ask one by one.")
            threading.Thread(target=self._safe, args=(self.ask_next, app_id), daemon=True).start()
        elif status == "ready_to_submit":
            self.send_async(f"✅ <b>Ready to submit</b>: {name}\n{esc(message)}",
                            [[("📤 Confirm submit", f"ok:{app_id}"), ("✖ Cancel", f"x:{app_id}")]])
        elif status == "captcha_needed":
            self.send_async(f"🧩 <b>Captcha</b>: {name}\nThe site wants a person to solve a check. Solve it in the browser "
                            "on your laptop; JobBot carries on by itself.",
                            [[("I'll finish in the browser", f"n:{app_id}"), ("✖ Cancel", f"x:{app_id}")]])
        elif status == "code_needed":
            self.awaiting = ("code", app_id)
            self.send_async(f"✉️ <b>Security code</b>: {name}\n{esc(message)}\n<b>Reply with the code.</b>",
                            [[("I'll finish in the browser", f"n:{app_id}")]])
        elif status == "login_needed":
            self.send_async(f"🔑 <b>Login needed</b>: {name}\n{esc(message)}",
                            [[("Continue", f"c:{app_id}"), ("✖ Cancel", f"x:{app_id}")]])
        elif status == "check_browser":
            self.send_async(f"👀 <b>Check the browser</b>: {name}\n{esc(message)}",
                            [[("✅ It was submitted", f"y:{app_id}"), ("❌ Not submitted", f"n:{app_id}")]])
        elif status == "submitted":
            self.send_async(f"🎉 <b>Applied</b>: {name}")
        elif status == "failed":
            self.send_async(f"❌ <b>Apply failed</b>: {name}\n{esc(message)}")

    def ask_next(self, app_id: int) -> None:
        form = self.forms.get(app_id)
        if not form:
            return
        qs = form["questions"]
        while form["idx"] < len(qs) and qs[form["idx"]]["kind"] == "manual":
            self.send(f"✋ Please fill on the laptop: {esc(qs[form['idx']]['label'])}")
            form["idx"] += 1
        if form["idx"] >= len(qs):
            self.send("That's all. Fill these in?", [[("✅ Fill & remember", f"ad:{app_id}:1"),
                                                      ("Fill only", f"ad:{app_id}:0")]])
            return
        i = form["idx"]
        q = qs[i]
        label = esc(q["label"].rstrip("*✱ "))
        req = "" if q["required"] else " <i>(optional)</i>"
        if q["kind"] == "choice" and q["options"]:
            rows = [[(o[:40], f"a:{app_id}:{i}:{n}")] for n, o in enumerate(q["options"][:12])]
            if not q["required"]:
                rows.append([("Skip", f"a:{app_id}:{i}:-1")])
            self.send(f"Q{i + 1}/{len(qs)}: <b>{label}</b>{req}", rows)
        else:
            self.awaiting = ("answer", app_id, i)
            hint = f"\n<i>{esc(q['note'])}</i>" if q.get("note") else ""
            self.send(f"Q{i + 1}/{len(qs)}: <b>{label}</b>{req}{hint}\nReply with your answer.",
                      None if q["required"] else [[("Skip", f"a:{app_id}:{i}:-1")]])

    def choose_answer(self, app_id: int, i: int, opt: int) -> None:
        form = self.forms.get(app_id)
        if not form or i != form["idx"]:
            return
        q = form["questions"][i]
        self.record_answer(app_id, i, "" if opt < 0 else q["options"][opt])

    def record_answer(self, app_id: int, i: int, value: str) -> None:
        form = self.forms.get(app_id)
        if not form or i != form["idx"]:
            return
        form["answers"][form["questions"][i]["fid"]] = value.strip()
        form["idx"] += 1
        self.ask_next(app_id)

    def finish_answers(self, app_id: int, save: bool) -> None:
        form = self.forms.pop(app_id, None)
        if not form:
            return
        runner.session_for(app_id).answer(form["answers"], save)
        self.send("✍️ Filling them in…")


def start_bot(cfg: dict | None = None) -> TelegramBot | None:
    """(Re)start the bot from the current settings. Safe to call any time."""
    global BOT
    if BOT:
        BOT.stop()
        BOT = None
    cfg = cfg or load_config()
    t = cfg.get("telegram") or {}
    if not (t.get("enabled") and t.get("bot_token")):
        return None
    bot = TelegramBot(t["bot_token"])
    try:
        bot.start()
    except TelegramError:
        return None
    BOT = bot
    return bot
