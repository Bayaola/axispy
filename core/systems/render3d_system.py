"""3D render system orchestrating Camera3D, MeshRenderer, and 3D lights via Renderer3D."""
from __future__ import annotations

import math
import numpy as np
import pygame

from core.components.camera3d import Camera3D
from core.components.light3d import DirectionalLight3D, PointLight3D, SpotLight3D
from core.components.mesh_renderer import MeshRenderer
from core.components.transform3d import Transform3D
from core.ecs import Entity, System
from core.gpu_3d_renderer import Renderer3D
from core.logger import get_logger
from core.math3d import Matrix4, Vector3

_r3d_sys_logger = get_logger("render3d_system")


def _build_grid_lines(half_extent: int = 10, step: float = 1.0) -> np.ndarray:
    rows: list[tuple[float, float, float, float, float, float]] = []
    max_c = half_extent * step
    for i in range(-half_extent, half_extent + 1):
        coord = i * step
        if i == 0:
            # X axis (red-tinted) and Z axis (blue-tinted) on grid
            rows.append((-max_c, 0.0, 0.0, 0.55, 0.25, 0.25))
            rows.append((max_c, 0.0, 0.0, 0.55, 0.25, 0.25))
            rows.append((0.0, 0.0, -max_c, 0.25, 0.35, 0.65))
            rows.append((0.0, 0.0, max_c, 0.25, 0.35, 0.65))
        else:
            col = (0.30, 0.32, 0.38) if (i % 5 == 0) else (0.20, 0.22, 0.26)
            rows.append((coord, 0.0, -max_c, *col))
            rows.append((coord, 0.0, max_c, *col))
            rows.append((-max_c, 0.0, coord, *col))
            rows.append((max_c, 0.0, coord, *col))
    return np.array(rows, dtype=np.float32)


def _build_obb_wireframe(world_matrix: Matrix4, half: float = 0.505, color=(0.35, 1.0, 0.45)) -> list:
    corners_local = [
        Vector3(-half, -half, -half),
        Vector3(half, -half, -half),
        Vector3(half, half, -half),
        Vector3(-half, half, -half),
        Vector3(-half, -half, half),
        Vector3(half, -half, half),
        Vector3(half, half, half),
        Vector3(-half, half, half),
    ]
    pts = [world_matrix.transform_point(c) for c in corners_local]
    edges = (
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    )
    rows = []
    for a, b in edges:
        pa, pb = pts[a], pts[b]
        rows.append((pa.x, pa.y, pa.z, color[0], color[1], color[2]))
        rows.append((pb.x, pb.y, pb.z, color[0], color[1], color[2]))
    return rows


