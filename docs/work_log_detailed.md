# JobBot: detailed work log (archived HANDOFF.md as of 2026-11-30, 15:42)

> Archived copy of the old handoff file with every change in full detail. The current summary is ../HANDOFF.md.


*Last updated: 2026-11-27. All 6 phases are built, reviewed and tested.*

This file explains what JobBot is, what has been built, how it works, what was tested, and what is still open, so that work can continue in a new session without losing context.

---

## 1. What JobBot is

A **local job-application assistant** that runs entirely on the user's laptop (Windows 10/11 and macOS). It:

1. finds jobs from public **Greenhouse** and **Lever** job-board APIs, or jobs the user pastes in by hand,
2. gives each job a **fit score** (0–100, computed locally without AI),
3. builds a **tailored, ATS-safe PDF resume** per job, plus a cover note and draft screening answers,
4. **applies only when the user clicks Apply**. It fills Greenhouse/Lever forms in a visible browser, and the user confirms the submit,
5. **tracks** everything (stages, notes, follow-ups, stats, CSV export).

It will later be installed on friends' laptops, so it must stay easy to install, and each person's data must stay on their own machine.

The original specification is `C:\Users\akashreddy1\Downloads\job_bot_prompt.md`.

---

## 2. Hard rules (never break these)

| # | Rule | How the code enforces it |
|---|---|---|
| 1 | **Never invent facts** | `jobbot/resume/validator.py` checks every AI output. Unknown skills are removed and listed as "missing skills". A rewritten bullet that adds numbers or skills reverts to the original wording. Summary or cover-note sentences with unknown numbers or skills are dropped. Employers, titles and dates are never taken from the AI, only from the profile. |
| 2 | **Nothing is submitted without a click** | `apply/runner.py` waits for "Confirm submit" (`submit_mode: confirm`, the default). `server.py` has middleware that rejects any non-GET `/api/` request without the `X-JobBot: 1` header (this blocks cross-site requests) and any request whose Host isn't localhost (this blocks DNS rebinding). |
| 3 | **No LinkedIn / Naukri / Indeed automation** | `jobs.BLOCKED_HOSTS` + `runner.form_type()`: only `*.greenhouse.io`, `jobs.lever.co` (and the local demo form) are ever automated. Everything else is a manual apply. |
| 4 | **Pause instead of guessing** | `apply/fields.plan()` only fills fields it can answer from the profile or from saved answers. Choice fields need a clear option match. Everything else becomes a question shown in the dashboard. |
| 5 | **Never type passwords into sites** | When a password field is detected, the status becomes `login_needed` and the user logs in themselves. **One exception, chosen by the user (2026-11-27):** an optional email *app password* (`email_code.app_password` in config.yaml) used only to read emailed security codes, read-only. It is never sent to the dashboard, never logged, and can be removed with "Forget app password". |
| 6 | **All data stays local** | SQLite + local files only. No telemetry. The server binds to `127.0.0.1`. |

---

## 3. Where things are

- **Project folder:** `C:\Users\akashreddy1\OneDrive\Desktop\JobBot` (on the OneDrive-synced Desktop, which is where the user asked for it)
- **Python:** there is no system Python on this PC. The project's `.venv` has **Python 3.12**, created with `uv` (`C:\Users\akashreddy1\.local\bin\uv.exe`). Run things with `.venv\Scripts\python.exe`.
- **Chromium for Playwright:** already installed (`playwright install chromium`).
- **Personal files (gitignored):** `profile.yaml` and `config.yaml` exist and contain the template content. The user hasn't filled in their real profile yet; the first-run wizard does that.
- **Claude Code CLI:** *not* on PATH. `config.yaml` points `ai.claude_code.command` at the copy bundled with the VS Code extension:
  `C:/Users/akashreddy1/.vscode/extensions/anthropic.claude-code-2.1.332-win32-x64/resources/native-binary/claude.exe`
  This **breaks when the extension updates**. Permanent fix: `npm install -g @anthropic-ai/claude-code`, then set the command back to `claude`.

---

## 4. How to run

| What | Windows | macOS |
|---|---|---|
| Install | double-click `install_windows.bat` | `bash install_mac.sh` |
| Start (real data) | double-click `start_windows.bat` | `./start_mac.sh` |
| Try demo (fake person, 5 sample jobs, fake AI, fake form, offline) | double-click `start_demo_windows.bat` | `./start_mac.sh --demo` |
| Tests | `.venv\Scripts\python -m pytest` | `.venv/bin/python -m pytest` |

The dashboard runs at **http://localhost:8765**. `run.py` options: `--demo`, `--port N`, `--no-browser`.
Demo mode uses separate folders (`data/demo/`, `output/demo/`), so the real data is never touched.

---

## 5. Architecture and file map

