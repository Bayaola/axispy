"""3D mesh renderer component for primitives and textured meshes."""
from __future__ import annotations

import pygame
from core.ecs import Component
from core.resources import ResourceManager


class MeshRenderer(Component):
    """Renders a 3D primitive or mesh asset with optional texture and tint."""

    PRIMITIVE_CUBE = "cube"
    PRIMITIVE_PLANE = "plane"

    def __init__(
        self,
        primitive: str = "cube",
        mesh_path: str | None = None,
        texture_path: str | None = None,
        color: tuple[int, int, int] = (255, 255, 255),
        double_sided: bool = False,
        visible: bool = True,
        use_checker_fallback: bool = True,
        cast_shadows: bool = True,
        receive_shadows: bool = True,
    ):
        self.entity = None
        self.primitive = str(primitive or self.PRIMITIVE_CUBE).lower()
        self.mesh_path = mesh_path
        self.texture_path = texture_path
        self.color = (int(color[0]), int(color[1]), int(color[2]))
        self.double_sided = bool(double_sided)
        self.visible = bool(visible)
        self.use_checker_fallback = bool(use_checker_fallback)
        self.cast_shadows = bool(cast_shadows)
        self.receive_shadows = bool(receive_shadows)
        self._surface: pygame.Surface | None = None
        self._loaded_texture_path: str | None = None
        if self.texture_path:
            self.load_texture(self.texture_path)

    def load_texture(self, path: str | None) -> pygame.Surface | None:
        self.texture_path = path
        if not path:
            self._surface = None
            self._loaded_texture_path = None
            return None
        img = ResourceManager.load_image(path)
        if img is not None:
            self._surface = img
            self._loaded_texture_path = path
        return img

    def get_texture_surface(self) -> pygame.Surface | None:
        if self.texture_path and self._loaded_texture_path != self.texture_path:
            self.load_texture(self.texture_path)
        return self._surface
