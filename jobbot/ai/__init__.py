"""Pluggable AI layer.

Usage anywhere in JobBot:
    from jobbot import ai
    text = ai.generate("Summarise this", system="Be brief", json_mode=False)

The provider is chosen by `ai.provider` in config.yaml.
"""
from ..config import load_config
from .base import AIError, AIProvider, AIUsageLimitError
from .claude_code import ClaudeCodeProvider
from .demo import DemoProvider
from .gemini import GeminiProvider
from .ollama import OllamaProvider
from .openai_compat import GroqProvider, LMStudioProvider, OpenAICompatProvider

PROVIDERS: dict[str, type[AIProvider]] = {
    "claude_code": ClaudeCodeProvider,
    "ollama": OllamaProvider,
    "lmstudio": LMStudioProvider,
    "openai_compatible": OpenAICompatProvider,
    "gemini": GeminiProvider,
    "groq": GroqProvider,
    "demo": DemoProvider,
}


def get_provider(cfg: dict | None = None) -> AIProvider:
    ai_cfg = (cfg or load_config()).get("ai", {})
    name = ai_cfg.get("provider", "claude_code")
    cls = PROVIDERS.get(name)
    if cls is None:
        raise AIError(f"Unknown AI provider '{name}'. Choose one of: {', '.join(PROVIDERS)}")
    return cls(ai_cfg.get(name) or {}, timeout=float(ai_cfg.get("timeout_seconds") or 180))


def generate(prompt: str, system: str = "", json_mode: bool = False) -> str:
    """The one function the rest of the app calls."""
    return get_provider().generate(prompt, system, json_mode)


__all__ = ["AIError", "AIUsageLimitError", "AIProvider", "PROVIDERS", "get_provider", "generate"]