```
JobBot/
├── run.py                      # entry point: setup dirs/logging/config/db, startup tasks, uvicorn on 127.0.0.1
├── config.example.yaml         # defaults (copied to config.yaml on first run; missing keys are merged in)
├── profile.example.yaml        # profile template (copied to profile.yaml)
├── requirements.txt
├── install_windows.bat / start_windows.bat / start_demo_windows.bat   (CRLF line endings)
├── install_mac.sh / start_mac.sh                                        (LF line endings)
├── README.md                   # user guide for non-programmers
├── HANDOFF.md                  # this file
├── jobbot/
│   ├── paths.py                # every path (pathlib); demo mode switches data/output folders
│   ├── config.py, profile.py   # load/save YAML; profile_version() = sha256[:12] of profile.yaml
│   ├── db.py                   # SQLite schema (v2) + auto-upgrade, settings, events, counts
│   ├── logging_setup.py        # data/logs/jobbot.log (rotating)
│   ├── server.py               # FastAPI app: all /api endpoints, friendly errors, safety guard, demo form
│   ├── ai/                     # pluggable AI layer
│   │   ├── base.py             # AIProvider.generate(prompt, system, json_mode) -> str; AIError, AIUsageLimitError
│   │   ├── claude_code.py      # `claude -p --output-format json`, prompt via stdin (avoids Windows quoting problems)
│   │   ├── ollama.py, openai_compat.py (lmstudio / openai_compatible / groq), gemini.py, demo.py
│   │   ├── json_utils.py       # extract JSON, pydantic validation, retry ONCE with "invalid JSON, fix it"
│   │   └── cache.py            # ai_cache table, keyed by task + job + profile version + provider/model + prompt
│   ├── skills.py               # skill vocabulary (built-in + playbooks + profile), aliases, whole-word matching
│   ├── jd.py                   # job-description analysis: required/nice skills, experience level, top 15 keywords
│   ├── scoring.py              # fit score: 85% weighted skill coverage + 15% title match; deal-breakers force "skip"
│   ├── playbooks.py            # loads playbooks/*.yaml, picks one per job
│   ├── fetchers.py             # Greenhouse/Lever API fetch + HTML -> text
│   ├── jobs.py                 # filters, dedupe key, insert/rescore, manual jobs, stages, notes, link normalisation
│   ├── resume/
│   │   ├── tailor.py           # AI prompts, no-AI tailoring, content assembly, cover note, fixed answers
│   │   ├── validator.py        # FABRICATION VALIDATOR (hard rule 1)
│   │   ├── render.py           # Jinja2 -> HTML -> Playwright PDF; trims to the page limit; ATS score
│   │   ├── builder.py          # build / edit / approve resumes, saved to DB + output/resumes/
│   │   └── templates/          # base.html + fresher / experienced / senior (one column, no tables or images)
│   ├── apply/
│   │   ├── fields.py           # in-page JS scanner (label text), label -> profile rules, saved answers
│   │   ├── email_code.py       # optional: read emailed security codes over IMAP (app password, read-only)
│   │   └── runner.py           # visible-browser apply thread: fill -> ask -> review -> confirm -> detect -> screenshot
│   ├── tracker.py              # Today tab, stats (per week, interview rate by playbook/template), CSV
│   └── profile_draft.py        # upload PDF/DOCX -> AI drafts profile YAML for the user to review
├── playbooks/                  # software-engineer, sap-consultant, data-analyst, digital-marketing,
│                               # sales-business-development, fresher-general
├── web/                        # index.html, style.css, app.js (vanilla JS, no build step)
├── demo/                       # sample_profile.yaml, sample_jobs.json, demo_form.html
├── tests/                      # 53 pytest tests
├── data/                       # runtime: jobbot.db, logs/, saved_answers.yaml, uploads/   (gitignored)
└── output/                     # runtime: resumes/, screenshots/                         (gitignored)
```

### Database tables (`data/jobbot.db`, schema v4)
- **jobs** (v4 adds remote, location_info, category, via): source, company, title, location, url, apply_url, description, posted_at, dedupe_key (UNIQUE), playbook, fit_score, fit_label, matched_skills, missing_skills, **warnings** (added in v2), stage, notes, stage_changed_at
- **resumes:** job_id, version, profile_version, playbook, template, content_json, pdf_path, ats_score, missing_keywords, removed_items, cover_note, screening_answers, approved
- **applications:** job_id, resume_id, method (greenhouse_form / lever_form / demo_form / manual), status, pending_questions, screenshot_path, error, applied_at
- **events:** timeline and audit log (job_added, stage_changed, resume_generated, applied, note, …)
- **settings:** key/value (schema_version, setup_done, last_fetch_at)
- **ai_cache:** cached AI JSON answers
- **apply_queue** (v3): job_id UNIQUE, status queued/running/done/failed/removed, application_id, note, started/finished
- **outbox** (v3): job_id, kind initial/followup, parent_id, to_addr, subject, body, attach_path, status draft/sent/failed/discarded/replied, message_id, sent_at, replied_at
- **happenings** (v3): events board (kind, title, organizer, starts_on, location, url, source, notes, dedupe_key)
- **ai_usage** (v3): one row per AI call (day, provider, model, ok, seconds, chars, tokens, cost)

Stages: `new → ready → applied → interview → offer → rejected / closed`, plus `skipped`.
Application statuses: `starting, filling, waiting_user, login_needed, ready_to_submit, submitting, code_needed, check_browser, submitted, marked_applied, cancelled, failed, manual`.

### Key design decisions
- **Fit score** never uses AI. Required skills weigh ×1.5 and playbook keywords ×2. Labels: fit ≥ 60, stretch ≥ 40, otherwise skip.
- **Resume tailoring** gives the AI each profile bullet with an id (`e0.1`, `p0.0`). The AI returns ids + reworded text, so every bullet can be traced back to a real fact.
- **"Build without AI"** (keyword ranking) is always available. Demo mode uses it.
- **Greenhouse apply URL** = `https://boards.greenhouse.io/embed/job_app?for={slug}&token={id}`. The normal job page often redirects to the company's own site.
- **Saved form answers** go to `data/saved_answers.yaml` rather than `profile.yaml`, so the user's comments in profile.yaml are kept.
- **Only one automatic apply runs at a time.** Unfinished ones are cancelled when JobBot restarts.
- **Skill matching** uses a substring check first, then a per-skill regex (longest first, matched text blanked out). This is about 23× faster than one giant regex (about 1.3 ms per job).

