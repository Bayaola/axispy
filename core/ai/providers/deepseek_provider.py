"""DeepSeek provider via OpenRouter (free tier available)."""
from __future__ import annotations

from core.ai.providers.base import OpenAICompatibleProvider


class DeepSeekProvider(OpenAICompatibleProvider):
    """Provider that talks to DeepSeek models via OpenRouter."""

    DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"

    def __init__(self, api_key: str = "", model: str = "deepseek/deepseek-chat:free",
                 base_url: str = ""):
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url or self.DEFAULT_BASE_URL,
        )
