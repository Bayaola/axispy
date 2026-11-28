"""NVIDIA API provider (Gemma 4, Llama, etc. via NVIDIA NIM/integrate API)."""
from __future__ import annotations

from typing import Any, Dict

from core.ai.providers.base import OpenAICompatibleProvider


class NvidiaProvider(OpenAICompatibleProvider):
    """Provider that talks to the NVIDIA NIM/integrate API."""

    DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"

    def __init__(self, api_key: str = "",
                 model: str = "google/gemma-4-31b-it",
                 base_url: str = ""):
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url or self.DEFAULT_BASE_URL,
        )

    def _headers(self) -> Dict[str, str]:
        headers = super()._headers()
        headers["Accept"] = "text/event-stream"
        return headers

    def _extra_body(self) -> Dict[str, Any]:
        if "gemma-4" in self.model:
            return {"chat_template_kwargs": {"enable_thinking": True}}
        return {}
