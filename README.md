# JobBot

JobBot is a job-application helper that runs **only on your own computer**. It:

1. **finds jobs** that match you (from public Greenhouse and Lever job boards, or jobs you paste in yourself),
2. gives each job a **fit score** (Fit / Stretch / Low match) and shows the skills you have and don't have,
3. builds a **tailored, ATS-friendly PDF resume** for each job, plus a short cover note and draft answers,
4. **fills in the application form** in a browser window you can see, and only submits when **you** click *Confirm submit*,
5. keeps a **tracker** of everything (stages, notes, follow-ups, interview-rate stats, CSV export).

### Promises

- **It never invents anything.** Every skill, employer, date and number on your resume comes from your profile. If the AI tries to add something else, JobBot removes it and lists it under "Missing skills" for you to decide.
- **Nothing is submitted without your click.**
- **No LinkedIn / Naukri / Indeed automation.** You can paste those jobs in and get a tailored resume, but you apply on those sites yourself.
- **It asks instead of guessing.** Salary, visa, notice period and other unusual questions are asked in the dashboard.
- **It never types passwords into websites.** If a site needs a login, you log in yourself. (The only password JobBot can store is an optional email *app password*, used read-only to read security codes. See "Applying".)
- **Your data stays on your computer.** Nothing leaves it except job-board searches and the requests sent to the AI you choose.

---

## 1. Install (one time)

### Windows 10 / 11

1. **Install Python** from <https://www.python.org/downloads/> (version 3.11 or newer).
   On the first installer screen, **tick "Add python.exe to PATH"**, then click *Install Now*.
2. Open the `JobBot` folder and **double-click `install_windows.bat`**.
   A black window shows the progress. It takes a few minutes and downloads about 200 MB. When it says **Done!**, press a key to close it.

### macOS

1. **Install Python** from <https://www.python.org/downloads/> (3.11 or newer).
2. Open **Terminal** (press Cmd+Space, type *Terminal*, press Enter).
3. Type `cd ` (with a space after it), drag the `JobBot` folder into the Terminal window, and press Enter.
4. Type `bash install_mac.sh` and press Enter. Wait for **Done!**

---

## 2. Start JobBot

- **Windows:** double-click **`start_windows.bat`**.
- **Mac:** in Terminal (inside the JobBot folder), type `./start_mac.sh`.

Your browser opens **http://localhost:8765**. Keep the black/Terminal window open while you use JobBot, and close it to stop.

**Just want to try it first?** Double-click **`start_demo_windows.bat`** (Windows) or `./start_mac.sh --demo` (Mac). Demo mode uses a made-up person, 5 sample jobs, a fake AI and a fake application form. It works offline and keeps its data separate from yours.

---

## 3. First run: the setup wizard

The first time you start JobBot it walks you through four steps:

1. **Upload your resume** (PDF or DOCX). The AI *drafts* your profile from it.
2. **Review your profile.** Fix mistakes and fill the gaps (notice period, preferred roles and cities, standard answers). **This profile is the only source of truth.**
3. **Choose an AI** and click **Test AI connection** (see section 5).
4. **Add companies to watch** (see section 4).

You can change all of this later in the **Profile** and **Settings** tabs.

---

## 4. Daily use

| Tab | What it's for |
|---|---|
| **Today** | Your daily goal (e.g. 3 / 5 applied), a **Do next** list of the best new jobs, and **follow-ups** for applications with no news after 7 days. |
| **Jobs** | **Fetch new jobs**, or **+ Add job manually** (paste the link and the job description). Each card shows the fit score, the skills you have and the ones you're missing, plus buttons: **Preview resume · Apply · Skip · Open posting**. |
| **Tracker** | Every job and its stage (New → Ready → Applied → Interview → Offer / Rejected / Closed). Add notes, see the history, view stats, and **Export CSV**. |
| **Profile** | Edit your master profile and see the answers JobBot remembered from forms. |
| **Settings** | AI provider, companies, filters, daily target, and submit mode. |

### Companies to watch

JobBot reads public job boards that allow it. In **Settings → Job sources**, add company names as they appear in the board link:

- `https://boards.greenhouse.io/`**`stripe`** → put `stripe` under **Greenhouse**
- `https://jobs.lever.co/`**`meesho`** → put `meesho` under **Lever**

You can also paste the whole link. Companies that don't exist are skipped with a warning.

**"Found 1000 jobs, 0 new, 1000 filtered out"?** Your filters are too strict. If **Filters → Title keywords** is empty, JobBot uses your profile's preferred roles, and a job title must contain every word of one of them. A role like "Software Development Engineer (SDE)" matches almost nothing. Put short, simple keywords in Title keywords instead, one per line (e.g. `software engineer`, `backend`, `developer`).

### Building a resume

Click **Build resume** (or **Preview resume**) on a job. You'll see:
- the **PDF preview** and the **ATS keyword match %**, with the job keywords that aren't on your resume. JobBot aims for **90%+** by using every job keyword that is true for you (skills, bullets and projects from your profile). If that isn't enough, it shows the highest honest score for the job and which missing skills block 90%. It never adds a skill you don't have.
- **Missing skills.** Only add one to your profile if you really have it,
- editable summary, skills, bullets, cover note and draft answers. Click **Save edits** to re-make the PDF,
- **Regenerate** (ask the AI again), **Build without AI**, and **Approve** (moves the job to *Ready*).