class Render3DSystem(System):
    """Renders 3D MeshRenderer entities with lighting & shadows from active Camera3D viewpoints."""

    def __init__(
        self,
        renderer: Renderer3D | None = None,
        target_surface: pygame.Surface | None = None,
        use_fbo: bool = False,
    ):
        super().__init__()
        self.update_phase = "render"
        self.priority = -10  # Render 3D world before 2D UI RenderSystem (priority 0)
        self.required_components = (
            Camera3D,
            MeshRenderer,
            Transform3D,
            DirectionalLight3D,
            PointLight3D,
            SpotLight3D,
        )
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

        # Editor overlay helpers (grid + selected bounding boxes)
        self.show_editor_grid: bool = False
        self.selected_entities: list[Entity] = []
        self._grid_lines: np.ndarray | None = None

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
                cam_tr = cam.entity.get_component(Transform3D) if cam.entity is not None else None
                cam_pos = cam_tr.world_position.to_tuple() if cam_tr is not None else (0.0, 0.0, 0.0)
                views.append(
                    {
                        "camera": cam,
                        "viewport": (vx, vy, vw, vh),
                        "view": cam.get_view_matrix(),
                        "proj": cam.get_projection_matrix(aspect),
                        "clear_color": cam.clear_color,
                        "camera_pos": cam_pos,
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
                    "camera_pos": self.editor_eye.to_tuple(),
                }
            )
        return views

    def _collect_lights(self, entities: list[Entity]) -> tuple[dict | None, list[dict], list[dict]]:
        dir_light_info = None
        point_lights: list[dict] = []
        spot_lights: list[dict] = []

        for entity in entities:
            if not entity.is_visible():
                continue
            tr = entity.get_component(Transform3D)
            if tr is None:
                continue

            dl = entity.get_component(DirectionalLight3D)
            if dl is not None and dl.active and dir_light_info is None:
                fwd = tr.forward
                to_light = (-fwd).normalize()
                c = dl.color
                amb = dl.ambient_intensity
                light_col = (
                    (c[0] / 255.0) * dl.intensity,
                    (c[1] / 255.0) * dl.intensity,
                    (c[2] / 255.0) * dl.intensity,
                )
                ambient_col = (
                    (c[0] / 255.0) * amb,
                    (c[1] / 255.0) * amb,
                    (c[2] / 255.0) * amb,
                )
                dist = dl.shadow_distance
                center = Vector3(0.0, 0.0, 0.0)
                light_pos = center + (to_light * (dist * 1.1))
                up = Vector3.up() if abs(fwd.y) < 0.99 else Vector3(0.0, 0.0, 1.0)
                light_view = Matrix4.look_at(light_pos, center, up)
                half = dist * 0.5
                light_proj = Matrix4.orthographic(-half, half, -half, half, 0.1, dist * 2.5)
                dir_light_info = {
                    "to_light": to_light.to_tuple(),
                    "color": light_col,
                    "ambient": ambient_col,
                    "cast_shadows": bool(dl.cast_shadows),
                    "shadow_bias": float(dl.shadow_bias),
                    "light_vp": light_proj * light_view,
                }

            pl = entity.get_component(PointLight3D)
            if pl is not None and pl.active:
                c = pl.color
                point_lights.append(
                    {
                        "pos": tr.world_position.to_tuple(),
                        "color": (
                            (c[0] / 255.0) * pl.intensity,
                            (c[1] / 255.0) * pl.intensity,
                            (c[2] / 255.0) * pl.intensity,
                        ),
                        "range": pl.range,
                    }
                )

            sl = entity.get_component(SpotLight3D)
            if sl is not None and sl.active:
                c = sl.color
                cos_in = math.cos(math.radians(sl.inner_angle))
                cos_out = math.cos(math.radians(sl.outer_angle))
                spot_lights.append(
                    {
                        "pos": tr.world_position.to_tuple(),
                        "dir": tr.forward.to_tuple(),
                        "color": (
                            (c[0] / 255.0) * sl.intensity,
                            (c[1] / 255.0) * sl.intensity,
                            (c[2] / 255.0) * sl.intensity,
                        ),
                        "range": sl.range,
                        "cos": (cos_in, cos_out),
                    }
                )

        return dir_light_info, point_lights, spot_lights

    def update(self, dt: float, entities: list[Entity]) -> None:
        renderer = self._ensure_renderer()
        if renderer is None:
            return

        mesh_entities = [
            e
            for e in entities
            if e.is_visible()
            and e.get_component(MeshRenderer) is not None
            and e.get_component(Transform3D) is not None
        ]
        has_3d = bool(mesh_entities) or any(
            e.get_component(Camera3D) is not None or e.get_component(Transform3D) is not None
            for e in entities
        )
        if not has_3d:
            return

        dir_light, point_lights, spot_lights = self._collect_lights(entities)
        use_shadows = bool(dir_light is not None and dir_light["cast_shadows"])

        if use_shadows:
            renderer.begin_shadow_pass(dir_light["light_vp"])
            for entity in mesh_entities:
                mesh = entity.get_component(MeshRenderer)
                if not mesh.visible or not mesh.cast_shadows:
                    continue
                tr = entity.get_component(Transform3D)
                renderer.draw_shadow_mesh(
                    model=tr.world_matrix,
                    primitive=mesh.primitive,
                    mesh_path=mesh.mesh_path,
                    double_sided=mesh.double_sided,
                )

        width, height = self._resolve_target_size()
        views = self.get_camera_views(entities, width, height)
        primary_clear = views[0]["clear_color"] if views else self.clear_color
        renderer.begin_target(width, height, clear_color=primary_clear, use_fbo=self.use_fbo)

        for view_info in views:
            vx, vy, vw, vh = view_info["viewport"]
            gl_y = max(0, height - (vy + vh))
            renderer.set_viewport(vx, gl_y, vw, vh)
            view_mat = view_info["view"]
            proj_mat = view_info["proj"]

            renderer.set_lighting(
                camera_pos=view_info["camera_pos"],
                dir_light=dir_light,
                point_lights=point_lights,
                spot_lights=spot_lights,
                use_shadows=use_shadows,
            )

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
                    receive_shadows=mesh.receive_shadows,
                )

            if self.show_editor_grid:
                if self._grid_lines is None:
                    self._grid_lines = _build_grid_lines()
                renderer.draw_lines(self._grid_lines, view_mat, proj_mat, depth_test=True)

            if self.selected_entities:
                sel_rows = []
                for sel in self.selected_entities:
                    tr = sel.get_component(Transform3D) if sel is not None else None
                    if tr is None:
                        continue
                    mesh = sel.get_component(MeshRenderer)
                    half = 0.505 if mesh is not None else 0.35
                    sel_rows.extend(_build_obb_wireframe(tr.world_matrix, half=half))
                if sel_rows:
                    renderer.draw_lines(
                        np.array(sel_rows, dtype=np.float32),
                        view_mat,
                        proj_mat,
                        depth_test=True,
                    )

        if self.use_fbo and self.target_surface is not None:
            renderer.read_fbo_to_surface(self.target_surface)

    def release(self) -> None:
        if self.renderer is not None:
            self.renderer.release()
            self.renderer = None
