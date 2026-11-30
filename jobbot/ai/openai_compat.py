"""Any OpenAI-style /v1/chat/completions server: LM Studio, Groq, vLLM, etc."""
from .base import JSON_INSTRUCTION, AIError, AIProvider, post_json


class OpenAICompatProvider(AIProvider):
    name = "openai_compatible"
    label = "The AI server"
    default_base_url = "http://localhost:8000/v1"
    # Only some servers accept response_format=json_object (LM Studio rejects it)
    supports_json_format = False
    needs_key = False

    def generate(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        base = (self.settings.get("base_url") or self.default_base_url).rstrip("/")
        key = self.settings.get("api_key") or ""
        if self.needs_key and not key:
            raise AIError(f"No {self.label} API key set. Add it in Settings.")

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt + ("\n\n" + JSON_INSTRUCTION if json_mode else "")})
        payload = {"messages": messages, "temperature": 0.2}
        if self.model:
            payload["model"] = self.model
        if json_mode and self.supports_json_format:
            payload["response_format"] = {"type": "json_object"}

        headers = {"Authorization": f"Bearer {key}"} if key else {}
        data = post_json(f"{base}/chat/completions", payload, headers, self.timeout, self.label)
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise AIError(f"{self.label} sent an unexpected reply format.") from e


class LMStudioProvider(OpenAICompatProvider):
    name = "lmstudio"
    label = "LM Studio"
    default_base_url = "http://localhost:1234/v1"


class GroqProvider(OpenAICompatProvider):
    name = "groq"
    label = "Groq"
    default_base_url = "https://api.groq.com/openai/v1"
    supports_json_format = True
    needs_key = True
