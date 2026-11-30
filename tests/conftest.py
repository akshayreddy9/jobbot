"""Make `import jobbot` work when running pytest from the JobBot folder,
and keep tests away from the user's real data."""
import os
import shutil
import sys
from pathlib import Path

import pytest

# Must be set before jobbot is imported: tests never write AI usage rows or send Telegram messages
os.environ["JOBBOT_TESTING"] = "1"

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """A throw-away JobBot home: its own config.yaml, profile (the demo person), database and output folders.
    Use this in any test that calls code which loads the config/profile or uses the database."""
    from jobbot import config, db, paths

    data = tmp_path / "data"
    out = tmp_path / "output"
    for name, value in {
        "DATA_DIR": data, "OUTPUT_DIR": out, "DB_PATH": data / "jobbot.db", "CONFIG_PATH": tmp_path / "config.yaml",
        "PROFILE_PATH": tmp_path / "profile.yaml", "PROFILE_TEMPLATE": ROOT / "demo" / "sample_profile.yaml",
        "UPLOAD_DIR": data / "uploads", "AI_WORK_DIR": data / "ai_work", "RESUME_DIR": out / "resumes",
        "SCREENSHOT_DIR": out / "screenshots", "LOG_DIR": data / "logs",
    }.items():
        monkeypatch.setattr(paths, name, value)
    paths.ensure_dirs()
    shutil.copyfile(ROOT / "demo" / "sample_profile.yaml", tmp_path / "profile.yaml")
    cfg = config.load_config()
    cfg["ai"]["provider"] = "demo"
    config.save_config(cfg)
    db.init_db()
    return tmp_path
