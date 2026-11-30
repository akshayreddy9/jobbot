"""Getting reliable JSON out of AI models (including small local ones).

1. Ask for JSON.
2. Parse it, tolerating ```json fences or chatter around the object.
3. Check it against a schema (a pydantic model).
4. If any of that fails, ask ONCE more with the error, then give up with a clear message.
"""
import json
import logging
from typing import Any

from pydantic import BaseModel, ValidationError

from .base import AIError, AIProvider

log = logging.getLogger(__name__)


def extract_json(text: str) -> Any:
    """Find and parse the first JSON object/array in the text. Raises ValueError if none."""
    text = (text or "").strip()
    if not text:
        raise ValueError("the reply was empty")
    try:
        return json.loads(text)
    except ValueError:
        pass
    # Skip anything before the first { or [ (e.g. "Sure! Here it is: ```json")
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                value, _end = decoder.raw_decode(text, i)
                return value
            except ValueError:
                continue
    raise ValueError("no valid JSON object was found in the reply")


def parse_and_validate(text: str, schema: type[BaseModel] | None = None) -> Any:
    data = extract_json(text)
    if schema is None:
        return data
    return schema.model_validate(data).model_dump()


def _describe(err: Exception) -> str:
    if isinstance(err, ValidationError):
        problems = [f"{'.'.join(str(p) for p in e['loc']) or 'root'}: {e['msg']}" for e in err.errors()[:8]]
        return "; ".join(problems)
    return str(err)


def generate_json(provider: AIProvider, prompt: str, system: str = "",
                  schema: type[BaseModel] | None = None) -> Any:
    """Ask the provider for JSON and return it parsed (and validated, if a schema is given)."""
    reply = provider.generate(prompt, system, json_mode=True)
    try:
        return parse_and_validate(reply, schema)
    except (ValueError, ValidationError) as first_error:
        log.info("AI reply was invalid (%s); asking it to fix it", _describe(first_error))
        fix_prompt = (
            f"{prompt}\n\n"
            f"Your previous reply was invalid JSON for this task.\n"
            f"Problem: {_describe(first_error)}\n"
            f"Previous reply:\n{reply[:4000]}\n\n"
            f"Invalid JSON, fix it. Return ONLY the corrected JSON object."
        )
        reply2 = provider.generate(fix_prompt, system, json_mode=True)
        try:
            return parse_and_validate(reply2, schema)
        except (ValueError, ValidationError) as second_error:
            log.warning("AI reply still invalid after retry: %s | reply: %s", _describe(second_error), reply2[:1000])
            raise AIError(
                "The AI returned an answer in the wrong format twice. Try again, or switch to a bigger model in Settings."
            ) from second_error
