"""Tests for JSON parsing and the 'retry once' behaviour of the AI layer."""
import pytest
from pydantic import BaseModel

from jobbot.ai.base import AIError, AIProvider
from jobbot.ai.json_utils import extract_json, generate_json


class FakeProvider(AIProvider):
    """Returns the given replies in order and records the prompts it received."""
    name = "fake"

    def __init__(self, replies):
        super().__init__({})
        self.replies = list(replies)
        self.prompts = []

    def generate(self, prompt, system="", json_mode=False):
        self.prompts.append(prompt)
        return self.replies.pop(0)


class Answer(BaseModel):
    ok: bool
    message: str


def test_extract_plain_json():
    assert extract_json('{"a": 1}') == {"a": 1}


def test_extract_from_markdown_fence_and_chatter():
    text = 'Sure! Here you go:\n```json\n{"a": [1, 2], "b": "x"}\n```\nHope that helps.'
    assert extract_json(text) == {"a": [1, 2], "b": "x"}


def test_extract_skips_broken_brace_before_real_json():
    assert extract_json('use {curly} style: {"ok": true}') == {"ok": True}


@pytest.mark.parametrize("text", ["", "   ", "no json here", "{broken"])
def test_extract_raises_when_no_json(text):
    with pytest.raises(ValueError):
        extract_json(text)


def test_generate_json_first_try():
    p = FakeProvider(['{"ok": true, "message": "hi"}'])
    assert generate_json(p, "test", schema=Answer) == {"ok": True, "message": "hi"}
    assert len(p.prompts) == 1


def test_generate_json_retries_once_on_bad_json():
    p = FakeProvider(["not json at all", '{"ok": true, "message": "fixed"}'])
    assert generate_json(p, "test", schema=Answer)["message"] == "fixed"
    assert len(p.prompts) == 2
    assert "Invalid JSON, fix it" in p.prompts[1]


def test_generate_json_retries_on_schema_mismatch():
    p = FakeProvider(['{"ok": true}', '{"ok": true, "message": "now complete"}'])
    assert generate_json(p, "test", schema=Answer)["message"] == "now complete"
    assert "message" in p.prompts[1]  # the error tells the model which field was missing


def test_generate_json_gives_up_after_second_failure():
    p = FakeProvider(["bad", "still bad"])
    with pytest.raises(AIError):
        generate_json(p, "test", schema=Answer)
    assert len(p.prompts) == 2