---

## 6. Work log

### Phase 1: Foundation
Project structure, config/profile templates, SQLite schema, all 6 AI providers + demo, "Test AI connection", dashboard shell, README.

### Phase 2: Job discovery + fit scoring
Greenhouse and Lever fetchers (bad slugs skipped with a warning), manual "Add job", filters (title keywords, locations with Bengaluru/Bangalore aliases, excluded words, posted within N days), de-duplication, local fit score with matched and missing skills, fetch on startup (optional), 6 playbooks.

### Phase 3: Resume builder
JD analysis → playbook → AI JSON tailoring → fabrication validator → 3 PDF templates with automatic trimming to 1–2 pages → ATS keyword score → cover note (≤150 words) + screening answers → `output/resumes/<Name>_<Role>_<Company>.pdf` → preview, edit, regenerate, approve in the dashboard.

### Phase 4: Apply
Visible-browser form filling by label text (Greenhouse + Lever), questions panel (with "remember answers"), login pause, Review & Submit with Confirm, success detection, screenshot, manual flow for other sites (opens the posting, copies the resume path + cover note, "Mark as applied").

### Phase 5: Tracker + Today
Stage dropdown, notes, history, daily target progress, "Do next", 7-day follow-ups, per-week chart, interview rate overall / per playbook / per template, CSV export.

### Phase 6: Packaging
Installers (fall back to `uv` when there's no Python, and bootstrap pip if it's missing), start scripts, demo launcher, first-run setup wizard (upload resume → review profile → choose AI → test → add companies), `.gitignore`, `.gitattributes`.

### Review pass (after the phases)
1. **Security:** added the `X-JobBot` header + Host check middleware, so other websites can't trigger actions.
2. **Deal-breakers** from the profile are now applied (forced skip + ⚠ warning on the card).
3. **Scoring speed** went from about 30 ms to about 1.3 ms per job. Duplicates are checked before scoring.
4. **Stale applications** are cancelled at startup.
5. **Pasted Greenhouse/Lever links** are normalised to the form URL.
6. **"No form found"** → the user is asked to check, instead of being offered Confirm.
7. **Apply uses the approved resume.**
8. DB schema v2 auto-upgrade (`warnings` column). Clearer Jobs filter labels.