Resumes are saved as `output/resumes/<Name>_<Role>_<Company>.pdf`.

### Applying

Click **Apply** on a job:
- **Greenhouse / Lever jobs:** a browser window opens and JobBot fills in your details and uploads your resume. If there are questions it can't answer from your profile, a panel at the bottom of the dashboard asks you. Tick *Remember these answers* to reuse them next time. Then check the form in the browser and click **Confirm submit** in the dashboard. If the site emails you a **security code**, a box appears in the dashboard: copy the code from your email, paste it there, and JobBot types it in and submits again. To skip even that, turn on **Settings → Email**: JobBot then reads the code from your email by itself (read-only, using a Gmail *app password* from <https://myaccount.google.com/apppasswords>; 2-Step Verification must be on). JobBot detects the confirmation page, saves a screenshot, and moves the job to *Applied*.
- **Captchas** ("I'm not a robot", picking pictures, "verify you are human"): these are the site checking that a real person is applying, so **you** solve them. JobBot never does. When one appears, JobBot brings the browser window to the front, the dashboard says *Solve the check in the browser window*, and the browser tab title changes to **⚠ JobBot needs you**. Solve it, and JobBot carries on by itself (it presses Submit again if the site needs that). The apply browser keeps its cookies between applications, like a normal browser, so these checks show up less often.
- **Other sites (LinkedIn, Naukri, company sites…):** JobBot opens the posting and copies your resume's file path and cover note to the clipboard. You apply on the site, then click **Mark as applied**.

---

### Your phone: Telegram (optional, recommended)
Control JobBot from your phone. It messages you when it needs you (a question, Confirm submit, a captcha, an emailed
code), sends a morning digest, and tells you about new good jobs.
1. In Telegram, open **@BotFather**, send `/newbot`, choose a name. Copy the **token** it gives you.
2. In JobBot: **Settings → Telegram**, paste the token, tick **Turn on**, click **Save**.
3. Open your new bot in Telegram and send the pairing message shown in Settings (e.g. `/start 123456`). Only your phone can control it.

Useful commands: `/jobs` (best new jobs with buttons), `/queue`, `/status`, `/today`, `/outbox`, `/events`,
`/brief 12`, `/coach <question>`, `/usage`, `/help`. It works only while JobBot is running on your laptop.

### Apply queue: apply through the day automatically
Click **➕ Queue** on a job (or on Telegram). JobBot applies to queued jobs **one at a time**, only between your hours,
with a gap between applications and a daily limit (Settings → Apply queue & automatic work). Queueing a job is your OK
to apply. JobBot still asks you before each submit (one tap on Telegram) unless you choose "submit directly", and it
still stops for questions, captchas and emailed codes. It keeps the laptop awake while there's work, and warns you when
the battery is low. Every few hours it also looks for new jobs and pre-builds resumes for the best ones.

### Outbox: email HR directly
Many companies (especially startups) accept applications by email. **✉ Email HR** on a job card drafts an email with
your cover note and tailored resume attached, to the address in the posting (or one you type). Check it in the
**Outbox** tab and click **Send**. Nothing is ever sent without your click. After a week without a reply JobBot drafts a
polite follow-up for you to send, and it notices when a recruiter replies. Needs the Email card set up (app password),
plus "Allow sending" in Settings. Keep the daily limit low so Gmail doesn't flag you.

