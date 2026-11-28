"""Gemini API provider with tool-calling and cancellation support."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from core.ai.providers.base import AIProvider, cancellable_sleep
from core.logger import get_logger

_logger = get_logger("ai.gemini")


class GoogleProvider(AIProvider):
    """Provider that talks to the Google Gemini API."""

    MAX_RETRIES = 3
    RETRY_BASE_DELAY = 2.0  # seconds

    def __init__(self, api_key: str = "", model: str = "gemini-2.5-flash",
                 base_url: str = "https://generativelanguage.googleapis.com/v1beta"):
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
        declarations = []
        for t in tools:
            fn = t.get("function", {})
            declarations.append({
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            })
        return [{"functionDeclarations": declarations}]

    def _convert_messages(self, messages: List[Dict[str, Any]]) -> dict:
        contents: List[Dict[str, Any]] = []
        system_instruction = None
        tc_id_to_name: Dict[str, str] = {}

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "") or ""

            if role == "system":
                system_instruction = {"parts": [{"text": content}]}
            elif role == "assistant":
                parts: List[Dict[str, Any]] = []
                if content:
                    parts.append({"text": content})
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    fn_name = fn.get("name", "")
                    tc_id = tc.get("id", "")
                    if tc_id and fn_name:
                        tc_id_to_name[tc_id] = fn_name
                    try:
                        args = json.loads(fn.get("arguments", "{}") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    parts.append({"functionCall": {"name": fn_name, "args": args}})
                if not parts:
                    parts.append({"text": ""})
                contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                tc_id = msg.get("tool_call_id", "")
                fn_name = msg.get("name") or tc_id_to_name.get(tc_id, "tool")
                part = {
                    "functionResponse": {
                        "name": fn_name,
                        "response": {"result": content},
                    }
                }
                if contents and contents[-1]["role"] == "user":
                    contents[-1]["parts"].append(part)
                else:
                    contents.append({"role": "user", "parts": [part]})
            else:
                if contents and contents[-1]["role"] == "user":
                    contents[-1]["parts"].append({"text": content})
                else:
                    contents.append({"role": "user", "parts": [{"text": content}]})

        body: Dict[str, Any] = {"contents": contents}
        if system_instruction:
            body["system_instruction"] = system_instruction
        return body

    # ------------------------------------------------------------------
    # AIProvider interface
    # ------------------------------------------------------------------

    def chat(self, messages: List[Dict[str, Any]],
             temperature: float = 0.7,
             max_tokens: int = 4096,
             cancel_event: Optional[threading.Event] = None,
             **kwargs) -> str:
        body = self._convert_messages(messages)
        body["generationConfig"] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"

        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return "[Cancelled]"
            try:
                req = urllib.request.Request(
                    url, data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        return "".join(p.get("text", "") for p in parts if "text" in p)
                    return ""
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < self.MAX_RETRIES - 1:
                    delay = self.RETRY_BASE_DELAY * (2 ** attempt)
                    _logger.warning(f"Rate limited (429), retrying in {delay:.0f}s (attempt {attempt + 1}/{self.MAX_RETRIES})")
                    if cancellable_sleep(delay, cancel_event):
                        return "[Cancelled]"
                    continue
                try:
                    error_data = e.read().decode("utf-8")
                    _logger.error("Gemini chat error", error=error_data)
                    return f"[Error] {e}: {error_data}"
                except Exception:
                    _logger.error("Gemini chat error", error=str(e))
                    return f"[Error] {e}"
            except Exception as e:
                _logger.error("Gemini chat error", error=str(e))
                return f"[Error] {e}"
        return "[Error] Max retries exceeded"

    def chat_with_tools(self, messages: List[Dict[str, Any]],
                        tools: List[Dict],
                        temperature: float = 0.7,
                        max_tokens: int = 4096,
                        cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        body = self._convert_messages(messages)
        body["generationConfig"] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        gemini_tools = self._convert_tools(tools)
        if gemini_tools:
            body["tools"] = gemini_tools

        url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"
        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return {"content": "[Cancelled]", "tool_calls": None, "finish_reason": "cancelled"}
            try:
                req = urllib.request.Request(
                    url, data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    candidates = data.get("candidates", [])
                    if not candidates:
                        return {"content": "", "tool_calls": None, "finish_reason": "stop"}
                    parts = candidates[0].get("content", {}).get("parts", [])
                    text_parts = []
                    tool_calls = []
                    for idx, part in enumerate(parts):
                        if "text" in part:
                            text_parts.append(part["text"])
                        elif "functionCall" in part:
                            fc = part["functionCall"]
                            tool_calls.append({
                                "id": f"call_{idx}_{fc.get('name', '')}",
                                "type": "function",
                                "function": {
                                    "name": fc.get("name", ""),
                                    "arguments": json.dumps(fc.get("args", {})),
                                },
                            })
                    return {
                        "content": "".join(text_parts),
                        "tool_calls": tool_calls or None,
                        "finish_reason": "tool_calls" if tool_calls else "stop",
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
        body = self._convert_messages(messages)
        body["generationConfig"] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        gemini_tools = self._convert_tools(tools)
        if gemini_tools:
            body["tools"] = gemini_tools

        url = f"{self.base_url}/models/{self.model}:streamGenerateContent?alt=sse&key={self.api_key}"
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )

        for attempt in range(self.MAX_RETRIES):
            if cancel_event and cancel_event.is_set():
                return
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    collected_calls: List[Dict[str, Any]] = []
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
                            candidates = chunk.get("candidates", [])
                            if not candidates:
                                continue
                            parts = candidates[0].get("content", {}).get("parts", [])
                            for part in parts:
                                if "text" in part and part["text"]:
                                    yield part["text"]
                                elif "functionCall" in part:
                                    fc = part["functionCall"]
                                    collected_calls.append({
                                        "id": f"call_{len(collected_calls)}_{fc.get('name', '')}",
                                        "type": "function",
                                        "function": {
                                            "name": fc.get("name", ""),
                                            "arguments": json.dumps(fc.get("args", {})),
                                        },
                                    })
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue

                    if collected_calls and not (cancel_event and cancel_event.is_set()):
                        yield f"\n__TOOL_CALLS__{json.dumps(collected_calls)}"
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
                    _logger.error("Gemini stream error", error=error_data)
                    yield f"\n[Error] {e}: {error_data}"
                except Exception:
                    _logger.error("Gemini stream error", error=str(e))
                    yield f"\n[Error] {e}"
                return
            except Exception as e:
                _logger.error("Gemini stream error", error=str(e))
                yield f"\n[Error] {e}"
                return

    def is_available(self) -> bool:
        return bool(self.api_key)

    def model_name(self) -> str:
        return self.model
