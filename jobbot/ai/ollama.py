"""Ollama - free models running on your own computer (https://ollama.com)."""
from .base import JSON_INSTRUCTION, AIError, AIProvider, post_json


class OllamaProvider(AIProvider):
    name = "ollama"

    def generate(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        base = (self.settings.get("base_url") or "http://localhost:11434").rstrip("/")
        model = self.model or "qwen2.5:7b"
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt + ("\n\n" + JSON_INSTRUCTION if json_mode else "")})

        payload = {"model": model, "messages": messages, "stream": False, "options": {"temperature": 0.2}}
        if json_mode:
            payload["format"] = "json"  # Ollama forces valid JSON output
        data = post_json(f"{base}/api/chat", payload, {}, self.timeout, "Ollama")
        if "error" in data:
            raise AIError(f"Ollama: {data['error']} (did you run `ollama pull {model}`?)")
        return data.get("message", {}).get("content", "")
