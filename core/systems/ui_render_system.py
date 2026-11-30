"""UI overlay render system — draws screen-space UI after lighting.

Runs in the render phase with a priority higher than ``LightingSystem`` so
HUD elements are not darkened by the 2D light multiply pass. Delegates the
actual drawing to a ``RenderSystem`` instance via ``render_ui``.
"""
from __future__ import annotations

from typing import List

from core.ecs import System, Entity


class UIRenderSystem(System):
    """Renders screen-space UI components on top of the lit scene."""

    def __init__(self, render_system):
        super().__init__()
        # Instance attributes: System.__init__ sets these, so class-level
        # defaults would be shadowed.
        self.update_phase = "render"
        self.priority = 200  # After LightingSystem (priority 100)
        self.render_system = render_system
        # Ensure RenderSystem doesn't also draw UI during its own update().
        self.render_system.ui_overlay_system = self

    def update(self, dt: float, entities: List[Entity]):
        rs = self.render_system
        if rs is None or getattr(rs, "skip_ui_render", False):
            return
        rs.render_ui(entities)
