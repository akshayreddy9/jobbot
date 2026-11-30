"""A fake AI used in --demo mode and tests. Works offline and returns predictable JSON."""
import json

from .base import AIProvider


class DemoProvider(AIProvider):
    name = "demo"

    def generate(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        if "connection test" in prompt.lower():
            reply = {"ok": True, "message": "Demo AI is working (no real AI is used in demo mode)."}
        else:
            reply = {"demo": True, "note": "Demo AI reply"}
        return json.dumps(reply) if json_mode else reply.get("message", reply.get("note", ""))
