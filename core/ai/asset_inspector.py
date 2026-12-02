"""Inspect project asset files and report metadata for the AI assistant.

Used by the ``get_asset_info`` tool so the chat assistant can answer questions
like "how big is this sprite", "how long is this track" or "what are the bounds
of this model" without guessing.
"""
from __future__ import annotations

import json
import math
import os
import re
import wave
from typing import Any, Dict, Optional

_IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tga", ".ico", ".svg",
}
_AUDIO_EXTS = {".wav", ".wave", ".ogg", ".mp3", ".flac", ".m4a", ".aac"}
_WAV_EXTS = {".wav", ".wave"}
_GLTEXT_EXTS = {".glb", ".gltf"}
_MODEL_EXTS = _GLTEXT_EXTS | {".obj", ".fbx"}
_JSON_EXTS = {".anim", ".actrl", ".scn", ".pfb", ".json"}


def inspect_asset(abs_path: str) -> Dict[str, Any]:
    """Return metadata for the asset at *abs_path* (must be a file)."""
    ext = os.path.splitext(abs_path)[1].lower()
    info: Dict[str, Any] = {
        "size_bytes": os.path.getsize(abs_path),
    }
    if ext in _IMAGE_EXTS:
        info.update(_inspect_image(abs_path, ext))
    elif ext in _AUDIO_EXTS:
        info.update(_inspect_audio(abs_path, ext))
    elif ext in _MODEL_EXTS:
        info.update(_inspect_model(abs_path, ext))
    elif ext in _JSON_EXTS:
        info.update(_inspect_json_asset(abs_path, ext))
    else:
        info["type"] = _generic_type(ext)
    return info


def _generic_type(ext: str) -> str:
    if ext in (".ttf", ".otf", ".woff", ".woff2"):
        return "font"
    if ext in (".txt", ".md", ".csv", ".json", ".xml", ".yaml", ".yml"):
        return "text"
    if ext in (".zip", ".tar", ".gz", ".7z", ".rar"):
        return "archive"
    return "file"


# ----------------------------------------------------------------------
# Images
# ----------------------------------------------------------------------

def _inspect_image(path: str, ext: str) -> Dict[str, Any]:
    if ext == ".svg":
        return _inspect_svg(path)
    try:
        from PIL import Image
        with Image.open(path) as img:
            img.load()
            return {
                "type": "image",
                "format": img.format,
                "width": int(img.size[0]),
                "height": int(img.size[1]),
                "mode": img.mode,
            }
    except Exception as e:
        return {"type": "image", "note": f"could not decode image headers: {e}"}


def _inspect_svg(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(8192)
    except Exception as e:
        return {"type": "image", "note": f"could not read svg: {e}"}
    width = height = None
    view_box = None
    m = re.search(r"<svg[^>]*?\bwidth\s*=\s*\"([^\"]+)\"", head, re.IGNORECASE)
    if m:
        width = _svg_length(m.group(1))
    m = re.search(r"<svg[^>]*?\bheight\s*=\s*\"([^\"]+)\"", head, re.IGNORECASE)
    if m:
        height = _svg_length(m.group(1))
    m = re.search(r"<svg[^>]*?\bviewBox\s*=\s*\"([^\"]+)\"", head, re.IGNORECASE)
    if m:
        parts = m.group(1).replace(",", " ").split()
        if len(parts) == 4:
            try:
                view_box = [float(p) for p in parts]
            except ValueError:
                view_box = None
    info: Dict[str, Any] = {"type": "image", "format": "SVG"}
    if width is not None:
        info["width"] = width
    if height is not None:
        info["height"] = height
    if view_box is not None:
        info["view_box"] = view_box
        if width is None:
            info["width"] = view_box[2]
        if height is None:
            info["height"] = view_box[3]
    return info


def _svg_length(value: str) -> Optional[float]:
    value = value.strip()
    try:
        num = float(re.match(r"[0-9]*\.?[0-9]+", value).group(0))  # type: ignore[union-attr]
        return num
    except Exception:
        return None


# ----------------------------------------------------------------------
# Audio
# ----------------------------------------------------------------------

def _inspect_audio(path: str, ext: str) -> Dict[str, Any]:
    fmt = ext.lstrip(".")
    if ext in _WAV_EXTS:
        try:
            with wave.open(path, "rb") as wf:
                rate = wf.getframerate()
                frames = wf.getnframes()
                duration = frames / float(rate) if rate else None
                return {
                    "type": "audio",
                    "format": "wav",
                    "channels": wf.getnchannels(),
                    "sample_width_bytes": wf.getsampwidth(),
                    "sample_rate": rate,
                    "duration_seconds": round(duration, 3) if duration is not None else None,
                }
        except Exception as e:
            return {"type": "audio", "format": fmt,
                    "note": f"could not parse wav headers: {e}"}

    # mp3 / ogg / flac / m4a — use mutagen when available
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path)
        length = getattr(getattr(audio, "info", None), "length", None)
        if audio is not None and length:
            info: Dict[str, Any] = {
                "type": "audio",
                "format": fmt,
                "duration_seconds": round(float(length), 3),
            }
            bitrate = getattr(audio.info, "bitrate", None)
            if bitrate:
                info["bitrate_kbps"] = round(bitrate / 1000.0, 1)
            return info
    except ImportError:
        pass
    except Exception:
        pass

    return {
        "type": "audio",
        "format": fmt,
        "note": "duration unavailable (install 'mutagen' to inspect mp3/ogg/flac)",
    }