### Events, job briefs and written questions
- **Events** tab: hackathons, walk-in drives and meetups. Add them yourself, or add RSS feeds in Settings.
- **Brief** on a job card: how you fit, gaps, years asked vs yours, and things to watch out for (night shift, bond,
  relocation, the company's AI-use policy…).
- **💡 Ideas from my profile** next to written questions while applying: an angle and your real examples. Write the
  final answer in your own words; companies spot copy-pasted AI answers.

### More jobs: companies, remote boards, role types and countries
**Settings → Job sources:**
- **➕ Add 120 verified companies**: Stripe, Databricks, OpenAI, Notion, Freshworks, Swiggy, Meesho, Paytm and more,
  on Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Recruitee (all checked to have open jobs).
  You can add any other company that uses one of these sites: copy the name from its careers link.
- **Remote job boards**: tick Remotive, Remote OK, We Work Remotely, Jobicy, Himalayas, Arbeitnow for thousands of
  remote software jobs. JobBot credits each board ("via …") and links to its page, as they ask.
- **Role types**: tick the kinds of jobs you want (frontend, backend, mobile, DevOps/cloud, data, ML/AI, QA, security,
  embedded, game dev, Salesforce/ServiceNow, support, architect, DBA/IT, UI/UX…) or click
  **Select all software & IT roles**.
- **Where**: include remote jobs (recommended), remote only, or no remote; and the countries you can work in.
  A remote job is kept only if it's open to your countries (or worldwide).

On the **Jobs** tab, filter by 🌍 Remote, country, role type, or search by title/company. Fetching from all 120
companies and the boards takes about 1-3 minutes. On Telegram: `/jobs remote`, `/jobs India`.

### 🧩 Apply in your own browser (Chrome extension), recommended
Many sites reject applications from a browser window controlled by automation, even after you solve the captcha
("an error occurred"). The **JobBot Helper** extension fills the form inside **your normal Chrome or Edge** instead,
so captchas work normally, and you click Submit yourself.
1. Open `chrome://extensions` (Edge: `edge://extensions`) and switch on **Developer mode**.
2. Click **Load unpacked** and choose the `extension` folder inside JobBot. Pin the 🤖 icon.
3. On a job card click **🧩 Apply in my browser**. On the form click **Fill with JobBot**, check everything, answer
   the questions outlined in yellow, click the site's **Submit**, then **Mark as applied**.
Keep JobBot running while you use it. The extension only talks to JobBot on your own computer.

## 5. Choosing an AI

| Option | Cost | What you need |
|---|---|---|
| **Claude Code** (default) | Included in Claude Pro/Max | Install Claude Code (<https://claude.com/claude-code>, or run `npm install -g @anthropic-ai/claude-code`), open a terminal, type `claude`, and log in once. |
| **Ollama** | Free, runs on your computer | Install from <https://ollama.com>, then run `ollama pull qwen2.5:7b`. Works best with 16 GB of RAM. |
| **LM Studio** | Free, runs on your computer | Install from <https://lmstudio.ai>, download a model, and start the server from the *Developer* tab. |
| **Google Gemini** | Free key | Get a key at <https://aistudio.google.com/apikey> and paste it in Settings. |
| **Groq** | Free key | Get a key at <https://console.groq.com/keys> and paste it in Settings. |

- **"Claude usage limit reached, try later"** means your Claude plan's limit is used up for now. Wait, or switch AI in Settings.
- If the AI is unavailable, **Build without AI** still makes a tailored resume using simple keyword ranking.
- API keys are stored only in `config.yaml` on your computer and are never shown in the dashboard again.

---

## 6. Where things are stored

| What | Where |
|---|---|
| Your profile | `profile.yaml` (the previous version is kept as `profile.yaml.bak`) |
| Settings | `config.yaml` |
| Jobs, tracker, history | `data/jobbot.db` |
| Answers remembered from forms | `data/saved_answers.yaml` |
| Logs (useful when something goes wrong) | `data/logs/jobbot.log` |
| Tailored resumes and cover notes | `output/resumes/` |
| Proof-of-application screenshots | `output/screenshots/` |

### Sharing JobBot with a friend

Give them the folder **without** `profile.yaml`, `config.yaml`, `data/`, `output/` and `.venv/`. Those hold your personal data, and `.venv` only works on your computer. They run the installer and get their own fresh setup.

---

## 7. Troubleshooting

- **The installer says Python was not found:** install Python (section 1) and tick *Add python.exe to PATH*.
- **"Port 8765 is already in use":** JobBot is already running, so use the open browser tab.
- **"The 'claude' command was not found":** install Claude Code (section 5). If it's installed somewhere unusual, put its full path in Settings → *Command*.
- **"The PDF browser is missing":** run the installer again.
- **A form wasn't filled completely:** fill the rest in the browser window yourself, then click *Confirm submit*. Every site is a little different.
- **The folder is inside OneDrive:** it works, but OneDrive may briefly lock files while syncing. If you see "database is locked", wait a moment and try again, or move JobBot to a folder outside OneDrive (e.g. `C:\JobBot`).
- **Anything else:** look at the last lines of `data/logs/jobbot.log`.

---

## For developers

```
.venv\Scripts\python -m pytest          # Windows: run the unit tests
.venv/bin/python -m pytest              # macOS
```

| Path | What's inside |
|---|---|
| `run.py` | Starts the server (`--demo`, `--port`, `--no-browser`) |
| `jobbot/server.py` | All `/api/...` endpoints, plus friendly error handling |
| `jobbot/ai/` | One file per AI provider; `json_utils.py` (strict JSON + one retry); `cache.py` (per job + profile version) |
| `jobbot/skills.py`, `jd.py`, `scoring.py` | Skill vocabulary, job-description analysis, local fit score (no AI) |
| `jobbot/fetchers.py`, `jobs.py` | Greenhouse/Lever fetching, filters, de-duplication, job storage |
| `jobbot/resume/` | `tailor.py` (prompts and assembly), `validator.py` (fabrication check), `render.py` (Jinja2 → PDF, ATS score), `builder.py`, `templates/` |
| `jobbot/apply/` | `fields.py` (label-based form reading and answering), `runner.py` (visible-browser apply flow) |
| `jobbot/tracker.py` | Today tab, stats, CSV |
| `playbooks/*.yaml` | Role playbooks (keywords, section order, bullet patterns, page rules) |
| `web/` | Dashboard (plain HTML/CSS/JS, no build step) |
| `demo/` | Sample profile, sample jobs and a fake application form for `--demo` |
