"""Google Gemini with the user's free API key (https://aistudio.google.com/apikey)."""
from .base import JSON_INSTRUCTION, AIError, AIProvider, post_json

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiProvider(AIProvider):
    name = "gemini"

    def generate(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        key = self.settings.get("api_key") or ""
        if not key:
            raise AIError("No Gemini API key set. Get a free one at aistudio.google.com/apikey and add it in Settings.")
        model = self.model or "gemini-2.5-flash"

        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt + ("\n\n" + JSON_INSTRUCTION if json_mode else "")}]}],
            "generationConfig": {"temperature": 0.2},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"

        # The key goes in a header (not the URL) so it never ends up in logs
        data = post_json(API_URL.format(model=model), payload, {"x-goog-api-key": key}, self.timeout, "Gemini")
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError, TypeError) as e:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise AIError(f"Gemini gave no answer{f' (blocked: {reason})' if reason else ''}.") from e
