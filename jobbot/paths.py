"""Every file and folder JobBot uses, in one place.

We use pathlib so the same code works on Windows and macOS.
Demo mode (python run.py --demo) uses separate folders so it never touches your real data.
"""
import os
import sys
from pathlib import Path

# The JobBot folder (the one that contains run.py)
ROOT = Path(__file__).resolve().parent.parent

# run.py sets JOBBOT_DEMO=1 before importing anything else when started with --demo
DEMO = os.environ.get("JOBBOT_DEMO") == "1"

if DEMO:
    DATA_DIR = ROOT / "data" / "demo"
    OUTPUT_DIR = ROOT / "output" / "demo"
    CONFIG_PATH = DATA_DIR / "config.yaml"
    PROFILE_PATH = DATA_DIR / "profile.yaml"
    PROFILE_TEMPLATE = ROOT / "demo" / "sample_profile.yaml"
else:
    DATA_DIR = ROOT / "data"
    OUTPUT_DIR = ROOT / "output"
    CONFIG_PATH = ROOT / "config.yaml"
    PROFILE_PATH = ROOT / "profile.yaml"
    PROFILE_TEMPLATE = ROOT / "profile.example.yaml"

CONFIG_TEMPLATE = ROOT / "config.example.yaml"

# The apply browser's saved cookies/logins. Kept in the computer's local app-data folder, NOT next to the
# project, because cloud-sync tools (OneDrive, iCloud) lock browser files while syncing them.
if sys.platform == "win32":
    _APP_DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "JobBot"
elif sys.platform == "darwin":
    _APP_DATA = Path.home() / "Library" / "Application Support" / "JobBot"
else:
    _APP_DATA = Path.home() / ".local" / "share" / "JobBot"
BROWSER_PROFILE_DIR = _APP_DATA / ("browser_profile_demo" if DEMO else "browser_profile")
DB_PATH = DATA_DIR / "jobbot.db"
LOG_DIR = ROOT / "data" / "logs"
LOG_FILE = LOG_DIR / "jobbot.log"
UPLOAD_DIR = DATA_DIR / "uploads"
AI_WORK_DIR = DATA_DIR / "ai_work"      # empty folder the `claude` command runs in
RESUME_DIR = OUTPUT_DIR / "resumes"
SCREENSHOT_DIR = OUTPUT_DIR / "screenshots"
PLAYBOOK_DIR = ROOT / "playbooks"
WEB_DIR = ROOT / "web"
DEMO_DIR = ROOT / "demo"


def ensure_dirs() -> None:
    """Create the runtime folders if they don't exist yet."""
    for folder in (DATA_DIR, LOG_DIR, UPLOAD_DIR, AI_WORK_DIR, RESUME_DIR, SCREENSHOT_DIR):
        folder.mkdir(parents=True, exist_ok=True)
