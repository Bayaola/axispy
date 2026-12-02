"""Image generation providers: Pollinations (free tier + optional key) and OpenAI Images API."""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from core.ai.media_providers.base import ImageProvider
from core.logger import get_logger

_logger = get_logger("ai.media.image")

REQUEST_TIMEOUT = 180

# Pollinations classic anonymous endpoint: ~1 req / 45s per IP, 768x768 max area
_POLLINATIONS_CLASSIC_URL = "https://image.pollinations.ai/prompt"
# Authenticated endpoint (free key from https://enter.pollinations.ai/keys)
_POLLINATIONS_GEN_URL = "https://gen.pollinations.ai/image"


def _http_error_message(e: urllib.error.HTTPError, service: str) -> str:
    """Build a user-friendly error from an HTTPError, honoring Retry-After."""
    retry_after = e.headers.get("Retry-After") if e.headers else None
    body = ""
    try:
        body = e.read().decode("utf-8", errors="replace")[:300]
    except Exception:
        pass
    detail = ""
    try:
        payload = json.loads(body)
        detail = (payload.get("error") or {}).get("message") or payload.get("error") or ""
    except Exception:
        detail = body.strip()
    suffix = f" Server says: {detail}" if detail else ""
    if retry_after:
        suffix += f" (retry after {retry_after}s)"
    return f"{service} error {e.code}: {e.reason}.{suffix}"


class PollinationsImageProvider(ImageProvider):
    """Image generation via pollinations.ai.

    Without a key uses the free classic endpoint (heavily rate-limited:
    ~1 image per 45s per IP). With an ``sk_...`` key from
    https://enter.pollinations.ai/keys it uses gen.pollinations.ai for
    higher limits.
    """

    name = "pollinations"

    def __init__(self, model: str = "flux", api_key: str = ""):
        self.model = model or "flux"
        self.api_key = api_key or ""

    def _clamp_size(self, width: int, height: int) -> tuple:
        width = max(64, min(2048, int(width)))
        height = max(64, min(2048, int(height)))
        if not self.api_key:
            # Classic endpoint caps total area at ~768x768
            area = width * height
            max_area = 768 * 768
            if area > max_area:
                scale = (max_area / area) ** 0.5
                width = max(64, int(width * scale))
                height = max(64, int(height * scale))
        return width, height

    def _seed(self, prompt: str, seed: Optional[int]) -> int:
        if seed is not None:
            return int(seed)
        import hashlib
        return int(hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8], 16) % (2**31)

    def generate(self, prompt: str, width: int = 64, height: int = 64,
                 negative_prompt: str = "", seed: int = None) -> bytes:
        width, height = self._clamp_size(width, height)
        seed_val = self._seed(prompt, seed)

        if self.api_key:
            url = (
                f"{_POLLINATIONS_GEN_URL}/{urllib.parse.quote(prompt.strip())}"
                f"?width={width}&height={height}&seed={seed_val}"
                f"&model={urllib.parse.quote(self.model)}"
            )
            headers = {
                "User-Agent": "AxisPy-Engine/1.0",
                "Authorization": f"Bearer {self.api_key}",
            }
        else:
            url = (
                f"{_POLLINATIONS_CLASSIC_URL}/{urllib.parse.quote(prompt.strip())}"
                f"?width={width}&height={height}&seed={seed_val}"
                f"&nologo=true&model={urllib.parse.quote(self.model)}"
            )
            headers = {"User-Agent": "AxisPy-Engine/1.0"}

        # Retry transient errors (queue full / overloaded); 402 is a hard rate-limit
        last_error = None
        for attempt in range(3):
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                    data = resp.read()
                if not data:
                    raise RuntimeError("Pollinations returned an empty image")
                return data
            except urllib.error.HTTPError as e:
                last_error = e
                if e.code == 402:
                    raise RuntimeError(
                        "Pollinations free tier rate limit reached "
                        "(~1 image per 45s per IP). Wait a minute and retry, "
                        "or add a free Pollinations API key (enter.pollinations.ai) "
                        "in Engine Settings > AI > AI Asset Generation, "
                        "or switch the image provider to openai_images."
                    ) from e
                if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                    retry_after = None
                    try:
                        retry_after = float(e.headers.get("Retry-After", ""))
                    except (TypeError, ValueError):
                        pass
                    delay = retry_after if retry_after else (5.0 * (attempt + 1))
                    _logger.warning(
                        "Pollinations transient error, retrying",
                        code=e.code, attempt=attempt + 1, delay=delay,
                    )
                    time.sleep(min(delay, 60.0))
                    continue
                raise RuntimeError(_http_error_message(e, "Pollinations")) from e
            except urllib.error.URLError as e:
                raise RuntimeError(f"Pollinations connection error: {e.reason}") from e
        raise RuntimeError(f"Pollinations failed after retries: {last_error}")

    def is_available(self) -> bool:
        return True

    def describe(self) -> str:
        return f"pollinations ({self.model}{', keyed' if self.api_key else ', free tier'})"


class OpenAIImageProvider(ImageProvider):
    """Image generation via OpenAI-compatible /images/generations endpoint."""

    name = "openai_images"

    # Allowed output sizes per model family
    _GPT_IMAGE_SIZES = ("1024x1024", "1536x1024", "1024x1536")
    _DALL_E_SIZES = ("1024x1024", "1792x1024", "1024x1792")

    def __init__(self, api_key: str = "", model: str = "gpt-image-1",
                 base_url: str = "https://api.openai.com/v1"):
        self.api_key = api_key
        self.model = model or "gpt-image-1"
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _pick_size(self, width: int, height: int) -> str:
        candidates = self._DALL_E_SIZES if self.model.startswith("dall-e") else self._GPT_IMAGE_SIZES
        aspect = width / max(1, height)
        best, best_diff = candidates[0], float("inf")
        for size in candidates:
            w, h = (int(v) for v in size.split("x"))
            diff = abs((w / h) - aspect)
            if diff < best_diff:
                best, best_diff = size, diff
        return best

    def generate(self, prompt: str, width: int = 64, height: int = 64,
                 negative_prompt: str = "", seed: int = None) -> bytes:
        body = {
            "model": self.model,
            "prompt": prompt,
            "size": self._pick_size(width, height),
            "n": 1,
        }
        if negative_prompt:
            body["negative_prompt"] = negative_prompt

        url = f"{self.base_url}/images/generations"
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(_http_error_message(e, "Image API")) from e

        item = (data.get("data") or [{}])[0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            try:
                with urllib.request.urlopen(item["url"], timeout=REQUEST_TIMEOUT) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                raise RuntimeError(_http_error_message(e, "Image download")) from e
        raise RuntimeError(f"Image API returned no image data: {data}")

    def is_available(self) -> bool:
        return bool(self.api_key)

    def describe(self) -> str:
        return f"openai images ({self.model})"
