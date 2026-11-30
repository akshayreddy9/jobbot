# JobBot: notes for Claude

Read **HANDOFF.md** first. It has the full project status, architecture, the work log, what was tested, and the open items.

Quick facts:
- Local job-application assistant: FastAPI + vanilla JS dashboard at http://localhost:8765, SQLite, Playwright.
- Run Python with `.venv\Scripts\python.exe` (Python 3.12 via uv; there is no system Python on this PC).
- Tests: `.venv\Scripts\python.exe -m pytest` (120 passing as of 2026-11-30; use the `sandbox` fixture for anything touching config/profile/db).
- Demo server for testing: `.venv\Scripts\python.exe run.py --demo --no-browser --port 8799`. POST/PUT API calls need the header `X-JobBot: 1`.
- Never break the hard rules in HANDOFF.md section 2 (no invented facts, no submit without the user's click, no LinkedIn/Naukri/Indeed automation, ask instead of guessing, no passwords typed into job sites (the only stored secret is the optional email app password, chosen by the user on 2026-11-27), data stays local).
- Keep code simple and well commented. The user and their friends are not programmers.
- Update HANDOFF.md (work log + open items) after finishing any change.
- Captchas: never solve or bypass them (no solver services, no stealth/fingerprint spoofing). Detect, show the browser, wait for the person.
- Outbox emails are only DRAFTED automatically; sending always needs the user's Send click (dashboard or Telegram). Telegram only obeys the paired chat. New dashboard code goes in web/features.js.
- When the user reports problems, read data/logs/jobbot.log, the applications/events tables and output/screenshots first; check the live app read-only (block POST/PUT) before changing code.
- The Chrome extension (extension/) fills forms in the user's own browser and must NEVER click Submit.
