"""3D light components for directional, point, and spot lighting."""
from __future__ import annotations

from core.ecs import Component


def _rgb_tuple(color) -> tuple[int, int, int]:
    if len(color) >= 3:
        return (int(color[0]), int(color[1]), int(color[2]))
    return (255, 255, 255)


class DirectionalLight3D(Component):
    """Infinite directional light (sun/moon) oriented along Transform3D.forward."""

    def __init__(
        self,
        color: tuple[int, int, int] = (255, 250, 240),
        intensity: float = 1.0,
        ambient_intensity: float = 0.25,
        cast_shadows: bool = True,
        shadow_distance: float = 18.0,
        shadow_bias: float = 0.0025,
        active: bool = True,
    ):
        self.entity = None
        self.color = _rgb_tuple(color)
        self.intensity = max(0.0, float(intensity))
        self.ambient_intensity = max(0.0, float(ambient_intensity))
        self.cast_shadows = bool(cast_shadows)
        self.shadow_distance = max(1.0, float(shadow_distance))
        self.shadow_bias = max(0.0, float(shadow_bias))
        self.active = bool(active)


class PointLight3D(Component):
    """Omnidirectional 3D point light with range attenuation."""

    def __init__(
        self,
        color: tuple[int, int, int] = (255, 220, 180),
        intensity: float = 1.5,
        range: float = 12.0,
        active: bool = True,
    ):
        self.entity = None
        self.color = _rgb_tuple(color)
        self.intensity = max(0.0, float(intensity))
        self.range = max(0.1, float(range))
        self.active = bool(active)


class SpotLight3D(Component):
    """3D cone light oriented along Transform3D.forward."""

    def __init__(
        self,
        color: tuple[int, int, int] = (255, 255, 220),
        intensity: float = 2.0,
        range: float = 16.0,
        inner_angle: float = 20.0,
        outer_angle: float = 35.0,
        active: bool = True,
    ):
        self.entity = None
        self.color = _rgb_tuple(color)
        self.intensity = max(0.0, float(intensity))
        self.range = max(0.1, float(range))
        self.inner_angle = max(1.0, min(89.0, float(inner_angle)))
        self.outer_angle = max(self.inner_angle + 0.5, min(90.0, float(outer_angle)))
        self.active = bool(active)
