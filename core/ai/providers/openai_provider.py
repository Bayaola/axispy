"""OpenAI-compatible API provider (works with OpenAI, Azure, and compatible endpoints)."""
from __future__ import annotations

from core.ai.providers.base import OpenAICompatibleProvider


class OpenAIProvider(OpenAICompatibleProvider):
    """Provider that talks to the OpenAI Chat Completions API.

    Also works with any OpenAI-compatible endpoint (e.g. Azure, Together,
    Groq, local vLLM) by changing *base_url*.
    """

    def __init__(self, api_key: str = "", model: str = "gpt-4o-mini",
                 base_url: str = "https://api.openai.com/v1"):
        super().__init__(api_key=api_key, model=model, base_url=base_url)
