"""3D render system orchestrating Camera3D and MeshRenderer entities via Renderer3D."""
from __future__ import annotations

import pygame
from core.components.camera3d import Camera3D
from core.components.mesh_renderer import MeshRenderer
from core.components.transform3d import Transform3D
from core.ecs import Entity, System
from core.gpu_3d_renderer import Renderer3D
from core.logger import get_logger
from core.math3d import Matrix4, Vector3

_r3d_sys_logger = get_logger("render3d_system")


class Render3DSystem(System):
    """Renders 3D MeshRenderer entities from active Camera3D viewpoints."""

    def __init__(
        self,
        renderer: Renderer3D | None = None,
        target_surface: pygame.Surface | None = None,
        use_fbo: bool = False,
    ):
        super().__init__()
        self.update_phase = "render"
        self.priority = -10  # Render 3D world before 2D UI RenderSystem (priority 0)
        self.required_components = (Camera3D, MeshRenderer, Transform3D)
        self.renderer = renderer
        self.target_surface = target_surface
        self.use_fbo = bool(use_fbo)
        self.use_camera_components = True
        self.clear_color: tuple[int, int, int, int] = (33, 33, 45, 255)
        self.viewport_size: tuple[int, int] | None = None

        # Editor camera override when use_camera_components is False
        self.editor_eye = Vector3(0.0, 1.5, 4.0)
        self.editor_target = Vector3(0.0, 0.0, 0.0)
        self.editor_up = Vector3.up()
        self.editor_fov = 60.0
        self.editor_near = 0.1
        self.editor_far = 1000.0

        self._standalone_init_failed = False

    def _ensure_renderer(self) -> Renderer3D | None:
        if self.renderer is not None:
            return self.renderer
        if self._standalone_init_failed or not Renderer3D.is_available():
            return None
        try:
            self.renderer = Renderer3D.create_standalone()
            self.use_fbo = True
            return self.renderer
        except Exception as exc:
            self._standalone_init_failed = True
            _r3d_sys_logger.warning("Failed to create standalone 3D renderer", error=str(exc))
            return None

    def _resolve_target_size(self) -> tuple[int, int]:
        if self.target_surface is not None:
            w, h = self.target_surface.get_size()
            if w > 0 and h > 0:
                return (int(w), int(h))
        if self.viewport_size is not None:
            return (max(1, int(self.viewport_size[0])), max(1, int(self.viewport_size[1])))
        return (800, 600)

    def get_camera_views(self, entities: list[Entity], width: int, height: int) -> list[dict]:
        """Collect active Camera3D views sorted by priority, or fallback to editor/default view."""
        views: list[dict] = []
        if self.use_camera_components:
            cameras: list[tuple[int, Camera3D]] = []
            for entity in entities:
                if not entity.is_visible():
                    continue
                cam = entity.get_component(Camera3D)
                if cam is None or not cam.active:
                    continue
                if cam.viewport_width <= 0.0 or cam.viewport_height <= 0.0:
                    continue
                cameras.append((cam.priority, cam))
            cameras.sort(key=lambda item: item[0])
            for _, cam in cameras:
                vx = int(cam.viewport_x * width)
                vy = int(cam.viewport_y * height)
                vw = max(1, int(cam.viewport_width * width))
                vh = max(1, int(cam.viewport_height * height))
                aspect = vw / max(1, vh)
                views.append(
                    {
                        "camera": cam,
                        "viewport": (vx, vy, vw, vh),
                        "view": cam.get_view_matrix(),
                        "proj": cam.get_projection_matrix(aspect),
                        "clear_color": cam.clear_color,
                    }
                )

        if not views:
            aspect = width / max(1, height)
            views.append(
                {
                    "camera": None,
                    "viewport": (0, 0, width, height),
                    "view": Matrix4.look_at(self.editor_eye, self.editor_target, self.editor_up),
                    "proj": Matrix4.perspective(self.editor_fov, aspect, self.editor_near, self.editor_far),
                    "clear_color": self.clear_color,
                }
            )
        return views

    def update(self, dt: float, entities: list[Entity]) -> None:
        renderer = self._ensure_renderer()
        if renderer is None:
            return

        # Only render 3D when at least one visible MeshRenderer or Camera3D is present
        mesh_entities = [
            e
            for e in entities
            if e.is_visible()
            and e.get_component(MeshRenderer) is not None
            and e.get_component(Transform3D) is not None
        ]
        has_cam3d = any(e.get_component(Camera3D) is not None for e in entities)
        if not mesh_entities and not has_cam3d:
            return

        width, height = self._resolve_target_size()
        views = self.get_camera_views(entities, width, height)
        primary_clear = views[0]["clear_color"] if views else self.clear_color
        renderer.begin_target(width, height, clear_color=primary_clear, use_fbo=self.use_fbo)

        for view_info in views:
            vx, vy, vw, vh = view_info["viewport"]
            # OpenGL viewport y=0 is bottom-left; flip camera viewport_y from top-down coords
            gl_y = max(0, height - (vy + vh))
            renderer.set_viewport(vx, gl_y, vw, vh)
            view_mat = view_info["view"]
            proj_mat = view_info["proj"]

            for entity in mesh_entities:
                mesh = entity.get_component(MeshRenderer)
                if not mesh.visible:
                    continue
                tr = entity.get_component(Transform3D)
                renderer.draw_mesh(
                    model=tr.world_matrix,
                    view=view_mat,
                    proj=proj_mat,
                    primitive=mesh.primitive,
                    mesh_path=mesh.mesh_path,
                    texture_surface=mesh.get_texture_surface(),
                    color=mesh.color,
                    double_sided=mesh.double_sided,
                    use_checker_fallback=mesh.use_checker_fallback,
                )

        if self.use_fbo and self.target_surface is not None:
            renderer.read_fbo_to_surface(self.target_surface)

    def release(self) -> None:
        if self.renderer is not None:
            self.renderer.release()
            self.renderer = None
