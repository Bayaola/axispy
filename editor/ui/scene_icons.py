"""Editor-only screen-space icons for helper entities.

Entities that only carry non-visual components (cameras, lights, sounds,
particle emitters, light occluders) are invisible in the scene viewport.
This overlay maps those component types to icon images so they can be
seen, identified, selected, and manipulated like any other entity.
"""
from __future__ import annotations

import os

import pygame

_ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "images")


def _build_marker_map() -> list[tuple[type, str]]:
    """Return (component_type, icon_filename) pairs in priority order."""
    from core.components import (
        CameraComponent,
        Camera3D,
        DirectionalLight3D,
        PointLight3D,
        SpotLight3D,
        ParticleEmitterComponent,
        ParticleEmitter3D,
        SoundComponent,
    )
    from core.components.light import PointLight2D, SpotLight2D, LightOccluder2D

    return [
        (CameraComponent, "camera.png"),
        (Camera3D, "camera.png"),
        (DirectionalLight3D, "sunlight.png"),
        (PointLight3D, "bulblight.png"),
        (PointLight2D, "bulblight.png"),
        (SpotLight3D, "spotlight.png"),
        (SpotLight2D, "spotlight.png"),
        (SoundComponent, "sound.png"),
        (ParticleEmitterComponent, "particles.png"),
        (ParticleEmitter3D, "particles.png"),
        (LightOccluder2D, "shadow.png"),
    ]


class SceneIconOverlay:
    """Lazy-loading cache of marker icons and per-entity icon lookup."""

    def __init__(self, size: int = 32):
        self.size = int(size)
        self._surfaces: dict[str, pygame.Surface | None] = {}
        self._marker_map: list[tuple[type, str]] | None = None
        self._font = self._make_font()

    @staticmethod
    def _make_font():
        try:
            if not pygame.font.get_init():
                pygame.font.init()
            return pygame.font.SysFont("segoeui", 11)
        except Exception:
            try:
                return pygame.font.Font(None, 12)
            except Exception:
                return None

    @property
    def font(self):
        if self._font is None:
            self._font = self._make_font()
        return self._font

    def _get_marker_map(self):
        if self._marker_map is None:
            try:
                self._marker_map = _build_marker_map()
            except Exception:
                self._marker_map = []
        return self._marker_map

    def _surface(self, filename: str):
        if filename not in self._surfaces:
            path = os.path.join(_ICON_DIR, filename)
            surface = None
            if os.path.exists(path):
                try:
                    surface = pygame.image.load(path)
                    try:
                        surface = surface.convert_alpha()
                    except pygame.error:
                        pass
                    surface = pygame.transform.smoothscale(
                        surface, (self.size, self.size)
                    )
                except Exception:
                    surface = None
            self._surfaces[filename] = surface
        return self._surfaces[filename]

    def icon_for(self, entity):
        """Return the marker icon surface for an entity, or None."""
        for component_type, filename in self._get_marker_map():
            if entity.get_component(component_type) is not None:
                return self._surface(filename)
        return None

    def icon_half_size(self) -> float:
        return self.size / 2.0
