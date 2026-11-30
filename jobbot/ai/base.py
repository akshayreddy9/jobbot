"""The one interface every AI provider implements, plus shared error handling and usage tracking."""
import functools
import logging
import os
import time
from datetime import date

import httpx

log = logging.getLogger(__name__)


class AIError(Exception):
    """An AI problem with a message that is safe to show in the dashboard."""


class AIUsageLimitError(AIError):
    """The provider says we've hit a usage / rate limit. Try again later."""


def _record_usage(provider: "AIProvider", prompt: str, system: str, reply: str, seconds: float, ok: bool) -> None:
    """Write one row to the ai_usage table. Never lets a logging problem break the AI call."""
    if os.environ.get("JOBBOT_TESTING") == "1":
        return                                # unit tests must not touch the user's real database
    try:
        from .. import db                     # imported here to avoid a circular import
        u = provider.last_usage or {}
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO ai_usage(day, provider, model, ok, seconds, chars_in, chars_out, tokens_in, tokens_out, "
                "cost_usd, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (date.today().isoformat(), provider.name, provider.model, int(ok), round(seconds, 2),
                 len(prompt or "") + len(system or ""), len(reply or ""), u.get("tokens_in"), u.get("tokens_out"),
                 u.get("cost_usd"), db.now()))
    except Exception as e:                    # e.g. the database isn't set up (unit tests)
        log.debug("AI usage not recorded: %s", e)


def _tracked(generate):
    """Wrap a provider's generate() so every call is counted in the ai_usage table."""
    @functools.wraps(generate)
    def wrapper(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        self.last_usage = None
        started = time.time()
        try:
            reply = generate(self, prompt, system, json_mode)
        except Exception:
            _record_usage(self, prompt, system, "", time.time() - started, ok=False)
            raise
        _record_usage(self, prompt, system, reply, time.time() - started, ok=True)
        return reply
    return wrapper


class AIProvider:
    """Base class. Each provider only needs to implement generate().
    Usage is counted automatically. A provider that knows its token counts or cost can put them in
    self.last_usage = {"tokens_in": .., "tokens_out": .., "cost_usd": ..} during generate()."""

    name = "base"
    track_usage = True

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.track_usage and "generate" in cls.__dict__:
            cls.generate = _tracked(cls.__dict__["generate"])

    def __init__(self, settings: dict, timeout: float = 180):
        self.settings = settings or {}
        self.timeout = timeout
        self.last_usage: dict | None = None

    @property
    def model(self) -> str:
        return str(self.settings.get("model") or "")

    def generate(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        """Send one prompt, return the model's text reply."""
        raise NotImplementedError


JSON_INSTRUCTION = "Reply with ONLY one valid JSON object. No markdown fences, no explanation."


def post_json(url: str, payload: dict, headers: dict, timeout: float, who: str) -> dict:
    """POST JSON and return the JSON reply, turning network/HTTP problems into friendly AIErrors."""
    try:
        resp = httpx.post(url, json=payload, headers=headers, timeout=timeout)
    except httpx.ConnectError as e:
        raise AIError(f"Could not connect to {who} at {url}. Is it running / are you online?") from e
    except httpx.TimeoutException as e:
        raise AIError(f"{who} did not answer within {int(timeout)} seconds.") from e
    except httpx.HTTPError as e:
        raise AIError(f"Network problem talking to {who}: {e}") from e

    if resp.status_code == 429:
        raise AIUsageLimitError(f"{who} usage limit reached, try later.")
    if resp.status_code in (401, 403):
        raise AIError(f"{who} rejected the API key. Check it in Settings.")
    if resp.status_code == 404:
        raise AIError(f"{who} returned 'not found' - check the model name and URL in Settings. ({_short(resp.text)})")
    if resp.status_code >= 400:
        raise AIError(f"{who} returned an error ({resp.status_code}): {_short(resp.text)}")
    try:
        return resp.json()
    except ValueError as e:
        raise AIError(f"{who} sent a reply that is not JSON: {_short(resp.text)}") from e


def _short(text: str, limit: int = 300) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "..."
