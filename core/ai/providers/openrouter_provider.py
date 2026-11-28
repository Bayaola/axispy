"""OpenRouter provider — unified access to 300+ models with tool calling and model discovery."""
from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, List

from core.ai.providers.base import OpenAICompatibleProvider
from core.logger import get_logger

_logger = get_logger("ai.openrouter")


class OpenRouterProvider(OpenAICompatibleProvider):
    """Provider that talks to OpenRouter's OpenAI-compatible API.

    Supports any model available on OpenRouter (DeepSeek, Claude, GPT,
    Gemini, Llama, Mistral, etc.), including tool/function calling
    and the special ``openrouter/auto`` model selector.
    """

    DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"

    def __init__(self, api_key: str = "",
                 model: str = "deepseek/deepseek-chat:free",
                 base_url: str = ""):
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url or self.DEFAULT_BASE_URL,
        )

    def _headers(self) -> Dict[str, str]:
        headers = super()._headers()
        headers["HTTP-Referer"] = "https://axispy-engine.dev"
        headers["X-Title"] = "AxisPy Game Engine"
        return headers

    # ------------------------------------------------------------------
    # Model discovery
    # ------------------------------------------------------------------

    def fetch_models(self) -> List[Dict[str, Any]]:
        """Fetch available models from OpenRouter API."""
        url = f"{self.base_url}/models"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("data", [])
        except Exception as e:
            _logger.error("Failed to fetch models", error=str(e))
            return []

    def fetch_free_models(self) -> List[Dict[str, Any]]:
        """Fetch only free models from OpenRouter."""
        models = self.fetch_models()
        free = []
        for m in models:
            pricing = m.get("pricing", {})
            prompt_price = float(pricing.get("prompt", "1"))
            completion_price = float(pricing.get("completion", "1"))
            if prompt_price == 0 and completion_price == 0:
                free.append(m)
        return free
