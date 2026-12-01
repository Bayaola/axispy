"""Level-of-detail components.

``LODGroupComponent`` holds an ordered list of ``LODLevel`` entries (near → far).
Each level describes optional render overrides; ``None`` fields inherit the base
renderer component's values. The renderer picks the first level whose
``max_distance`` covers the camera distance, with optional hysteresis to avoid
popping at thresholds.

Level fields are renderer-agnostic:

- Common: ``max_distance``, ``visible``
- 3D (MeshRenderer / SkinnedMeshRenderer): ``mesh_path`` (MeshRenderer only),
  ``texture_path``, ``color``, ``cast_shadows``, ``receive_shadows``,
  ``double_sided``
- 2D (SpriteRenderer / AnimatorComponent): ``image_path``, ``width``,
  ``height``, ``animation_enabled``
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional

from core.ecs import Component


class LODLevel:
    """A single LOD level with optional render overrides."""

    def __init__(
        self,
        max_distance: float = math.inf,
        visible: bool = True,
        # 3D overrides
        mesh_path: Optional[str] = None,
        texture_path: Optional[str] = None,
        color: Optional[tuple] = None,
        cast_shadows: Optional[bool] = None,
        receive_shadows: Optional[bool] = None,
        double_sided: Optional[bool] = None,
        # 2D overrides
        image_path: Optional[str] = None,
        width: Optional[float] = None,
        height: Optional[float] = None,
        animation_enabled: Optional[bool] = None,
        impostor: bool = False,
    ):
        self.max_distance = float(max_distance)
        self.visible = bool(visible)
        self.mesh_path = mesh_path
        self.texture_path = texture_path
        self.color = tuple(color) if color is not None else None
        self.cast_shadows = cast_shadows
        self.receive_shadows = receive_shadows
        self.double_sided = double_sided
        self.image_path = image_path
        self.width = width
        self.height = height
        self.animation_enabled = animation_enabled
        self.impostor = bool(impostor)

    def to_dict(self) -> Dict[str, Any]:
        def _num(v):
            if v is None:
                return None
            f = float(v)
            return "inf" if math.isinf(f) else f

        return {
            "max_distance": _num(self.max_distance),
            "visible": bool(self.visible),
            "mesh_path": self.mesh_path,
            "texture_path": self.texture_path,
            "color": list(self.color) if self.color is not None else None,
            "cast_shadows": self.cast_shadows,
            "receive_shadows": self.receive_shadows,
            "double_sided": self.double_sided,
            "image_path": self.image_path,
            "width": self.width,
            "height": self.height,
            "animation_enabled": self.animation_enabled,
            "impostor": bool(self.impostor),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LODLevel":
        if not isinstance(data, dict):
            data = {}
        md = data.get("max_distance", "inf")
        try:
            max_distance = math.inf if md in (None, "inf", "Infinity") else float(md)
        except (TypeError, ValueError):
            max_distance = math.inf
        color = data.get("color")
        if isinstance(color, (list, tuple)) and len(color) >= 3:
            color = tuple(float(c) for c in color[:3])
        elif color is not None:
            color = None
        return cls(
            max_distance=max_distance,
            visible=bool(data.get("visible", True)),
            mesh_path=data.get("mesh_path") or None,
            texture_path=data.get("texture_path") or None,
            color=color,
            cast_shadows=data.get("cast_shadows"),
            receive_shadows=data.get("receive_shadows"),
            double_sided=data.get("double_sided"),
            image_path=data.get("image_path") or None,
            width=data.get("width"),
            height=data.get("height"),
            animation_enabled=data.get("animation_enabled"),
            impostor=bool(data.get("impostor", False)),
        )


class LODGroupComponent(Component):
    """Distance-based level of detail for a renderable entity."""

    def __init__(
        self,
        enabled: bool = True,
        mode: str = "distance",
        hysteresis: float = 0.05,
        levels: Optional[List[LODLevel]] = None,
    ):
        self.entity = None
        self.enabled = bool(enabled)
        self.mode = str(mode or "distance")
        self.hysteresis = max(0.0, float(hysteresis))
        self.levels: List[LODLevel] = list(levels) if levels else []
        self._current_level = -1

    @property
    def levels_json(self) -> str:
        return json.dumps([level.to_dict() for level in self.levels])

    @levels_json.setter
    def levels_json(self, value):
        try:
            data = json.loads(value)
        except Exception:
            return
        if not isinstance(data, list):
            return
        self.levels = [LODLevel.from_dict(item) for item in data]
        self._current_level = -1

    def select(self, distance: float) -> Optional[LODLevel]:
        """Return the active LOD level for a camera distance, or None."""
        if not self.enabled or not self.levels:
            return None
        n = len(self.levels)
        target = n - 1
        for i, level in enumerate(self.levels):
            if distance <= level.max_distance:
                target = i
                break

        cur = self._current_level
        if cur < 0 or cur >= n:
            self._current_level = target
            return self.levels[target]
        if target == cur:
            return self.levels[cur]

        h = self.hysteresis
        if target > cur:
            # Moving farther: require distance to clearly exceed the current
            # level's range before degrading.
            boundary = self.levels[cur].max_distance
            if math.isfinite(boundary) and distance <= boundary * (1.0 + h):
                return self.levels[cur]
        else:
            # Moving nearer: require distance to clearly drop below the
            # target level's range before upgrading.
            boundary = self.levels[target].max_distance
            if math.isfinite(boundary) and distance >= boundary * (1.0 - h):
                return self.levels[cur]

        self._current_level = target
        return self.levels[target]
