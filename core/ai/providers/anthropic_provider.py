"""Anthropic API provider (Claude) with tool-calling and cancellation support."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from core.ai.providers.base import AIProvider, cancellable_sleep
from core.logger import get_logger

_logger = get_logger("ai.anthropic")


class AnthropicProvider(AIProvider):
    """Provider that talks to the Anthropic Claude API."""

    MAX_RETRIES = 3
    RETRY_BASE_DELAY = 2.0  # seconds

    def __init__(self, api_key: str = "", model: str = "claude-3-5-sonnet-latest",
                 base_url: str = "https://api.anthropic.com/v1"):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")

    # ------------------------------------------------------------------
    # Message & tool conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _convert_tools(tools: Optional[List[Dict]]) -> Optional[List[Dict]]:
        if not tools:
            return None
        converted = []
        for t in tools:
            fn = t.get("function", {})
            converted.append({
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            })
        return converted

    def _convert_messages(self, messages: List[Dict[str, Any]]) -> tuple[List[Dict], str]:
        """Convert standard messages to Anthropic's format and extract system prompt."""
        anthropic_messages: List[Dict[str, Any]] = []
        system_prompt = ""

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "") or ""

            if role == "system":
                system_prompt += content + "\n\n"
            elif role == "assistant":
                tool_calls = msg.get("tool_calls")
                if tool_calls:
                    blocks: List[Dict[str, Any]] = []
                    if content:
                        blocks.append({"type": "text", "text": content})
                    for tc in tool_calls:
                        fn = tc.get("function", {})
                        try:
                            args = json.loads(fn.get("arguments", "{}") or "{}")
                        except json.JSONDecodeError:
                            args = {}
                        blocks.append({
                            "type": "tool_use",
                            "id": tc.get("id", ""),
                            "name": fn.get("name", ""),
                            "input": args,
                        })
                    anthropic_messages.append({"role": "assistant", "content": blocks})
                else:
                    anthropic_messages.append({"role": "assistant", "content": content})
            elif role == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": msg.get("tool_call_id", ""),
                    "content": content,
                }
                if (
                    anthropic_messages
                    and anthropic_messages[-1]["role"] == "user"
                    and isinstance(anthropic_messages[-1]["content"], list)
                ):
                    anthropic_messages[-1]["content"].append(block)
                else:
                    anthropic_messages.append({"role": "user", "content": [block]})
            else:
                anthropic_messages.append({"role": role, "content": content})

        return anthropic_messages, system_prompt.strip()

    def _headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

    # ------------------------------------------------------------------
    # AIProvider interface
    # ------------------------------------------------------------------

    def chat(self, messages: List[Dict[str, Any]],
             temperature: float = 0.7,
             max_tokens: int = 4096,
             cancel_event: Optional[threading.Event] = None,
             **kwargs) -> str:
        anth_messages, system_prompt = self._convert_messages(messages)
        body: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": anth_messages,
        }
        if system_prompt:
            body["system"] = system_prompt

        url = f"{self.base_url}/messages"
        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return "[Cancelled]"
            try:
                req = urllib.request.Request(
                    url, data=json.dumps(body).encode("utf-8"),
                    headers=self._headers(), method="POST",
                )
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    content_blocks = data.get("content", [])
                    return "".join(b.get("text", "") for b in content_blocks if b.get("type") == "text")
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < self.MAX_RETRIES - 1:
                    delay = self.RETRY_BASE_DELAY * (2 ** attempt)
                    _logger.warning(f"Rate limited (429), retrying in {delay:.0f}s (attempt {attempt + 1}/{self.MAX_RETRIES})")
                    if cancellable_sleep(delay, cancel_event):
                        return "[Cancelled]"
                    continue
                try:
                    error_data = e.read().decode("utf-8")
                    _logger.error("Anthropic chat error", error=error_data)
                    return f"[Error] {e}: {error_data}"
                except Exception:
                    _logger.error("Anthropic chat error", error=str(e))
                    return f"[Error] {e}"
            except Exception as e:
                _logger.error("Anthropic chat error", error=str(e))
                return f"[Error] {e}"
        return "[Error] Max retries exceeded"

    def chat_with_tools(self, messages: List[Dict[str, Any]],
                        tools: List[Dict],
                        temperature: float = 0.7,
                        max_tokens: int = 4096,
                        cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        anth_messages, system_prompt = self._convert_messages(messages)
        body: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": anth_messages,
        }
        if system_prompt:
            body["system"] = system_prompt
        anth_tools = self._convert_tools(tools)
        if anth_tools:
            body["tools"] = anth_tools

        url = f"{self.base_url}/messages"
        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return {"content": "[Cancelled]", "tool_calls": None, "finish_reason": "cancelled"}
            try:
                req = urllib.request.Request(
                    url, data=json.dumps(body).encode("utf-8"),
                    headers=self._headers(), method="POST",
                )
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    text_parts = []
                    tool_calls = []
                    for block in data.get("content", []):
                        btype = block.get("type")
                        if btype == "text":
                            text_parts.append(block.get("text", ""))
                        elif btype == "tool_use":
                            tool_calls.append({
                                "id": block.get("id", ""),
                                "type": "function",
                                "function": {
                                    "name": block.get("name", ""),
                                    "arguments": json.dumps(block.get("input", {})),
                                },
                            })
                    return {
                        "content": "".join(text_parts),
                        "tool_calls": tool_calls or None,
                        "finish_reason": data.get("stop_reason", "stop"),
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
        anth_messages, system_prompt = self._convert_messages(messages)
        body: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": anth_messages,
            "stream": True,
        }
        if system_prompt:
            body["system"] = system_prompt
        anth_tools = self._convert_tools(tools)
        if anth_tools:
            body["tools"] = anth_tools

        url = f"{self.base_url}/messages"
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"),
            headers=self._headers(), method="POST",
        )

        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    tool_calls_buffer: Dict[int, Dict[str, Any]] = {}
                    for raw_line in resp:
                        if cancel_event and cancel_event.is_set():
                            return
                        line = raw_line.decode("utf-8").strip()
                        if not line or not line.startswith("data: "):
                            continue
                        payload = line[len("data: "):].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            chunk = json.loads(payload)
                            chunk_type = chunk.get("type", "")

                            if chunk_type == "content_block_start":
                                idx = chunk.get("index", 0)
                                cb = chunk.get("content_block", {})
                                if cb.get("type") == "tool_use":
                                    tool_calls_buffer[idx] = {
                                        "id": cb.get("id", ""),
                                        "type": "function",
                                        "function": {
                                            "name": cb.get("name", ""),
                                            "arguments": "",
                                        },
                                    }
                            elif chunk_type == "content_block_delta":
                                idx = chunk.get("index", 0)
                                delta = chunk.get("delta", {})
                                dtype = delta.get("type")
                                if dtype == "text_delta":
                                    text_chunk = delta.get("text", "")
                                    if text_chunk:
                                        yield text_chunk
                                elif dtype == "input_json_delta" and idx in tool_calls_buffer:
                                    tool_calls_buffer[idx]["function"]["arguments"] += delta.get("partial_json", "")
                            elif chunk_type in ("message_stop", "error"):
                                if chunk_type == "error":
                                    err = chunk.get("error", {})
                                    yield f"\n[Error] {err.get('message', 'Unknown API Error')}"
                                break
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
                try:
                    error_data = e.read().decode("utf-8")
                    _logger.error("Anthropic stream error", error=error_data)
                    yield f"\n[Error] {e}: {error_data}"
                except Exception:
                    _logger.error("Anthropic stream error", error=str(e))
                    yield f"\n[Error] {e}"
                return
            except Exception as e:
                _logger.error("Anthropic stream error", error=str(e))
                yield f"\n[Error] {e}"
                return

    def is_available(self) -> bool:
        return bool(self.api_key)

    def model_name(self) -> str:
        return self.model