# ----------------------------------------------------------------------
# 3D models
# ----------------------------------------------------------------------

def _inspect_model(path: str, ext: str) -> Dict[str, Any]:
    if ext == ".obj":
        return _inspect_obj(path)
    if ext == ".fbx":
        return {"type": "model", "format": "fbx",
                "note": "fbx inspection is not supported; convert to .glb for full info"}
    return _inspect_gltf(path)


def _inspect_gltf(path: str) -> Dict[str, Any]:
    try:
        from core.mesh3d import load_gltf_asset
    except Exception as e:
        return {"type": "model", "note": f"mesh loader unavailable: {e}"}

    asset = load_gltf_asset(path)
    if asset is None:
        return {"type": "model",
                "note": "could not parse model (pygltflib missing or invalid file)"}

    info: Dict[str, Any] = {
        "type": "model",
        "format": os.path.splitext(path)[1].lstrip(".").lower(),
        "mesh_count": len(asset.meshes),
        "vertex_count": int(sum(m.vertex_count for m in asset.meshes.values())),
        "skin_count": len(asset.skins),
        "skinned": bool(asset.is_skinned),
        "animation_count": len(asset.clips),
    }

    tris = asset.get_pick_triangles()
    if tris is not None and tris.size:
        pts = tris.reshape(-1, 3).astype(float)
        mn = pts.min(axis=0)
        mx = pts.max(axis=0)
        size = mx - mn
        info.update({
            "triangle_count": int(tris.shape[0]),
            "bounds_min": [_r3(v) for v in mn],
            "bounds_max": [_r3(v) for v in mx],
            "bounds_size": [_r3(v) for v in size],
            # Axis-aligned bounding-box volume (not the true mesh volume).
            "bounding_volume": round(float(size[0] * size[1] * size[2]), 6),
            "bounds_note": "axis-aligned bounding box in scene units; "
                           "skinned meshes use bind pose",
        })

    if asset.clips:
        info["animations"] = [
            {"name": c.name, "duration_seconds": round(c.duration, 3)}
            for c in asset.clips
        ]
    return info


def _inspect_obj(path: str) -> Dict[str, Any]:
    mn = [math.inf, math.inf, math.inf]
    mx = [-math.inf, -math.inf, -math.inf]
    verts = 0
    faces = 0
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("v "):
                    parts = line.split()
                    if len(parts) >= 4:
                        try:
                            x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                        except ValueError:
                            continue
                        verts += 1
                        for i, v in enumerate((x, y, z)):
                            mn[i] = min(mn[i], v)
                            mx[i] = max(mx[i], v)
                elif line.startswith("f "):
                    faces += 1
    except Exception as e:
        return {"type": "model", "format": "obj", "note": f"could not parse obj: {e}"}

    if verts == 0:
        return {"type": "model", "format": "obj", "note": "no vertices found"}

    size = [mx[i] - mn[i] for i in range(3)]
    return {
        "type": "model",
        "format": "obj",
        "vertex_count": verts,
        "face_count": faces,
        "triangle_count": faces,  # approximation: assumes triangulated faces
        "bounds_min": [_r3(v) for v in mn],
        "bounds_max": [_r3(v) for v in mx],
        "bounds_size": [_r3(v) for v in size],
        "bounding_volume": round(float(size[0] * size[1] * size[2]), 6),
        "bounds_note": "axis-aligned bounding box; obj units are undefined",
    }


def _r3(v: float) -> float:
    return round(float(v), 5)


# ----------------------------------------------------------------------
# JSON-based engine assets (.anim, .actrl, .scn, .pfb)
# ----------------------------------------------------------------------

def _inspect_json_asset(path: str, ext: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return {"type": _generic_type(ext), "note": f"could not parse json: {e}"}
    if not isinstance(data, dict):
        return {"type": _generic_type(ext)}

    if ext == ".anim":
        info: Dict[str, Any] = {"type": "animation_clip"}
        for key in ("fps", "frame_width", "frame_height", "frame_count",
                    "start_frame", "margin", "spacing", "loop", "sheet_path"):
            if key in data:
                info[key] = data[key]
        return info

    if ext == ".actrl":
        nodes = data.get("nodes") or []
        states = [n.get("name") for n in nodes
                  if isinstance(n, dict) and n.get("name") and n.get("name") != "Root"]
        return {
            "type": "animation_controller",
            "default_node": data.get("default_node"),
            "states": states,
            "transition_count": len(data.get("transitions") or []),
        }

    if ext == ".scn":
        entities = data.get("entities") or []
        names = [e.get("name") for e in entities
                 if isinstance(e, dict) and e.get("name")]
        return {
            "type": "scene",
            "name": data.get("name"),
            "entity_count": len(entities),
            "entities": names[:50],
        }

    if ext == ".pfb":
        comps = data.get("components") or {}
        children = data.get("children") or []
        return {
            "type": "prefab",
            "name": data.get("name"),
            "components": list(comps.keys()) if isinstance(comps, dict) else comps,
            "child_count": len(children),
        }

    return {"type": _generic_type(ext)}
