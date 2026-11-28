"""Abstract base class and shared helpers for AI chat providers."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

from core.logger import get_logger

_logger = get_logger("ai.provider")


def cancellable_sleep(seconds: float, cancel_event: Optional[threading.Event]) -> bool:
    """Sleep up to *seconds*, returning True early if *cancel_event* is set."""
    if cancel_event is None:
        time.sleep(seconds)
        return False
    return cancel_event.wait(timeout=seconds)


class AIProvider(ABC):
    """Interface that all AI providers must implement."""

    @abstractmethod
    def chat(self, messages: List[Dict[str, str]],
             temperature: float = 0.7,
             max_tokens: int = 4096, **kwargs) -> str:
        """Send messages and return a complete response (blocking)."""
        ...

    @abstractmethod
    def chat_stream(self, messages: List[Dict[str, str]],
                    temperature: float = 0.7,
                    max_tokens: int = 4096, **kwargs):
        """Yield response chunks as they arrive (generator)."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the provider is configured and reachable."""
        ...

    @abstractmethod
    def model_name(self) -> str:
        """Return the display name of the current model."""
        ...


class OpenAICompatibleProvider(AIProvider):
    """Shared implementation for OpenAI-compatible Chat Completions APIs.

    Supports blocking chat, streaming chat, tool calling (`chat_with_tools` and
    streaming `tool_calls`), 429 backoff retries, and cooperative cancellation.
    """

    MAX_RETRIES = 3
    RETRY_BASE_DELAY = 2.0  # seconds
    REQUEST_TIMEOUT = 120

    def __init__(self, api_key: str = "", model: str = "", base_url: str = ""):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _extra_body(self) -> Dict[str, Any]:
        return {}

    def _request(self, endpoint: str, body: dict) -> dict:
        url = f"{self.base_url}{endpoint}"
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def chat(self, messages: List[Dict[str, Any]],
             temperature: float = 0.7,
             max_tokens: int = 4096,
             tools: Optional[List[Dict]] = None,
             cancel_event: Optional[threading.Event] = None,
             **kwargs) -> str:
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        body.update(self._extra_body())
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return "[Cancelled]"
            try:
                data = self._request("/chat/completions", body)
                msg = data["choices"][0].get("message", {})
                if msg.get("tool_calls"):
                    return json.dumps({
                        "tool_calls": msg["tool_calls"],
                        "content": msg.get("content", ""),
                    })
                return msg.get("content", "") or ""
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < self.MAX_RETRIES - 1:
                    delay = self.RETRY_BASE_DELAY * (2 ** attempt)
                    _logger.warning(f"Rate limited (429), retrying in {delay:.0f}s (attempt {attempt + 1}/{self.MAX_RETRIES})")
                    if cancellable_sleep(delay, cancel_event):
                        return "[Cancelled]"
                    continue
                _logger.error("Chat error", error=str(e))
                return f"[Error] {e}"
            except Exception as e:
                _logger.error("Chat error", error=str(e))
                return f"[Error] {e}"
        return "[Error] Max retries exceeded"

    def chat_with_tools(self, messages: List[Dict[str, Any]],
                        tools: List[Dict],
                        temperature: float = 0.7,
                        max_tokens: int = 4096,
                        cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        """Non-streaming chat returning structured response with optional tool_calls."""
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            "tools": tools,
            "tool_choice": "auto",
        }
        body.update(self._extra_body())

        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return {"content": "[Cancelled]", "tool_calls": None, "finish_reason": "cancelled"}
            try:
                data = self._request("/chat/completions", body)
                choice = data["choices"][0]
                msg = choice.get("message", {})
                return {
                    "content": msg.get("content", "") or "",
                    "tool_calls": msg.get("tool_calls"),
                    "finish_reason": choice.get("finish_reason", "stop"),
                }
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < self.MAX_RETRIES - 1:
                    delay = self.RETRY_BASE_DELAY * (2 ** attempt)
                    _logger.warning(f"Rate limited (429), retrying in {delay:.0f}s")
                    if cancellable_sleep(delay, cancel_event):
                        return {"content": "[Cancelled]", "tool_calls": None, "finish_reason": "cancelled"}
                    continue
                return {"content": f"[Error] {e}", "tool_calls": None, "finish_reason": "error"}
            except Exception as e:
                return {"content": f"[Error] {e}", "tool_calls": None, "finish_reason": "error"}
        return {"content": "[Error] Max retries exceeded", "tool_calls": None, "finish_reason": "error"}

    def chat_stream(self, messages: List[Dict[str, Any]],
                    temperature: float = 0.7,
                    max_tokens: int = 4096,
                    tools: Optional[List[Dict]] = None,
                    cancel_event: Optional[threading.Event] = None,
                    **kwargs):
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        body.update(self._extra_body())
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        url = f"{self.base_url}/chat/completions"
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )

        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return
            try:
                with urllib.request.urlopen(req, timeout=self.REQUEST_TIMEOUT) as resp:
                    tool_calls_buffer: Dict[int, Dict[str, Any]] = {}
                    for raw_line in resp:
                        if cancel_event and cancel_event.is_set():
                            return
                        line = raw_line.decode("utf-8").strip()
                        if not line or not line.startswith("data:"):
                            continue
                        payload = line[len("data:"):].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            chunk = json.loads(payload)
                            delta = chunk["choices"][0].get("delta", {})

                            if delta.get("tool_calls"):
                                for tc in delta["tool_calls"]:
                                    idx = tc.get("index", 0)
                                    if idx not in tool_calls_buffer:
                                        tool_calls_buffer[idx] = {
                                            "id": tc.get("id", ""),
                                            "type": "function",
                                            "function": {"name": "", "arguments": ""},
                                        }
                                    buf = tool_calls_buffer[idx]
                                    if tc.get("id"):
                                        buf["id"] = tc["id"]
                                    fn = tc.get("function", {})
                                    if fn.get("name"):
                                        buf["function"]["name"] = fn["name"]
                                    if fn.get("arguments"):
                                        buf["function"]["arguments"] += fn["arguments"]

                            content = delta.get("content", "")
                            if content:
                                yield content
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue

                    if tool_calls_buffer and not (cancel_event and cancel_event.is_set()):
                        tc_list = [tool_calls_buffer[i] for i in sorted(tool_calls_buffer.keys())]
                        yield f"\n__TOOL_CALLS__{json.dumps(tc_list)}"
                return
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < self.MAX_RETRIES - 1:
                    delay = self.RETRY_BASE_DELAY * (2 ** attempt)
                    _logger.warning(f"Rate limited (429), retrying in {delay:.0f}s (attempt {attempt + 1}/{self.MAX_RETRIES})")
                    if cancellable_sleep(delay, cancel_event):
                        return
                    continue
                _logger.error("Stream error", error=str(e))
                yield f"\n[Error] {e}"
                return
            except Exception as e:
                _logger.error("Stream error", error=str(e))
                yield f"\n[Error] {e}"
                return

    def is_available(self) -> bool:
        return bool(self.api_key)

    def model_name(self) -> str:
        return self.model
