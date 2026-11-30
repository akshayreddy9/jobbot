"""Cache AI answers per (task, job, profile version) so nothing is generated twice.

If the profile changes, its version changes, so old answers are no longer used.
Pass force=True (the "Regenerate" button) to skip the cache.
"""
import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .. import db
from .base import AIProvider
from .json_utils import generate_json


def make_key(task: str, job_id: int | None, profile_version: str, provider: AIProvider,
             prompt: str, system: str) -> str:
    raw = "\x1f".join([task, str(job_id), profile_version, provider.name, provider.model, system, prompt])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def cached_generate_json(provider: AIProvider, task: str, prompt: str, system: str = "",
                         schema: type[BaseModel] | None = None, job_id: int | None = None,
                         profile_version: str = "", force: bool = False,
                         db_path: Path | None = None) -> Any:
    key = make_key(task, job_id, profile_version, provider, prompt, system)
    if not force:
        with db.connect(db_path) as conn:
            row = conn.execute("SELECT response FROM ai_cache WHERE cache_key = ?", (key,)).fetchone()
        if row:
            return json.loads(row["response"])

    result = generate_json(provider, prompt, system, schema)
    with db.connect(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO ai_cache(cache_key, task, job_id, profile_version, provider, response, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (key, task, job_id, profile_version, provider.name, json.dumps(result), db.now()),
        )
    return result
