"""Tests for the database schema, settings, events and the AI cache."""
from jobbot import db
from jobbot.ai.cache import cached_generate_json
from jobbot.ai.demo import DemoProvider


class CountingProvider(DemoProvider):
    calls = 0

    def generate(self, prompt, system="", json_mode=False):
        CountingProvider.calls += 1
        return '{"value": %d}' % CountingProvider.calls


def test_init_db_creates_all_tables(tmp_path):
    path = tmp_path / "t.db"
    db.init_db(path)
    db.init_db(path)  # running twice must be safe
    with db.connect(path) as conn:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"jobs", "resumes", "applications", "events", "settings", "ai_cache"} <= tables
    assert db.get_setting("schema_version", db_path=path) == str(db.SCHEMA_VERSION)


def test_settings_and_events(tmp_path):
    path = tmp_path / "t.db"
    db.init_db(path)
    db.set_setting("x", "1", db_path=path)
    db.set_setting("x", "2", db_path=path)
    assert db.get_setting("x", db_path=path) == "2"
    assert db.get_setting("missing", "default", db_path=path) == "default"
    db.log_event("note", "hello", db_path=path)
    counts = db.summary_counts(path)
    assert counts["jobs"] == 0 and set(counts["stages"]) == set(db.STAGES)


def test_ai_cache_reuses_answer_until_profile_changes(tmp_path):
    path = tmp_path / "t.db"
    db.init_db(path)
    p = CountingProvider({})
    CountingProvider.calls = 0
    first = cached_generate_json(p, "summary", "prompt", job_id=1, profile_version="v1", db_path=path)
    again = cached_generate_json(p, "summary", "prompt", job_id=1, profile_version="v1", db_path=path)
    assert first == again == {"value": 1}
    assert CountingProvider.calls == 1  # second call came from the cache

    changed = cached_generate_json(p, "summary", "prompt", job_id=1, profile_version="v2", db_path=path)
    assert changed == {"value": 2}
    forced = cached_generate_json(p, "summary", "prompt", job_id=1, profile_version="v2", force=True, db_path=path)
    assert forced == {"value": 3}
