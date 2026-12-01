"""3D camera component for perspective and orthographic projection."""
from __future__ import annotations

from core.components.transform3d import Transform3D
from core.ecs import Component
from core.math3d import Matrix4, Vector3


class Camera3D(Component):
    """Defines a 3D viewpoint and projection attached to an entity with Transform3D."""

    PROJECTION_PERSPECTIVE = "perspective"
    PROJECTION_ORTHOGRAPHIC = "orthographic"

    def __init__(
        self,
        active: bool = True,
        projection: str = "perspective",
        fov: float = 60.0,
        ortho_size: float = 5.0,
        near: float = 0.1,
        far: float = 1000.0,
        priority: int = 0,
        viewport_x: float = 0.0,
        viewport_y: float = 0.0,
        viewport_width: float = 1.0,
        viewport_height: float = 1.0,
        clear_color: tuple[int, int, int, int] = (33, 33, 45, 255),
        max_render_distance: float = 0.0,
    ):
        self.entity = None
        self.active = bool(active)
        self.projection = (
            projection
            if projection in (self.PROJECTION_PERSPECTIVE, self.PROJECTION_ORTHOGRAPHIC)
            else self.PROJECTION_PERSPECTIVE
        )
        self.fov = max(1.0, min(179.0, float(fov)))
        self.ortho_size = max(0.01, float(ortho_size))
        self.near = max(1e-4, float(near))
        self.far = max(self.near + 0.01, float(far))
        self.priority = int(priority)
        self.viewport_x = float(viewport_x)
        self.viewport_y = float(viewport_y)
        self.viewport_width = max(0.0, float(viewport_width))
        self.viewport_height = max(0.0, float(viewport_height))
        if len(clear_color) == 3:
            self.clear_color = (int(clear_color[0]), int(clear_color[1]), int(clear_color[2]), 255)
        else:
            self.clear_color = (
                int(clear_color[0]),
                int(clear_color[1]),
                int(clear_color[2]),
                int(clear_color[3]),
            )
        # World-unit radius beyond which meshes/particles/UI are skipped.
        # 0.0 means unlimited (default); camera.far still applies independently.
        self.max_render_distance = max(0.0, float(max_render_distance))

    def get_view_matrix(self) -> Matrix4:
        tr = self.entity.get_component(Transform3D) if self.entity is not None else None
        if tr is None:
            return Matrix4.identity()
        eye = tr.world_position
        target = eye + tr.forward
        return Matrix4.look_at(eye, target, tr.up)

    def get_projection_matrix(self, aspect: float) -> Matrix4:
        aspect = max(1e-4, float(aspect))
        if self.projection == self.PROJECTION_ORTHOGRAPHIC:
            half_h = self.ortho_size
            half_w = half_h * aspect
            return Matrix4.orthographic(-half_w, half_w, -half_h, half_h, self.near, self.far)
        return Matrix4.perspective(self.fov, aspect, self.near, self.far)
