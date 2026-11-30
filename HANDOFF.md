# JobBot: Handoff Notes

*Last updated: 2026-11-30 (evening). Read this first in any new session; `CLAUDE.md` points here.
Every change in full detail: [`docs/work_log_detailed.md`](docs/work_log_detailed.md).*

---

## 0. Status at a glance

| | |
|---|---|
| **What** | A local job-application assistant: FastAPI + vanilla-JS dashboard + SQLite + Playwright, plus a Telegram bot and a Chrome extension. |
| **Where** | `C:\Users\akashreddy1\OneDrive\Desktop\JobBot` (OneDrive-synced Desktop, the user's choice) |
| **Health** | **120 unit tests passing.** Everything works in demo mode; the main flows have also been used on real sites (§7). |
| **In real use** | The user applies to real jobs. **The first real application through the Chrome extension worked** (Cred, application 9, 2026-11-30 15:49). |
| **Biggest lesson** | Sites often reject applications from the automated (Playwright) window even after a person solves the captcha. **Applying with the Chrome extension (the user's own browser) is the recommended way.** The in-app automated Apply stays for sites that accept it. |
| **User's goal** | Use it personally now, then **sell it as a subscription startup** (§9). |

---

## 1. What JobBot does

1. **Finds jobs** only from public APIs and feeds:
   - company boards on **Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee** (120 verified companies are one click away);
   - remote boards **Remotive, Remote OK, We Work Remotely, Jobicy, Himalayas, Arbeitnow**;
   - jobs the user pastes in.

   It **never** scrapes or automates LinkedIn, Naukri or Indeed.
2. **Filters and scores** each job locally, without AI: fit score 0–100; remote / hybrid / country detection; 22 role types (all software and IT roles); deal-breakers; excluded words.
3. **Tailors a resume** per job (ATS-safe PDF, 3 templates), plus a cover note and draft answers. The **fabrication validator** makes sure nothing is invented. It aims for an ATS score of 90% using true keywords only.
4. **Applies, always with the person in control:**
   - **Chrome extension (recommended):** fills the form inside the user's own browser. The user solves any captcha and clicks Submit.
   - **In-app Apply:** a visible automated browser fills Greenhouse/Lever forms, asks about unknown fields, and waits for "Confirm submit". It handles emailed security codes (typed by the user, or read from their email) and captchas (the person solves them).
   - **Apply queue:** jobs the user approved are applied to one at a time, within set hours, with a gap and a daily limit.
   - **Outbox:** application emails to HR with the resume attached. Drafts only: every email needs a Send click. Follow-ups and reply detection included.
5. **Telegram bot** (@AutoJob_application_bot, paired): notifications, a morning digest, and buttons for every decision.
6. **Tracks everything:** tracker stages, Today tab, follow-ups, stats and CSV, an events board (hackathons, walk-ins), job briefs, a written-question coach, AI usage, keep-awake and battery alerts.

The original specification is `C:\Users\akashreddy1\Downloads\job_bot_prompt.md`.

---

## 2. Hard rules (never break these)

| # | Rule | How it is enforced |
|---|---|---|
| 1 | **Never invent facts** | `resume/validator.py` checks all AI output (skills, numbers, and bullets traced by id). Employers, titles and dates come only from the profile. The coach and brief use the same validator. A `total_experience_years` the user wrote (even 0) is never overridden. |
| 2 | **Nothing is submitted without the user's click** | In-app Apply waits for "Confirm submit" (the queue defaults to confirm, one tap on Telegram). The extension **never clicks Submit**. The Outbox sends only on a Send click. Server middleware rejects non-GET `/api/` calls without the `X-JobBot: 1` header, and any Host that isn't localhost. |
| 3 | **No LinkedIn / Naukri / Indeed automation** | `jobs.BLOCKED_HOSTS`; `runner.form_type()` automates only `*.greenhouse.io`, `jobs.lever.co` and the demo form. |
| 4 | **Ask instead of guessing** | `apply/fields.plan()` fills only what the profile or saved answers support. Yes/no questions never get profile facts. Everything else is asked: in the dashboard, on Telegram, or as yellow outlines in the extension. |
| 5 | **Never type passwords into job sites** | A password field sets the status to `login_needed`, and the user logs in. The extension skips password fields and never saves answers labelled "password". **The only stored secret** is the optional email *app password* (the user's choice, 2026-11-27). It is used read-only for codes and replies, and for sending only when Outbox sending is on. |
| 6 | **Data stays local** | SQLite + local files; the server is on 127.0.0.1; the extension talks only to 127.0.0.1. Outside connections: job APIs, the chosen AI, Telegram, and the user's own email. |
| 7 | **Captchas: never solve or bypass them** | No solver services and no stealth or fingerprint spoofing: the automated window still says it is automated. JobBot detects the captcha, shows the person, and waits. The answer to captcha rejections is the extension, not evasion. |
| 8 | **Respect the job boards' terms** | Board jobs show "via &lt;board&gt;" and link to the board's own page. Each board is fetched at most every 6 hours. Remotive and Arbeitnow require a paid agreement for commercial use. |

---

## 3. Current state on this PC (2026-11-30)

**Setup**
- **Python:** no system Python. `.venv` has Python 3.12, made with `uv` (`C:\Users\akashreddy1\.local\bin\uv.exe`). Run everything with `.venv\Scripts\python.exe`. Playwright's Chromium is installed.
- **AI:** `claude_code`, using the `claude.exe` bundled with the VS Code extension: `C:/Users/akashreddy1/.vscode/extensions/anthropic.claude-code-2.1.332-win32-x64/resources/native-binary/claude.exe`. This path **breaks when the extension updates**. Fix: `npm install -g @anthropic-ai/claude-code`, then set the command back to `claude`.

**The user's data and settings**
- **Profile:** filled in.
  - Education: B.Tech at GRIET, 2022–2026.
  - Work: Accenture since Dec 2025 (intern, then full-time since May 2026), plus contract work during college (Outlier, DataAnnotation, micro1).
  - `total_experience_years` is **0**. The user was advised to set it to about **0.5**, because application forms and job briefs use this number.
- **Job sources:** 12 Greenhouse + 5 Lever companies. The remote boards are **off** and the 120-company directory **hasn't been added yet**. Fetch on startup is on, and the scheduler also fetches every 4 hours.
- **Filters:** 20 role types ticked; remote = include; locations Hyderabad / Bangalore / India; excluded words intern, principal, director, staff, manager, lead, senior, sr. These are strict: most fetches add 0 new jobs.
- **Telegram:** bot **@AutoJob_application_bot**, enabled and **paired**, digest at 08:30. The token was pasted into the chat on 2026-11-30; the user knows they can `/revoke` it in @BotFather and paste a new one.
- **Email:** reading emailed security codes is **on** (a Gmail app password is in config.yaml). Outbox sending is **off**.
- **Queue:** 20 per day, 09:00–21:00, confirm mode. Still queued: job 16 (Zscaler) and job 4 (GitLab, Applied AI).

**Applications so far**
- **Cred:** applied through the extension (application 9).
- **GitLab "Intermediate Backend Engineer":**
  - The first "submitted" record (application 5) was wrong. It was corrected to "not completed" and the job went back to Ready.
  - Application 10 (in-app Apply) was "submitting" at 15:54. **Its result still needs checking.**
- **Meesho:** several in-app attempts failed after captchas. Use the extension instead.

**Things to remember**
- **The user must restart JobBot after any code change.** The running copy keeps the old code in memory; this caused confusion on 2026-11-30.
- **The Chrome extension** must be loaded once: `chrome://extensions` → Developer mode → Load unpacked → choose the `extension` folder.

**GitHub (since 2026-11-30)**
- JobBot is in the **private** repo `github.com/akshayreddy9/jobbot`, branch `main`. Commits use the GitHub noreply address `98685552+akshayreddy9@users.noreply.github.com`.
- **Deliberately NOT on GitHub** (see `.gitignore`): `config.yaml` (Telegram token, email app password), `profile.yaml` + `.bak`, `data/` (database, saved answers, logs), `output/` (resumes, screenshots), `.venv/`.
- **On another computer:**
  1. `git clone https://github.com/akshayreddy9/jobbot.git`
  2. Run `install_windows.bat` (or `bash install_mac.sh`).
  3. Copy `profile.yaml` and `config.yaml` over by hand (USB or a private cloud folder, **never** git), or run the setup wizard again.
  4. Load the `extension` folder in Chrome.
  5. The job history (`data/jobbot.db`) stays on this laptop unless it is copied over too.
- **After changes:** `git add -A && git commit -m "..." && git push`. Before pushing, check `git status`: personal files must never show up.
- The user's other Desktop projects are on GitHub too:
  - public: admin-hub, craftkiya, gmai, ggpay (Gpay), fieldpulse (MSR), paytwin (paytm), phonepay;
  - private: airtwin, globalsubscription.

---

## 4. How to run

| What | Windows | macOS |
|---|---|---|
| Install | `install_windows.bat` | `bash install_mac.sh` |
| Start | `start_windows.bat` | `./start_mac.sh` |
| Demo (fake person and jobs, fake AI, demo form, offline) | `start_demo_windows.bat` | `./start_mac.sh --demo` |
| Tests | `.venv\Scripts\python -m pytest` | `.venv/bin/python -m pytest` |

- The dashboard runs at **http://localhost:8765**. `run.py` options: `--demo`, `--port N`, `--no-browser`.
- Demo mode uses `data/demo/` and `output/demo/`, and its own browser profile `%LOCALAPPDATA%\JobBot\browser_profile_demo`.
- The apply browser keeps its cookies in `%LOCALAPPDATA%\JobBot\browser_profile`. This is outside OneDrive on purpose (OneDrive locks browser files while syncing).

---

## 5. Architecture and file map

```
JobBot/
├── run.py                     # start: dirs, logging, config, db, startup tasks, scheduler, Telegram bot, uvicorn (127.0.0.1)
├── config.example.yaml        # all defaults; missing keys are merged into config.yaml when it loads
├── profile.example.yaml       # profile template
├── install_* / start_* scripts, requirements.txt, README.md (user guide), HANDOFF.md, CLAUDE.md
├── docs/work_log_detailed.md  # full history of every change (archived old HANDOFF)
├── extension/                 # JobBot Helper for Chrome/Edge (Manifest V3, "Load unpacked")
│   ├── manifest.json          # content script on Greenhouse/Lever/Ashby/Workable/SmartRecruiters/Recruitee + localhost
│   ├── background.js          # passes calls to http://127.0.0.1:<port> with X-JobBot: 1; files travel as base64
│   ├── content.js             # reads fields (same rules as SCAN_JS) → /api/extension/plan → fills them React-safely,
│   │                          # picks dropdown options, attaches the resume, outlines questions in yellow,
│   │                          # "mark as applied". It NEVER submits.
│   └── popup.html / popup.js  # connection status, "Fill this application" on any site (activeTab + scripting), port
├── jobbot/
│   ├── paths.py               # every path; demo switch; BROWSER_PROFILE_DIR in %LOCALAPPDATA%
│   ├── config.py, profile.py  # YAML load/save; profile_version(); years_from_dates() only when the field is missing
│   ├── db.py                  # schema v4 + automatic column upgrades (JOB_COLUMNS_ADDED), settings, events
│   ├── server.py              # FastAPI: all /api routes, friendly errors, safety middleware, demo form, startup_tasks
│   ├── state.py               # BASE_URL (set by run.py)
│   ├── ai/                    # providers: claude_code, ollama, lmstudio, openai_compatible, gemini, groq, demo.
│   │                          # base.py counts every call in ai_usage; json_utils (strict JSON, one retry); cache.py
│   ├── skills.py              # 333-skill vocabulary + aliases, fast whole-word matching
│   ├── jd.py, scoring.py      # job-description analysis; fit score (deal-breakers force "skip")
│   ├── location.py            # remote/hybrid/countries/regions/worldwide; reads "must be based in X" from descriptions
│   ├── playbooks.py           # 22 role playbooks; classify_title(); generic playbooks count half
│   ├── fetchers.py            # 6 company platforms + 6 remote boards, 12 at a time;
│   │                          # SmartRecruiters details only for jobs passing the filters
│   ├── company_directory.py   # 120 verified company names (checked 2026-11-30)
│   ├── jobs.py                # filters (remote/countries/categories/whole-word excludes), insert/dedupe/rescore,
│   │                          # one-fetch-at-a-time lock + filtered-out reasons, list filters, facets, backfill,
│   │                          # find_by_url()
│   ├── resume/                # tailor.py, validator.py (hard rule 1), render.py (PDF + ATS score), builder.py, templates/
│   ├── apply/
│   │   ├── fields.py          # SCAN_JS, CODE_INPUTS_JS (also new untagged boxes), CAPTCHA_JS, plan(), saved answers
│   │   ├── email_code.py      # reads emailed codes over IMAP, read-only; has_login()
│   │   └── runner.py          # in-app apply thread: fill → ask → confirm → submit → captcha/code → success/screenshot.
│   │                          # Remembers what it typed; never applies twice; repeated captchas → "use your normal browser"
│   ├── extension_api.py       # plan_for_page(), file_for(), mark_applied() for the extension
│   ├── apply_queue.py         # add/remove/list, why_waiting(), tick() (skips jobs already applied to)
│   ├── scheduler.py           # every 20 s: queue, keep-awake, battery, fetch every N hours (own thread), digest, outbox
│   ├── telegram_bot.py        # long-polling bot: pairing code, commands, buttons, Q&A, code replies
│   ├── notify.py              # sends to Telegram when paired (silent otherwise and in tests)
│   ├── outreach.py            # Outbox: drafts, SMTP send on click, follow-ups, IMAP reply detection, daily limit
│   ├── happenings.py          # events board (manual + RSS/Atom feeds)
│   ├── brief.py, coach.py     # job brief; written-question coach (angles + real facts)
│   └── digest.py, usage.py, power.py, tracker.py, profile_draft.py, logging_setup.py
├── playbooks/                 # 22 YAML role playbooks
├── web/                       # index.html, style.css, app.js (core), features.js (queue/brief/coach/outbox/events/settings)
├── demo/                      # sample_profile.yaml, sample_jobs.json, demo_form.html (questions, code, demo captcha on job 2)
├── tests/                     # 120 tests; conftest.py `sandbox` fixture (temporary config/profile/db), JOBBOT_TESTING=1
├── data/                      # jobbot.db, logs/jobbot.log, saved_answers.yaml        (gitignored)
└── output/                    # resumes/, screenshots/                               (gitignored)
```

### Database (`data/jobbot.db`, schema v4)
- **jobs:** source and ids, company, title, location, url, apply_url, description, posted_at, dedupe_key (unique), playbook, fit_score / fit_label, matched / missing skills, warnings, **remote, location_info (JSON), category, via**, stage, notes, stage_changed_at.
- **resumes:** version, profile_version, template, content_json, pdf_path, ats_score, missing_keywords, removed_items, cover_note, screening_answers, approved.
- **applications:** method (`greenhouse_form` / `lever_form` / `demo_form` / `manual` / `email` / `extension`), status, pending_questions, screenshot, error, applied_at.
- **events:** the audit log.
- **settings:** key/value: schema_version, setup_done, last_fetch_at, telegram_pair_code, last_digest_day, last_outbox_check, `board_last_fetch:<board>`.
- **ai_cache**, and (since v3) **apply_queue**, **outbox**, **happenings**, **ai_usage**.
- Job stages: `new → ready → applied → interview → offer → rejected / closed`, plus `skipped`.
- Application statuses: `starting, filling, waiting_user, login_needed, ready_to_submit, submitting, captcha_needed, code_needed, check_browser, submitted, marked_applied, cancelled, failed, manual`.

### Key design decisions
- The fit score never uses AI. Required skills weigh ×1.5 and playbook keywords ×2. Fit ≥ 60, stretch ≥ 40.
- Resume tailoring gives the AI each bullet with an id (`e0.1`), so every line can be traced to a real fact. "Build without AI" is always available.
- Greenhouse apply link: `boards.greenhouse.io/embed/job_app?for={slug}&token={id}`. Lever: the posting link + `/apply`.
- Saved form answers live in `data/saved_answers.yaml`, not in profile.yaml.
- Only one automatic apply runs at a time; unfinished ones are cancelled at startup. **JobBot never applies to a job already at "applied" or later.**
- Only one job fetch runs at a time. Each board is fetched at most every 6 hours.
- New dashboard code goes in `web/features.js`; `app.js` has small hooks for it.

---

## 6. Work log (condensed; full detail in `docs/work_log_detailed.md`)

**2026-11-26: Phases 1–6 from the spec.**
- Built: foundation and AI layer; job discovery + fit scoring; resume builder + validator + PDF; in-app Apply; Tracker and Today; installers + setup wizard.
- Review pass: safety middleware, deal-breakers, faster scoring (30 → 1.3 ms per job), cleanup of stale applies, link normalisation, "no form found" detection, use of the approved resume, schema v2.

**2026-11-27 (other sessions).**
- Loosened the user's over-strict filters.
- Better Greenhouse filling: reads searchable-dropdown choices; yes/no questions never get profile facts; a country rule.
- Emailed security codes: typed in the dashboard, or read automatically over IMAP (optional).
- ATS target of 90% using true keywords only (`boost_keywords`; the best honest score is shown).
- Captchas: detected; the person solves them and JobBot waits. The apply browser keeps its cookies.

**2026-11-30.**
1. **Phone control + competitor features:** Telegram bot, apply queue, scheduler, Outbox, events board, brief, coach, AI usage, keep-awake and battery alerts, morning digest. Schema v3.
2. **Many more jobs:** 4 more platforms + 6 remote boards; the 120-company directory; remote and country detection; 15 new role types (22 in total); 333 skills; filtering on the server; schema v4. Measured: about 15,400 jobs from 126 sources in 92 seconds.
3. **Fixes after the first real day:**
   - GitLab's code boxes weren't recognised, so a false "submitted" was recorded (corrected in the database).
   - An automatic re-Submit after captchas started new captchas (removed).
   - The queue applied again to a job already applied to (now blocked).
   - Fetches overlapped (now locked); results show why jobs were filtered out.
   - A years-of-experience fallback overstated experience (now used only when the field is missing).
4. **Chrome extension** (`extension/` + `extension_api.py`): fixes "an error occurred" after captchas by filling the form in the user's own browser. Tested on the demo form and on the real GitLab and Meesho forms without submitting. The user then applied to Cred with it successfully.
5. **This handoff rewritten** (the old version is archived in `docs/`).

---

## 7. Testing

- **120 unit tests:** scoring, validator, JSON retry, de-duplication, filters, PDF, form matching, safety guard, captcha detection, code boxes, Telegram (fake API), queue, Outbox, events, brief, coach, usage, location/remote/country, role categories, fetchers (fake HTTP), extension API, and the live-day fixes.
- **End to end in demo mode:**
  - every tab; resume build and approve;
  - in-app Apply with questions, the emailed code, the demo captcha, and "check the browser";
  - the scheduler picking up a queued job;
  - "It was submitted" clicked while the code was pending → asked again;
  - manual apply; an Outbox draft;
  - the extension loaded into Chromium on the demo form: 8 fields filled, resume attached, marked applied.
- **Real world:**
  - Claude tailoring a resume with nothing invented;
  - a live fetch from 126 sources;
  - read-only scans of real Greenhouse and Lever forms;
  - the extension filling the real GitLab and Meesho forms (no submit);
  - the user's own use: Cred applied with the extension; in-app attempts on Lever failed after captchas.
- **Checks on the user's live JobBot are read-only:** a headless browser with every POST/PUT request blocked.

---

## 8. Open items / known issues

- [ ] **Check GitLab application 10** (in-app; "submitting" at 15:54 on 2026-11-30). If it wasn't confirmed, apply again with the extension.
- [ ] **Resume upload by the extension on real sites** isn't verified yet (it works on the demo form). Watch the first Greenhouse and Lever uploads.
- [ ] **In-app Apply on Lever is unreliable:** hCaptcha rejects the automated window. Prefer the extension, and consider making it the default Apply button.
- [ ] **Recognising GitLab-style code boxes** (new, untagged boxes) has been tested only on a copy of the page layout.
- [ ] **User to-dos:**
  - set `total_experience_years` to about 0.5;
  - click "Add 120 verified companies" and tick the remote boards (few new jobs come in now);
  - loosen the excluded words if they want more jobs;
  - optionally replace the Telegram token.
- [ ] **Claude CLI:** install it permanently (§3).
- [ ] **OneDrive** may briefly lock `data/*.db` and the demo folders. Moving the project to `C:\JobBot` would avoid this.
- [ ] **macOS scripts** are only syntax-checked.
- [ ] **Not used for real yet:** Outbox sending (SMTP) and reply detection.
- [ ] **Smaller limits:**
  - remote detection can't see every restriction;
  - title keywords are still substring matches;
  - the profile's minimum salary isn't enforced.
- [ ] The scheduler and Telegram work only while JobBot is running (laptop on).

---

## 9. Startup / business notes (decisions so far)

- **Captchas:** never bypass them. The product promise is "approve once and JobBot does the rest; you only handle the occasional check". The **extension** (applying from the customer's own browser) is the key product piece. Publish it on the Chrome Web Store later.
- **Rejected:**
  - the NEXIA agency plan: LinkedIn automation, risk of customers' accounts being banned, nothing about captchas;
  - copying the competitor's Telegram bot as-is: a personal Claude Code agent, untruthful form answers, shared Apify keys.
- **Must-haves before selling:**
  - a website with accounts and subscription payments (Razorpay / Stripe);
  - AI on the company's own paid API (a personal Claude plan can't serve customers);
  - a multi-user cloud backend, plus the extension;
  - auto-updates and error reporting;
  - privacy policy and terms (India's DPDP Act);
  - Gmail OAuth instead of app passwords;
  - commercial licences for the job boards (Remotive, Arbeitnow).
- **Competitor features worth adding next** (researched 2026-11-30):
  - a referral finder using the user's own LinkedIn connections CSV (like Jobright);
  - resume A/B testing with reply analytics (like LoopCV);
  - AI mock interviews (like Final Round / JobCopilot), **not** a live "stealth" interview copilot;
  - a LinkedIn profile makeover;
  - visa-sponsorship flags;
  - a "save this job from any page" button in the extension;
  - a "done for you" premium tier with human assistants.
- **Validate first:** 10–20 beta users. Measure interviews per 100 applications, and the AI cost per user (`ai_usage`).

---

## 10. Tips for the next session

- **When the user reports a problem:** read `data/logs/jobbot.log`, the `applications` / `events` tables and `output/screenshots/` first. Then check the live app (port 8765) **read-only** (block POST/PUT) before changing code.
- **After changing code:** tell the user to **restart JobBot**.
- **Shell habits:** use absolute paths. Don't put `$("#…")`-style text inside Bash commands; it trips the safety check. For long multi-line edits, write a Python patch script in the scratchpad instead of a heredoc.
- **Demo test server:** `.venv\Scripts\python.exe run.py --demo --no-browser --port 8799` (POST/PUT need `X-JobBot: 1`). Pause its queue when testing by hand. Afterwards, delete `data/demo`, `output/demo` and `%LOCALAPPDATA%\JobBot\browser_profile_demo` (OneDrive may lock them; retry).
- **Testing the extension:** use `launch_persistent_context(..., headless=False, args=["--headless=new", "--disable-extensions-except=<ext>", "--load-extension=<ext>"])`, then set the port through the service worker with `chrome.storage.local.set({port: 8799})`.
- **Tests:** use the `sandbox` fixture for anything that touches the config, profile or database. Tests never touch the user's real data.
- **Opening the folder in VS Code** while a Claude session is running elsewhere reloads the window and ends that session.
- **Update this file** (work log and open items) after every change.
