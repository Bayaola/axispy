"""AssetGenerator — facade that turns media provider output into project asset files.

Configured from the ``ai`` section of engine settings (engine_config.json). Used
by the AI tool executor so the chat assistant can generate sprites, spritesheets,
SFX and music directly into ``assets/images``, ``assets/sounds`` and ``assets/musics``.
"""
from __future__ import annotations

import io
import json
import os
import re
from typing import Any, Callable, Dict, Optional

from core.ai.media_providers import (
    AudioProvider,
    ElevenLabsAudioProvider,
    ImageProvider,
    OpenAIImageProvider,
    PollinationsImageProvider,
    ProceduralAudioProvider,
)
from core.logger import get_logger

_logger = get_logger("ai.assets")

_IMAGE_DIR = "assets/images"
_SFX_DIR = "assets/sounds"
_MUSIC_DIR = "assets/musics"
_ANIM_DIR = "animations"


def _slugify(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip().lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    return (slug[:max_len].strip("_") or "asset")


class AssetGenerator:
    """Generates image/audio files inside a project using configured providers."""

    def __init__(self, image_provider: Optional[ImageProvider] = None,
                 audio_provider: Optional[AudioProvider] = None,
                 enabled: bool = True):
        self.image_provider = image_provider
        self.audio_provider = audio_provider
        self.enabled = bool(enabled)
        self.project_path = ""
        # Optional hook invoked with the absolute path before each file write
        # (used by AIActionTracker for revert support).
        self.pre_write_hook: Optional[Callable[[str], None]] = None

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    @classmethod
    def from_config(cls, ai_cfg: Optional[Dict[str, Any]],
                    project_path: str = "") -> "AssetGenerator":
        cfg = ai_cfg or {}
        gen = cls(
            image_provider=_build_image_provider(cfg),
            audio_provider=_build_audio_provider(cfg),
            enabled=bool(cfg.get("asset_generation_enabled", False)),
        )
        gen.project_path = project_path or ""
        return gen

    def set_project_path(self, path: str):
        self.project_path = path or ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    _DISABLED_ERROR = (
        "AI asset generation is disabled. The user can enable it in "
        "Engine Settings > AI > AI Asset Generation."
    )

    def generate_image(self, prompt: str, width: int = 64, height: int = 64,
                       negative_prompt: str = "", filename: str = "",
                       seed: Optional[int] = None) -> Dict[str, Any]:
        """Generate a single image into assets/images/."""
        if not self.enabled:
            return {"error": self._DISABLED_ERROR}
        if not self.image_provider or not self.image_provider.is_available():
            return {"error": "No image provider configured. "
                             "Open Engine Settings > AI > AI Asset Generation."}
        if not prompt or not prompt.strip():
            return {"error": "prompt is required."}
        width = _clamp(int(width or 64), 16, 2048)
        height = _clamp(int(height or 64), 16, 2048)

        try:
            raw = self.image_provider.generate(
                prompt.strip(), width, height,
                negative_prompt=negative_prompt or "", seed=seed,
            )
        except Exception as e:
            _logger.error("Image generation failed", error=str(e))
            return {"error": f"Image generation failed: {e}"}

        img = _decode_image(raw)
        if img is None:
            return {"error": "Provider returned data that is not a valid image."}
        if img.size != (width, height):
            img = img.resize((width, height), _best_resample())

        rel = self._unique_asset_path(_IMAGE_DIR, filename or _slugify(prompt), ".png")
        try:
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            self._write_asset(rel, buf.getvalue())
        except Exception as e:
            return {"error": f"Failed to save image: {e}"}

        return {
            "success": True,
            "path": rel,
            "width": width,
            "height": height,
            "provider": self.image_provider.describe(),
            "message": f"Image saved to {rel}. Use it via "
                       f"ResourceManager.load_image('{rel}') or SpriteRenderer.image_path.",
        }

    def generate_sprite_sheet(self, prompt: str, columns: int = 4, rows: int = 1,
                              frame_width: int = 32, frame_height: int = 32,
                              filename: str = "", negative_prompt: str = "",
                              seed: Optional[int] = None) -> Dict[str, Any]:
        """Generate a spritesheet grid image into assets/images/."""
        if not self.enabled:
            return {"error": self._DISABLED_ERROR}
        columns = _clamp(int(columns or 4), 1, 16)
        rows = _clamp(int(rows or 1), 1, 16)
        frame_width = _clamp(int(frame_width or 32), 8, 512)
        frame_height = _clamp(int(frame_height or 32), 8, 512)

        total_w = columns * frame_width
        total_h = rows * frame_height
        sheet_prompt = (
            f"{prompt.strip()}, sprite sheet, animation frames arranged in a "
            f"{columns} by {rows} grid, {columns * rows} frames total, "
            f"consistent character design across all frames, evenly spaced grid cells, "
            f"game asset, clean silhouette"
        )
        sheet_neg = (negative_prompt or "") + ", irregular grid, misaligned frames, text, watermark"

        result = self.generate_image(
            sheet_prompt, total_w, total_h,
            negative_prompt=sheet_neg.strip(", "),
            filename=filename or _slugify(f"{prompt}_sheet"),
            seed=seed,
        )
        if "error" in result:
            return result

        result.update({
            "columns": columns,
            "rows": rows,
            "frame_width": frame_width,
            "frame_height": frame_height,
            "frame_count": columns * rows,
            "usage": (
                f"Use ResourceManager.slice_spritesheet('{result['path']}', "
                f"{frame_width}, {frame_height}, frame_count={columns * rows}) "
                f"or create an AnimationClip with sheet_path='{result['path']}'."
            ),
        })
        return result

    def generate_sfx(self, prompt: str, duration: float = 1.0,
                     filename: str = "", seed: Optional[int] = None) -> Dict[str, Any]:
        """Generate a sound effect into assets/sounds/."""
        return self._generate_audio(prompt, duration, "sfx", _SFX_DIR,
                                    filename or _slugify(prompt), seed)

    def generate_music(self, prompt: str, duration: float = 15.0,
                       filename: str = "", seed: Optional[int] = None) -> Dict[str, Any]:
        """Generate a music track into assets/musics/."""
        return self._generate_audio(prompt, duration, "music", _MUSIC_DIR,
                                    filename or _slugify(f"{prompt}_music"), seed)

    def _generate_audio(self, prompt: str, duration: float, kind: str,
                        base_dir: str, name: str,
                        seed: Optional[int]) -> Dict[str, Any]:
        if not self.enabled:
            return {"error": self._DISABLED_ERROR}
        if not self.audio_provider or not self.audio_provider.is_available():
            return {"error": "No audio provider configured. "
                             "Open Engine Settings > AI > AI Asset Generation."}
        if not prompt or not prompt.strip():
            return {"error": "prompt is required."}
        duration = _clamp(float(duration or 1.0), 0.1, 300.0)

        try:
            raw = self.audio_provider.generate(
                prompt.strip(), duration, kind=kind, seed=seed,
            )
        except Exception as e:
            _logger.error("Audio generation failed", kind=kind, error=str(e))
            return {"error": f"Audio generation failed: {e}"}

        ext = getattr(self.audio_provider, "file_extension", ".wav")
        rel = self._unique_asset_path(base_dir, name, ext)
        try:
            self._write_asset(rel, raw)
        except Exception as e:
            return {"error": f"Failed to save audio: {e}"}

        return {
            "success": True,
            "path": rel,
            "kind": kind,
            "duration": duration,
            "provider": self.audio_provider.describe(),
            "message": f"Audio saved to {rel}. Use via "
                       f"ResourceManager.load_sound('{rel}') or SoundComponent.",
        }

    # ------------------------------------------------------------------
    # Animation clip / controller generation
    # ------------------------------------------------------------------

    def create_spritesheet_animation(self, name: str, sheet_path: str,
                                     frame_width: int, frame_height: int,
                                     fps: float = 12.0, frame_count: int = 0,
                                     columns: int = 0, rows: int = 0,
                                     states: Optional[list] = None,
                                     loop: bool = True) -> Dict[str, Any]:
        """Write .anim clip(s) + .actrl controller for a spritesheet into animations/."""
        if not self.project_path:
            return {"error": "No project loaded."}
        name = _slugify(name)
        sheet_rel = self._normalize_rel(sheet_path)
        if not sheet_rel:
            return {"error": "sheet_path is required."}

        frame_width = _clamp(int(frame_width or 32), 1, 2048)
        frame_height = _clamp(int(frame_height or 32), 1, 2048)
        fps = _clamp(float(fps or 12.0), 1.0, 60.0)

        # states: [{"name": ..., "start_frame": int, "frame_count": int}]
        if not states:
            states = [{"name": name, "start_frame": 0, "frame_count": int(frame_count or 0)}]

        clips = []
        nodes = [{"name": "Root", "clip_path": "", "position": [80, 120]}]
        transitions = []
        first_state = None
        try:
            for i, st in enumerate(states):
                state_name = _slugify(str(st.get("name") or f"state_{i}"))
                clip_name = name if state_name == name else f"{name}_{state_name}"
                clip_rel = f"{_ANIM_DIR}/{clip_name}.anim"
                clip_data = {
                    "type": "spritesheet",
                    "fps": fps,
                    "loop": bool(st.get("loop", loop)),
                    "sheet_path": sheet_rel,
                    "frame_width": frame_width,
                    "frame_height": frame_height,
                    "margin": int(st.get("margin", 0)),
                    "spacing": int(st.get("spacing", 0)),
                    "start_frame": int(st.get("start_frame", 0)),
                    "frame_count": int(st.get("frame_count", frame_count or 0)),
                }
                self._write_text_asset(clip_rel, json.dumps(clip_data, indent=2))
                clips.append(clip_rel)
                nodes.append({
                    "name": state_name,
                    "clip_path": clip_rel,
                    "position": [320, 120 + i * 140],
                })
                if first_state is None:
                    first_state = state_name
                    transitions.append({
                        "from": "Root",
                        "to": state_name,
                        "conditions": [],
                        "trigger": "",
                        "on_finish": False,
                    })

            ctrl_rel = f"{_ANIM_DIR}/{name}.actrl"
            ctrl_data = {
                "default_node": first_state,
                "nodes": nodes,
                "transitions": transitions,
                "parameters": {},
            }
            self._write_text_asset(ctrl_rel, json.dumps(ctrl_data, indent=2))
        except Exception as e:
            return {"error": f"Failed to write animation files: {e}"}

        return {
            "success": True,
            "controller_path": ctrl_rel,
            "clips": clips,
            "states": [n["name"] for n in nodes[1:]],
            "message": (
                f"Animation controller saved to {ctrl_rel}. Attach it with "
                f"AnimatorComponent(controller_path='{ctrl_rel}'). "
                f"Sheet: {sheet_rel} ({frame_width}x{frame_height} frames)."
            ),
        }

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _normalize_rel(self, path: str) -> str:
        if not path:
            return ""
        p = path.replace("\\", "/").strip()
        while p.startswith("./"):
            p = p[2:]
        # Allow absolute paths inside the project only
        if os.path.isabs(p):
            try:
                p = os.path.relpath(p, self.project_path).replace("\\", "/")
            except ValueError:
                return ""
        parts = [seg for seg in p.split("/") if seg not in ("", ".")]
        if any(seg == ".." for seg in parts):
            return ""
        return "/".join(parts)

    def _unique_asset_path(self, base_dir: str, name: str, ext: str) -> str:
        """Return a project-relative asset path, uniquified if it already exists."""
        stem, dot_ext = os.path.splitext(name or "")
        stem = _slugify(stem or "asset")
        suffix = dot_ext if dot_ext.lower() in (".png", ".jpg", ".jpeg", ".wav", ".mp3", ".ogg") else ext
        candidate = f"{base_dir}/{stem}{suffix}"
        if not self._asset_exists(candidate):
            return candidate
        for i in range(2, 1000):
            candidate = f"{base_dir}/{stem}_{i}{suffix}"
            if not self._asset_exists(candidate):
                return candidate
        return f"{base_dir}/{stem}_{int(__import__('time').time())}{suffix}"

    def _asset_exists(self, rel_path: str) -> bool:
        if not self.project_path:
            return False
        return os.path.exists(os.path.join(self.project_path, *rel_path.split("/")))

    def _write_asset(self, rel_path: str, data: bytes):
        self._write_file(rel_path, data, binary=True)

    def _write_text_asset(self, rel_path: str, text: str):
        self._write_file(rel_path, text, binary=False)

    def _write_file(self, rel_path: str, payload, binary: bool):
        if not self.project_path:
            raise RuntimeError("No project loaded.")
        norm = self._normalize_rel(rel_path)
        if not norm:
            raise RuntimeError(f"Invalid asset path: {rel_path}")
        abs_path = os.path.join(self.project_path, *norm.split("/"))
        if self.pre_write_hook:
            try:
                self.pre_write_hook(abs_path)
            except Exception:
                pass
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        mode = "wb" if binary else "w"
        kwargs = {} if binary else {"encoding": "utf-8"}
        with open(abs_path, mode, **kwargs) as f:
            f.write(payload)
        _logger.info("AI asset written", path=norm)
        # Invalidate resource caches so regenerated files are picked up
        try:
            from core.resources import ResourceManager
            if norm.startswith(_IMAGE_DIR):
                ResourceManager.unload_image(norm)
            elif norm.startswith(_SFX_DIR) or norm.startswith(_MUSIC_DIR):
                ResourceManager.unload_sound(norm)
        except Exception:
            pass


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _decode_image(raw: bytes):
    """Decode image bytes to a PIL Image (RGBA)."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(raw))
        img.load()
        if img.mode not in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
        elif img.mode == "P":
            img = img.convert("RGBA")
        return img
    except Exception as e:
        _logger.error("Failed to decode generated image", error=str(e))
        return None


def _best_resample():
    try:
        from PIL import Image
        return Image.Resampling.LANCZOS
    except Exception:
        return 1


def _build_image_provider(cfg: Dict[str, Any]) -> Optional[ImageProvider]:
    kind = (cfg.get("image_provider") or "pollinations").strip().lower()
    if kind in ("off", "none", "disabled"):
        return None
    if kind == "openai_images":
        return OpenAIImageProvider(
            api_key=cfg.get("image_api_key", ""),
            model=cfg.get("image_model", "") or "gpt-image-1",
            base_url=cfg.get("image_base_url", "") or "https://api.openai.com/v1",
        )
    # Default: Pollinations (free classic endpoint, or gen.pollinations.ai with a key)
    return PollinationsImageProvider(model="flux", api_key=cfg.get("image_token", ""))


def _build_audio_provider(cfg: Dict[str, Any]) -> Optional[AudioProvider]:
    kind = (cfg.get("audio_provider") or "procedural").strip().lower()
    if kind in ("off", "none", "disabled"):
        return None
    if kind == "elevenlabs":
        return ElevenLabsAudioProvider(
            api_key=cfg.get("audio_api_key", ""),
            model=cfg.get("audio_model", ""),
        )
    # Default: free procedural synth
    return ProceduralAudioProvider()
