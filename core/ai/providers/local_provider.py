"""Local LLM provider (Ollama, LM Studio, or any OpenAI-compatible local server)."""
from __future__ import annotations

import urllib.request

from core.ai.providers.base import OpenAICompatibleProvider


class LocalLLMProvider(OpenAICompatibleProvider):
    """Provider for local LLM servers that expose an OpenAI-compatible API.

    Works with Ollama, LM Studio, or any OpenAI-compatible local server.
    """

    REQUEST_TIMEOUT = 300

    def __init__(self, model: str = "llama3",
                 base_url: str = "http://localhost:11434/v1"):
        super().__init__(api_key="", model=model, base_url=base_url)

    def is_available(self) -> bool:
        try:
            url = f"{self.base_url}/models"
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=3):
                return True
        except Exception:
            return False

    def model_name(self) -> str:
        return f"{self.model} (local)"