Fixes made during testing: correct playbook title bonus (it only counts the user's preferred roles); labels for radio and checkbox groups (Lever and Greenhouse); Greenhouse hidden file inputs and searchable dropdowns; "current or previous employer" rule; line endings for the .bat files; pip bootstrap in the installers.

---

### 2026-11-27: "1072 found, all filtered out"
The user's preferred_roles ("Software Development Engineer (SDE)", "AI/Software Engineering") matched no titles, because the filter needs every word of a role in the title. Fixed in the user's `config.yaml`: simple title_keywords, locations Hyderabad/Bangalore/India, extra exclude words (senior, staff, lead, manager, sr.), and 14 more companies checked against the live boards (Greenhouse: rubrik, databricks, mongodb, gitlab, okta, zscaler, twilio, druva, elastic, samsara, hackerrank; Lever: meesho, zeta, cred, paytm). A dry run gave 6 matching jobs out of 4,736. README: the Lever example `razorpay` doesn't exist (changed to `meesho`) and a tip about strict filters was added.
Slugs that do NOT exist (checked): postman, phonepe, sprinklr, chargebee, browserstack, nutanix, freshworks, uber, atlassian, salesforce, workday on Greenhouse; razorpay, upstox, swiggy, zomato, dream11, cleartax and others on Lever.

### 2026-11-27: Better form filling + emailed security code
The user's first real Greenhouse apply (GitLab, new job-boards.greenhouse.io form) filled fields wrongly and then stopped at an emailed security code (the application ended "cancelled", so it was probably NOT submitted).
- **Searchable dropdowns** (react-select `.select__input`): `runner._scan` now clicks each one once and reads its visible choices (`fields.VISIBLE_OPTIONS_JS`; only visible options, because the hidden phone-country list is always on the page). `plan()` treats them as choice questions, so answers are matched to a real option and the dashboard shows a pick-list. `runner._pick_combo_option` types and **clicks** the matching option (no more blind Enter). Search boxes with no choices until typing (Location (City)) get only the first part ("Hyderabad") typed, then the result containing every part of the profile city is picked.
- **Yes/no questions never get profile facts:** labels starting with are/do/have/will/... skip the first `FACT_RULES_COUNT` rules. (Before: "Are you subject to ... your current or previous employer?" was answered "Accenture".)
- New rule: Country / country of residence = the last part of the profile city.
- `choose_option` needs a word break: "1" no longer matches "10+ years".
- Scan ids continue numbering across scans (before, fields appearing later could reuse an id).
- **Emailed security code:** after Submit, if the page asks for a code (`fields.CODE_INPUTS_JS`: page text mentions a security/verification code AND there is a code-like input), status becomes `code_needed`. The dashboard shows a box; the user types the code from their own email; JobBot types it (one character per box if the site uses one box per character), clicks Submit again, and keeps waiting for the confirmation. A wrong code is asked again (up to 3 times, after ~6 s grace). "I'll finish in the browser myself" goes to `check_browser`. New endpoint `POST /api/applications/{id}/code`.
- **JobBot does not read the user's inbox.** That would need the email password (or an app password) stored on disk, which breaks hard rule 5. The code is also the site's check that a person is applying.
- The demo form now asks for a security code too (the page shows it: DEMO1234).
- Tested: dry-fill of the real GitLab form in a hidden browser (never submitted): all dropdowns showed the right choice, resume + cover attached; full demo apply with an empty code (refused), a wrong code (asked again) and the right code (submitted + screenshot); the "finish in browser" path.

### 2026-11-27: Read the emailed security code automatically (optional)
The user wants full automation of the emailed code (they plan to build a startup on JobBot). They chose **IMAP with an app password** over Gmail OAuth, knowing it changes hard rule 5 and that OAuth is the better long-term path for a product.
- `jobbot/apply/email_code.py`: IMAP over SSL, `select(readonly=True)` + `BODY.PEEK[]` (nothing is marked read/moved/deleted). Looks in INBOX and spam folders, only at the newest 15 emails, only ones dated after the Confirm-submit click (60 s clock slack). `find_code()` needs the email to mention a security/verification code, then takes the first code-like token after "code" (prefers tokens with a digit). Codes already tried are skipped. Polls every 5 s for up to 150 s. Never logs the code or email contents.
- `runner._enter_code`: if `email_code.enabled`, a background thread runs `wait_for_code` and calls `give_code()`. The dashboard paste box still works at the same time. Login or "not found" problems are shown in the panel, and the user can type the code instead. The wait loop polls every 400 ms (not `_wait`), so a code from either source is never missed.
- Settings → **Email** card: enable, address, app password (write-only, like API keys), IMAP server, Test email connection, Forget app password. Endpoints `GET/POST /api/settings/email`, `POST /api/email/test`. `config.example.yaml` has an `email_code` section.
- Tests: `tests/test_email_code.py` (code extraction, HTML emails, password never returned, empty box keeps the password, email thread hands the code to the apply flow, login errors become messages).
- **Not tested with a real mailbox or a real Greenhouse code email** (no credentials in this session). The Greenhouse code format is assumed to be an 8-character mixed letter/digit code.

### 2026-11-27: ATS target 90%, using true keywords only
The user asked for resumes with an ATS score of 90%+. That is only possible when the job's keywords are true for the user (hard rule 1), so JobBot now gets as high as the profile allows and explains the rest.
- `builder.TARGET_ATS = 90`. `boost_keywords()` (run twice) adds every missing job keyword that is TRUE: a profile skill goes to the front of the skills list; otherwise a profile bullet containing it is used in its original wording (it replaces the AI's rewording of the same fact, or replaces the bullet with the fewest keywords); otherwise a profile project containing it is shown. No new text is ever written.
- `order_by_keywords()` puts keyword lines first, and `render._shrink_keeping_keywords()` cuts only lines whose keywords also appear elsewhere. Before this, fitting one page cut keyword bullets (GitLab: 73% before the PDF, 60% after).
- `best_possible_ats()` = keyword coverage of the whole profile. It is stored as `_best_ats` / `_blocked_keywords` and shown in the resume preview ("X% is the highest honest score for this job", plus the blocking keywords).
- Keyword list cleanup (`jd.analyse`): the job's own company name is no longer a keyword (new `company` argument, passed by the builder), more job-ad filler words are in STOPWORDS (Fortune, benefits, every, week, someone, believe, …), and a trailing "." is stripped ("process." → "process").
- The AI prompt now asks for 90%+ coverage with truthful keywords only.
- Measured on the user's 8 real jobs (built without AI, scratch folder): every resume reached its best honest score except one (33 vs 40). Best honest scores were 33–73%: these jobs ask for Rust, Ruby, TypeScript, Kubernetes, AWS and other skills the profile doesn't list, plus soft skills (Communication, Teamwork) the profile doesn't mention.
- Tests: `tests/test_ats_target.py`.

### 2026-11-27: Captchas: the person solves them, JobBot waits and carries on
The user hit a captcha while applying and worried it would block the product. JobBot does **not** solve or get around captchas
(that defeats the site's check that a person is applying, breaks the job boards' terms, and would get users' applications
flagged). Instead it treats a captcha like the emailed code: a step for the person, with JobBot waiting.
- `fields.CAPTCHA_JS` detects a captcha that is **on screen**: reCAPTCHA puzzle (`bframe` / title "…challenge…"), hCaptcha
  challenge, Cloudflare Turnstile, or page text like "verify you are human". The invisible reCAPTCHA that many forms load
  on every page is ignored, and so is a hidden puzzle frame. A visible "I'm not a robot" checkbox is reported separately.
- `runner._captcha()` checks the page + job-board frames. `runner._wait_for_captcha()` brings the window to the front, sets
  status **`captcha_needed`**, logs a `captcha` event, and waits (1 s polling, up to 15 min) until the puzzle is gone. Then it
  carries on. If the form is still there after the check, it presses Submit **once** more (the user already confirmed).
  "I'll finish in the browser myself" → `check_browser`. Checked right after the page opens (Cloudflare screens), and in
  the post-Submit loop. Time spent on a captcha doesn't count toward the 90 s confirmation wait.
- `ready_to_submit` tells the user to tick a visible "I'm not a robot" box before confirming.
- Dashboard: `captcha_needed` panel; the browser tab title becomes "⚠ JobBot needs you" whenever JobBot is waiting for the person.
- **Saved browser profile:** the apply browser now uses `launch_persistent_context` with `paths.BROWSER_PROFILE_DIR`
  (`%LOCALAPPDATA%\JobBot\browser_profile`, or `browser_profile_demo`; macOS `~/Library/Application Support/JobBot`).
  It's outside the project because OneDrive locks browser files. Cookies and the user's own logins persist, so sites see a
  returning visitor and captchas appear less often. **Nothing is spoofed** (no stealth plugins; `navigator.webdriver` is
  left as is). If the profile is locked, it falls back to a fresh browser. Shown in Settings → "Where your data lives".
- Demo job 2 shows a pretend captcha after Submit (button "I am a person", or it passes by itself after 12 s).
- Tests: `tests/test_captcha.py` (7: invisible reCAPTCHA ignored, visible/hidden puzzle, checkbox, hCaptcha, Cloudflare,
  "verify you are human" text). E2E on demo job 2: captcha detected in 3 s → passed → emailed code → submitted; and
  "finish in browser" during a captcha → check_browser → cancelled.
- For the startup: see the new section 9 note on captchas.

### 2026-11-30: Phone control (Telegram) + competitor features
The user watched a competitor's bot (a personal Claude Code agent on a laptop, steered from Telegram) and asked for
all its good features. Built (all local, all opt-in, hard rules kept):
- **Telegram bot** `jobbot/telegram_bot.py`: long polling from the laptop (no server needed). Pairing: Settings shows a
  one-time 6-digit code; `/start <code>` saves that chat as the only owner (`telegram.chat_id`); everyone else is ignored.
  Commands: /status /today /jobs /queue /pause /resume /apply N /fetch /outbox /email N [addr] /events /brief N /coach
  /usage /battery /activity /cancel. Buttons: build+send resume PDF, approve, queue, brief, skip, confirm submit, cancel,
  "it was submitted / not", login Continue, answer form questions one by one (choice buttons or typed reply, then
  "Fill & remember"/"Fill only"), type the emailed code as a reply, send/discard outbox drafts.
  `jobbot/notify.py` is the hook the apply runner calls on every status change (silent when Telegram is off or in tests).
- **Apply queue** `jobbot/apply_queue.py` + table `apply_queue`: queueing a job = the user's OK. `tick()` starts the next
  one when no apply is running, not paused, within `queue.start_hour..end_hour`, `min_gap_minutes` passed and
  `max_per_day` not reached. Queued applies use `queue.submit_mode` (default confirm = one tap on Telegram). Only
  Greenhouse/Lever/demo forms can be queued. `runner.start_apply(..., from_queue=True)`.
- **Scheduler** `jobbot/scheduler.py` (thread, every 20 s): queue tick; keep-awake while queued work/applies exist
  (`jobbot/power.py`: Windows SetThreadExecutionState, macOS caffeinate); low-battery Telegram warning; fetch every
  `schedule.fetch_every_hours` (+ event feeds) with a "new Fit jobs" message and pre-built resumes for the best
  `schedule.auto_prepare_resumes`; morning digest at `telegram.digest_time` (`jobbot/digest.py`); every 2 h follow-up
  drafts + reply check. `fetch_new_jobs()` now also returns `new_ids`. `state.BASE_URL` is set by run.py.
- **Outbox** `jobbot/outreach.py` + table `outbox`: "✉ Email HR" drafts an email (cover note + resume PDF) to an address
  in the posting (noreply/privacy/legal/... skipped) or one the user types. **Sending only on a Send click** (dashboard
  or Telegram), via SMTP with the Email card's app password, only if `outreach.enabled`, max `outreach.max_per_day`.
  A sent email records an `applications` row (method `email`) and moves the job to applied. Follow-up drafts after
  `followup_after_days` (one per email, threaded with In-Reply-To). Replies: IMAP read-only search FROM the address
  → status `replied` + Telegram message. `email_code.has_login()` added.
- **Events board** `jobbot/happenings.py` + table `happenings`: manual add, RSS/Atom feeds from `events.feeds`
  (no scraping of sites without feeds), Upcoming/Past, kind guessed (hackathon / walk-in / event).
- **Job brief** `jobbot/brief.py`: experience asked vs yours, have/gaps, deal-breakers and "watch out" lines (work mode,
  shift, bond/notice, visa, pay, AI-use policy, assessments). Optional AI pitch (validated) + topics to revise.
- **Written-question coach** `jobbot/coach.py`: angle + real profile facts (+ AI example, validated) to write in your own
  words. 💡 button on written questions in the apply panel, `/coach` on Telegram.
- **AI usage** table `ai_usage`: every provider call is counted by a wrapper in `ai/base.py` (`__init_subclass__`);
  Claude Code's token counts/cost are captured. `jobbot/usage.py`, Settings card, `/usage`.
- Dashboard: new tabs **Outbox** and **Events**, a queue card on Today, job-card buttons ➕ Queue / Brief / ✉ Email HR,
  Settings cards Telegram / Apply queue & automatic work / AI usage. New code is in `web/features.js` (loaded before
  app.js; app.js has small hooks: EXTRA_LOADERS, loadQueuePanel, loadExtraSettings, queueJob/openBrief/draftEmailForJob).
- DB schema v3 (new tables only, created automatically). New config sections: telegram, queue, schedule, outreach,
  events, power (merged into existing config.yaml from the example).
- Tests: `tests/conftest.py` now has a `sandbox` fixture (temp config/profile/db) and sets `JOBBOT_TESTING=1`
  (no usage rows, no Telegram). New `tests/test_automation.py` (13) and `tests/test_telegram.py` (6, fake Telegram).
- E2E (demo): queued job picked up by the scheduler in ~4 s → questions → confirm → emailed code → submitted → queue item
  done; outbox draft + "sending is off" refusal; brief, coach, events, digest; headless UI pass with no JS errors.
- **Skipped on purpose:** multi-user accounts/admin roles (belongs in a future cloud version), the competitor's shared
  Apify keys (against Apify's terms) and anything that answers form questions untruthfully.

### 2026-11-30: Remote jobs, countries, many more job sources, all software role types
- **More sources (all public APIs/feeds; still no LinkedIn/Naukri/Indeed):** `fetchers.py` now has Greenhouse, Lever,
  **Ashby, SmartRecruiters, Workable, Recruitee** (company slugs) and remote boards **Remotive, Remote OK, We Work
  Remotely (RSS), Jobicy (new /api/jobs endpoint), Himalayas (cursor paging), Arbeitnow** (switch on in Settings).
  `fetch_all()` runs 12 sources in parallel and returns per-source counts. SmartRecruiters lists have no descriptions,
  so details are fetched only for jobs passing the filters (`prefilter`). Boards' terms (read 2026-11-30): credit +
  link back (cards show "via <board>", the URL is the board's page), Remotive max ~4 requests/day → every board is
  fetched at most every 6 h (`jobs._board_due`, settings `board_last_fetch:<board>`). Remotive and Arbeitnow want a
  paid agreement for commercial use: relevant for the startup plan.
- **Verified company directory** `jobbot/company_directory.py`: 120 slugs checked live on 2026-11-30 (66 Greenhouse, 10
  Lever, 30 Ashby, 10 SmartRecruiters, 3 Workable, 1 Recruitee; ~24k open jobs). Settings button "Add 120 verified
  companies" and a setup-wizard checkbox (also switches on the boards). Many Indian companies don't use these platforms
  (checked and NOT found: razorpay, swiggy-lever, zomato, postman, phonepe, browserstack, freshworks-greenhouse, …).
- **Remote + countries** `jobbot/location.py`: `detect()` → remote / hybrid / countries / regions / worldwide from the
  location text (country names, ISO codes, ~150 cities, US states, regions EMEA/APAC/Europe/LATAM…); a vague "Remote"
  reads the description for limits ("must be based in the US", "US-based", "authorized to work in Canada").
  `open_to_country()`; `canonical_country()`.
- **Filters** (`jobs.passes_filters`): `filters.remote` include (default) | only | exclude; `filters.countries`; country
  names inside `locations` also count as countries; remote jobs skip the city check but must be open to one of your
  countries (or worldwide). `filters.categories` (role types) OR title keywords. Exclude words are whole words now
  ("intern" drops "Internship" but not "Internal"/"International").
- **Role types:** 15 new playbooks (frontend, mobile, devops-cloud, data-engineer, ml-ai-engineer, data-scientist,
  qa-test-engineer, security-engineer, embedded-engineer, game-developer, blockchain-developer, crm-platform-developer,
  support-engineer, solutions-architect, database-it-admin, ui-ux-designer) → 22 total. `software-engineer` and
  `fresher-general` are `generic: true` (title hits count half). Title matching is whole-word.
  `playbooks.classify_title()`, `categories()`, `NON_SOFTWARE`. ~150 new skills + aliases in `skills.py` (333 total).
- **DB schema v4:** jobs.remote, jobs.location_info (JSON), jobs.category, jobs.via (`db.JOB_COLUMNS_ADDED`, generic
  column upgrade). `jobs.backfill_annotations()` runs at start-up for older rows. `jobs.list_jobs()` filters on the server
  (remote, country, category, label, q); `jobs.facets()`; endpoints `/api/jobs?...`, `/api/jobs-facets`,
  `/api/sources/add-directory`; general settings carry the 6 platforms, boards, categories, countries, remote mode.
- **Dashboard:** Jobs tab filters (remote / country / role type / search-as-you-type) + badges (🌍 Remote · reach,
  Hybrid, country, role type, via board). Settings: 6 platform boxes, board checkboxes, role-type checkboxes ("Select
  all software & IT roles"), remote mode, countries (validated). Telegram: `/jobs remote`, `/jobs India`, `/jobs fit`.
- Scheduler: the scheduled fetch now runs in its own thread (a full fetch takes 1.5-4 min).
- **Measured (real fetch into a temporary DB, user's real profile copied):** 15,308-15,439 jobs from 126 sources in
  92 s with 12 workers (216 s with 8), no errors. User's own filters: 55 kept (37 remote). All software roles selected:
  433 kept (225 India + 212 remote) across 19 role types.
- Tests: `tests/test_sources_and_filters.py` (29: detection, filters, categories, fake-HTTP fetchers incl.
  SmartRecruiters details only for matching jobs, list filters/facets/backfill, board rate limit, directory).

### 2026-11-30: Fixes from the user's first real day (live log + screenshots)
Found by reading `data/logs/jobbot.log`, the applications table and the success screenshot, plus a read-only
headless pass over every live screen (no JS/API errors there):
1. **GitLab (Greenhouse) "submitted" but wasn't:** the post-Submit page asked for the emailed 8-character security
   code, but `CODE_INPUTS_JS` only accepted boxes whose id/name/label mention "code". GitLab's boxes don't, so JobBot
   waited 90 s, showed "check the browser", and the user clicked "It was submitted". Fixes: (a) when the page asks for
   a code, NEW untagged empty text boxes count as code boxes (every filled field has data-jobbot-id); (b)
   `_ask_user_to_check` re-checks: if the code boxes are still there and no confirmation, it says so and asks again
   once. The wrong record was corrected in the user's DB: application 5 → cancelled (with a note), events 87/88
   relabelled (`stage_changed_undone`, `apply_not_completed`), job 5 back to **ready**, `record_corrected` event.
2. **Captcha loop on Lever (Cred, Meesho):** after each solved captcha JobBot pressed Submit again, which started a
   new hCaptcha; sites also keep re-challenging automated windows. Now: no automatic re-Submit; after the 3rd captcha
   on one application it stops looping and offers "finish here or in your normal browser". The runner remembers every
   value it typed (`ApplySession.filled`, exposed as `filled` by get_application); the panel has **Copy my answers** and
   **Open in my normal browser** (copies answers + resume path + cover note, opens the posting). Still no stealth.
3. **Applied twice:** the queue applied GitLab again 11 min after a manual apply. `start_apply` now refuses jobs in
   applied/interview/offer/rejected/closed; `apply_queue.tick` marks such queued items done ("already applied").
4. **Fetch ran 2-3 times at once** (startup fetch + scheduler + button). `jobs.fetch_new_jobs` holds a lock; a second
   call returns `busy` immediately. Fetch results include `reasons` (why jobs were filtered out); the toast shows the
   top reasons and a tip when 0 were added (the user's 17 companies + strict filters gave 0 new of 4,770).
5. **Years of experience:** the profile says `total_experience_years: 0` but has college-time contract jobs, so a
   date-based fallback gave "4 years" - wrong and risky for form answers. Rule now: a number the user wrote (even 0)
   is always kept; only a MISSING value is computed from job dates (overlaps once, future months not counted, rounded
   down) - `profile.years_from_dates()`. The user should set the real figure (about 0.5 full-time).
- Tests: `tests/test_live_fixes.py` (8). Demo E2E: code step pending + "It was submitted" → asked again; 8 answers
  remembered; applying to an applied job refused; fetch reasons returned.
- **The user's running JobBot still has the old code in memory: it must be restarted.**

### 2026-11-30: Chrome extension: apply in the user's own browser ("error occurred" after captchas)
The user reported that on many sites the application fails with "an error occurred" even after solving the
captcha. Two causes: (1) the old code (still running in the user's JobBot until restart) clicked Submit again after
a solved captcha, reusing a single-use captcha token; fixed earlier today. (2) hCaptcha/reCAPTCHA verify the solved
token server-side with a risk score, and a Playwright-controlled window is flagged as automated, so sites (seen on
Lever: Meesho, Cred) reject it. We do NOT hide automation (no stealth). The fix is architectural:
- **`extension/`, the JobBot Helper Chrome/Edge extension (Manifest V3, load unpacked):** `content.js` runs on
  Greenhouse / Lever / Ashby / Workable / SmartRecruiters / Recruitee pages (and any page via the popup's "Fill this
  application", using activeTab + scripting). It reads fields with the same rules as SCAN_JS, reads searchable-dropdown
  choices, asks JobBot what to type, fills them the React way (native value setter + input/change events), picks
  dropdown options, attaches the tailored resume/cover note (bytes from JobBot → File → DataTransfer), outlines what it
  couldn't answer in yellow, and shows "✅ I submitted it — mark as applied" (optionally remembering the yellow answers).
  It NEVER clicks Submit. `background.js` proxies calls to http://127.0.0.1:<port> with `X-JobBot: 1` (port in
  chrome.storage, default 8765). On localhost it only offers itself on /demo-form/, never on the dashboard.
- **Backend** `jobbot/extension_api.py` + routes `/api/extension/ping|plan|file|applied`: `plan_for_page()` reuses
  `apply/fields.plan()` (same answers as the in-app Apply; builds the tailored resume if missing); `mark_applied()`
  records an `applications` row with method `extension`, moves the job to applied, saves remembered answers
  (never anything labelled password). `jobs.find_by_url()` matches Greenhouse token/gh_jid, Lever/Ashby UUIDs,
  SmartRecruiters/Workable ids, exact links and demo paths.
- Dashboard: job cards have **🧩 Apply in my browser** (builds the resume first if needed, opens the posting in a
  new tab); Settings has a **Chrome extension** card with install steps and the folder path (`paths.extension` in
  /api/status). The runner's captcha-loop message recommends the extension.
- Tested: extension loaded into Chromium (`--load-extension`, headless=new) on the demo form: offer shown, 8 fields
  filled, tailored PDF attached (72 KB), 3 questions outlined, marked applied, no panel on the dashboard. On the REAL
  GitLab (Greenhouse) and Meesho (Lever) forms with the demo person: 9 and 12 fields filled, GitLab's City/Country
  dropdowns picked correctly ("Bengaluru, Karnataka, India", "India"), nothing submitted (every POST checked: only
  analytics, Cloudflare/hCaptcha page checks, LinkedIn widget). File upload on real sites NOT tested (it would upload
  to their servers). Tests: `tests/test_extension_api.py` (4).
- Startup idea: this extension is the "applies from the customer's own browser" product piece (Chrome Web Store later).

## 7. What has been tested

- **120 unit tests** (all passing; includes location/remote/country detection, role categories, fake-HTTP fetchers; includes captcha detection, Telegram with a fake API, queue, outbox, events, brief, coach, usage): fit scoring, the fabrication validator, JSON parse/retry, de-duplication, filters, PDF rendering + selectable text, form label matching, the safety guard, deal-breakers, link normalisation, DB upgrade, AI cache.
- **End to end in demo mode:** every dashboard tab (headless browser, no JS errors); resume build/approve; manual add; full Apply on the demo form (questions → confirm → success → screenshot → stage Applied); "check browser" fallback when a required answer is missing; the manual apply flow for a LinkedIn link; tracker stats; CSV.
- **Real Claude AI:** tailored a resume in about 30 s, with nothing fabricated (Terraform and Go correctly listed as missing).
- **Real job boards:** about 1,000 live jobs fetched from Stripe (Greenhouse) and Palantir (Lever).
- **Real application forms:** scanned **read-only** (nothing typed or submitted). Name, email, phone, city, resume, cover letter, links and current company are filled; the rest is asked.
- **`install_windows.bat`:** ran successfully on this PC.

## 8. Not tested / open items

- [ ] A **real submission** to a live Greenhouse or Lever form. Only the demo form has been submitted. On the first real use, watch the browser and check every field before clicking Confirm.
- [ ] **macOS scripts.** Only syntax-checked; they need a run on a real Mac.
- [ ] **Minimum salary** from the profile isn't enforced (postings rarely give salary in a form that can be read reliably).
- [ ] **Searchable dropdowns** now read and click real choices (tested on the new Greenhouse form only). Lever forms and old-style Greenhouse forms may still need hand fixes.
- [ ] **Captcha detection** is tested on the demo and on sample HTML only; watch the first real captcha (reCAPTCHA/hCaptcha markup can change).
- [ ] **Emailed security code** flow is tested on the demo form only; the real Greenhouse code page wasn't seen yet (detection is by page text + input names).
- [ ] The user's saved answer for GitLab's "years shipping production code" is `3` (picks "3 - 7 years"), but the profile shows about 1 year of experience. Asked the user to check it.
- [ ] **Claude CLI:** install it permanently (see section 3).
- [ ] **OneDrive** sometimes briefly locks `data/*.db` while syncing. If "database is locked" errors show up, consider moving the project to `C:\JobBot`.
- [ ] Title keywords still use substring matching ("ai engineer" shrinks to "engineer" because 2-letter words are ignored). Role-type checkboxes are the better filter now. (Exclude words are whole-word since 2026-11-30.)
- [ ] **Remote detection** reads the location text and, for a vague "Remote", the first part of the description. Some "Remote" jobs are limited in ways it can't see: check the posting.
- [ ] **Job boards' terms:** personal use with credit/link-back is fine; Remotive and Arbeitnow require a paid agreement for commercial use (startup plan).
- [ ] **Telegram with a real bot** is not tested yet (no token in the session; tested with a fake Telegram API). First real use: create the bot with @BotFather, pair, try /status and one queued apply.
- [ ] **Outbox sending/replies with a real Gmail** not tested (SMTP/IMAP code tested with fakes). Keep `max_per_day` low at first.
- [ ] The scheduler and Telegram only run while JobBot is running (laptop on, JobBot window open).
- [ ] The user still needs to **fill in their real profile** (run `start_windows.bat` → setup wizard).

## 9. Ideas for next steps (not started)
- **Captchas in a product (decided 2026-11-27):** JobBot will not solve or bypass captchas (no solver services, no stealth). Keep the human-in-the-loop design: the person solves the check in the visible browser. The real routes to fewer captchas at scale are partnerships/official integrations with ATS vendors or employers (e.g. employer-approved application APIs), not evasion.
- **Read interview / rejection emails** and suggest tracker stage changes (the user asked for this on 2026-11-27). Reuse the same IMAP connection (read-only). Match emails to applied jobs by company name, and *suggest* the change in the dashboard rather than changing the stage silently.
- For a multi-user product: switch email access to Gmail OAuth with the read-only scope (needs Google's app verification for restricted scopes), and review the job boards' terms on automated applications.
- More job sources with public APIs (e.g. Ashby, Workable, SmartRecruiters).
- Use `minimum_salary` when a posting includes a salary range.
- A smarter picker for searchable dropdowns (read the pop-up options and ask the user to choose one).
- Read interview/rejection emails to *suggest* tracker stage changes (reply detection already exists in outreach.check_replies).

---

## 10. Tips for the next session
- Always use absolute paths. Shells sometimes start in another folder.
- Start a test server with `.venv\Scripts\python.exe run.py --demo --no-browser --port 8799`. API calls with curl need the header `X-JobBot: 1` for POST/PUT.
- After testing, delete `data/demo` and `output/demo` so the user's demo starts fresh (OneDrive may lock them for a few seconds; retry).
- Don't open the project folder in VS Code *while* a Claude session is running in another folder: the window reloads and the session ends.
