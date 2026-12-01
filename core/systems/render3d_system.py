"""3D render system orchestrating Camera3D, MeshRenderer, and 3D lights via Renderer3D."""
from __future__ import annotations

import math
import numpy as np
import pygame

from core.components.animator3d import Animator3D
from core.components.camera3d import Camera3D
from core.components.light3d import DirectionalLight3D, PointLight3D, SpotLight3D
from core.components.mesh_renderer import MeshRenderer
from core.components.particle_emitter3d import ParticleEmitter3D
from core.components.skinned_mesh import SkinnedMeshRenderer
from core.components.transform3d import Transform3D
from core.components.ui import UICanvasComponent, resolve_ui_mode
from core.ecs import Entity, System
from core.gpu_3d_renderer import Renderer3D
from core.logger import get_logger
from core.math3d import Matrix4, Vector3
from core.ui_raster import build_world_ui_quad, measure_ui_entity, render_ui_entity_surface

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


_PARTICLE_CORNER_UV = np.array(
    [
        (-1.0, -1.0, 0.0, 0.0),
        ( 1.0, -1.0, 1.0, 0.0),
        ( 1.0,  1.0, 1.0, 1.0),
        (-1.0, -1.0, 0.0, 0.0),
        ( 1.0,  1.0, 1.0, 1.0),
        (-1.0,  1.0, 0.0, 1.0),
    ],
    dtype=np.float32,
)


def _build_particle_vertices(emitter: ParticleEmitter3D) -> np.ndarray | None:
    """Expand live particles into the (N, 12) billboard vertex layout."""
    particles = getattr(emitter, "_particles", None)
    if not particles:
        return None
    count = len(particles)
    corners = np.tile(_PARTICLE_CORNER_UV, (count, 1))  # (count*6, 4)
    centers = np.empty((count * 6, 3), dtype=np.float32)
    sizes = np.empty((count * 6, 1), dtype=np.float32)
    colors = np.empty((count * 6, 4), dtype=np.float32)
    for i, p in enumerate(particles):
        life = max(p["lifetime"], 1e-5)
        t = min(1.0, max(0.0, p["age"] / life))
        size = p["size0"] + (p["size1"] - p["size0"]) * t
        c0 = emitter.start_color
        c1 = emitter.end_color
        color = tuple(
            (c0[k] + (c1[k] - c0[k]) * t) / 255.0 for k in range(4)
        )
        sl = slice(i * 6, (i + 1) * 6)
        centers[sl, :] = p["pos"].to_tuple()
        sizes[sl, 0] = size
        colors[sl, :] = color
    out = np.empty((count * 6, 12), dtype=np.float32)
    out[:, 0:3] = centers
    out[:, 3:7] = corners
    out[:, 7] = sizes[:, 0]
    out[:, 8:12] = colors
    return out


def _build_ui_quad_wireframe(model: Matrix4, color=(0.35, 1.0, 0.45)) -> list:
    """Flat rectangle wireframe matching a world-space UI quad exactly.

    ``model`` maps unit-quad space ([-0.5, 0.5]) to world space.
    """
    corners = [
        Vector3(-0.5, -0.5, 0.0),
        Vector3(0.5, -0.5, 0.0),
        Vector3(0.5, 0.5, 0.0),
        Vector3(-0.5, 0.5, 0.0),
    ]
    pts = [model.transform_point(c) for c in corners]
    rows = []
    for a, b in ((0, 1), (1, 2), (2, 3), (3, 0)):
        pa, pb = pts[a], pts[b]
        rows.append((pa.x, pa.y, pa.z, color[0], color[1], color[2]))
        rows.append((pb.x, pb.y, pb.z, color[0], color[1], color[2]))
    return rows


class _ClipFrustum:
    """Conservative sphere-vs-frustum test in clip space.

    Precomputes the 7 clip-volume plane functionals (|x|<=w, |y|<=w,
    -w<=z<=w, w>=0) as linear rows plus their spatial norms, so each
    sphere test is 7 dot products. A sphere is only rejected when a plane
    distance provably exceeds the sphere's clip-space radius bound.
    """

    __slots__ = ("rows", "nrms")

    def __init__(self, vp_m: np.ndarray):
        m = vp_m
        combos = (
            m[0] - m[3],   # x - w <= 0
            -m[0] - m[3],  # -x - w <= 0
            m[1] - m[3],   # y - w <= 0
            -m[1] - m[3],  # -y - w <= 0
            m[2] - m[3],   # z - w <= 0
            -m[2] - m[3],  # -z - w <= 0
            -m[3],         # -w <= 0  (w >= 0)
        )
        self.rows = combos
        self.nrms = [float(np.sqrt((r[:3] ** 2).sum())) for r in combos]

    def contains(self, center: Vector3, radius: float) -> bool:
        cx, cy, cz = center.x, center.y, center.z
        for row, nrm in zip(self.rows, self.nrms):
            v = row[0] * cx + row[1] * cy + row[2] * cz + row[3]
            if v > radius * nrm + 1e-9:
                return False
        return True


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
        self.interpolation_alpha = 1.0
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
        # Latest GPU->CPU frame pixels (h, w, 3 uint8) for zero-copy Qt blits.
        self.last_frame_rgb: np.ndarray | None = None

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

    @staticmethod
    def _world_bounds(world_matrix: Matrix4) -> tuple[Vector3, float]:
        """Conservative world-space bounding sphere (center, radius) for culling."""
        m = world_matrix._m
        center = Vector3(float(m[0, 3]), float(m[1, 3]), float(m[2, 3]))
        scale = world_matrix.to_scale()
        radius = max(abs(scale.x), abs(scale.y), abs(scale.z), 0.0) * 1.5 + 0.1
        return center, radius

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

    def _collect_lights(
        self,
        entities: list[Entity],
        shadow_anchor: tuple[Vector3, Vector3] | None = None,
        shadow_map_size: int = 0,
    ) -> tuple[dict | None, list[dict], list[dict]]:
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
                if shadow_anchor is not None:
                    cam_pos, cam_fwd = shadow_anchor
                    center = cam_pos + cam_fwd * (dist * 0.5)
                else:
                    center = Vector3(0.0, 0.0, 0.0)
                # Snap the ortho center to the shadow-map texel grid to reduce shimmer
                if shadow_map_size > 0:
                    texel = dist / float(shadow_map_size)
                    center = Vector3(
                        round(center.x / texel) * texel,
                        round(center.y / texel) * texel,
                        round(center.z / texel) * texel,
                    )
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
        self.last_frame_rgb = None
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
        skinned_entities = [
            e
            for e in entities
            if e.is_visible()
            and e.get_component(SkinnedMeshRenderer) is not None
            and e.get_component(Transform3D) is not None
        ]
        particle_emitters = [
            (e.get_component(ParticleEmitter3D), e.get_component(Transform3D))
            for e in entities
            if e.is_visible()
            and e.get_component(ParticleEmitter3D) is not None
            and e.get_component(Transform3D) is not None
        ]
        has_3d = bool(mesh_entities or skinned_entities or particle_emitters) or any(
            e.get_component(Camera3D) is not None or e.get_component(Transform3D) is not None
            for e in entities
        )
        if not has_3d:
            return

        # World-space UI widgets (UICanvasComponent mode="world" + Transform3D)
        ui3d_entities = [
            e
            for e in entities
            if e.is_visible()
            and e.get_component(Transform3D) is not None
            and resolve_ui_mode(e) == UICanvasComponent.MODE_WORLD
            and measure_ui_entity(e)[0] > 0
        ]

        width, height = self._resolve_target_size()
        views = self.get_camera_views(entities, width, height)

        # Anchor the directional shadow frustum to the primary camera so
        # shadows persist when the viewpoint moves away from the world origin.
        shadow_anchor = None
        shadow_map_size = int(getattr(renderer, "shadow_size", 0) or 0)
        if views:
            primary = views[0]
            vm = primary["view"]._m
            cam_fwd = Vector3(-float(vm[2, 0]), -float(vm[2, 1]), -float(vm[2, 2]))
            cp = primary["camera_pos"]
            shadow_anchor = (Vector3(cp[0], cp[1], cp[2]), cam_fwd)

        dir_light, point_lights, spot_lights = self._collect_lights(
            entities, shadow_anchor=shadow_anchor, shadow_map_size=shadow_map_size
        )
        use_shadows = bool(dir_light is not None and dir_light["cast_shadows"])

        # Single gather pass: resolve components, world matrices, bone palettes
        # and bounding spheres once per frame instead of once per view/draw.
        interp = getattr(self, "interpolation_alpha", 1.0)
        interp_active = interp < 0.999 and self.world is not None

        def _draw_matrix(entity: Entity, tr: Transform3D) -> Matrix4:
            if interp_active:
                state = self.world.get_interpolated_transform3d(entity, interp)
                if state is not None:
                    pos, rot, scale = state
                    return Matrix4.from_trs(pos, rot, scale)
            return tr.world_matrix

        mesh_draws = []
        for entity in mesh_entities:
            mesh = entity.get_component(MeshRenderer)
            if not mesh.visible:
                continue
            tr = entity.get_component(Transform3D)
            wm = _draw_matrix(entity, tr)
            mesh_draws.append((mesh, tr, wm, self._world_bounds(wm)))

        skinned_draws = []
        for entity in skinned_entities:
            skin = entity.get_component(SkinnedMeshRenderer)
            if not skin.visible:
                continue
            bones = self._get_bone_matrices(entity, skin)
            if bones is None:
                continue
            tr = entity.get_component(Transform3D)
            wm = _draw_matrix(entity, tr)
            skinned_draws.append((skin, tr, wm, bones, self._world_bounds(wm)))

        if use_shadows:
            renderer.begin_shadow_pass(dir_light["light_vp"])
            for mesh, tr, wm, _bounds in mesh_draws:
                if not mesh.cast_shadows:
                    continue
                renderer.draw_shadow_mesh(
                    model=wm,
                    primitive=mesh.primitive,
                    mesh_path=mesh.mesh_path,
                    double_sided=mesh.double_sided,
                )

            for skin, tr, wm, bones, _bounds in skinned_draws:
                if skin.cast_shadows:
                    renderer.draw_skinned_shadow_mesh(
                        mesh_path=skin.mesh_path,
                        mesh_name=skin.mesh_name,
                        bone_matrices=bones,
                        model=wm,
                        double_sided=skin.double_sided,
                    )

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

            # Conservative sphere-vs-frustum culling for this view.
            frustum = _ClipFrustum(proj_mat._m @ view_mat._m)

            for mesh, tr, wm, (center, radius) in mesh_draws:
                if not frustum.contains(center, radius):
                    continue
                renderer.draw_mesh(
                    model=wm,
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

            for skin, tr, wm, bones, (center, radius) in skinned_draws:
                if not frustum.contains(center, radius):
                    continue
                renderer.draw_skinned_mesh(
                    model=wm,
                    view=view_mat,
                    proj=proj_mat,
                    mesh_path=skin.mesh_path,
                    mesh_name=skin.mesh_name,
                    bone_matrices=bones,
                    texture_surface=None,
                    color=skin.color,
                    double_sided=skin.double_sided,
                    use_checker_fallback=skin.use_checker_fallback,
                    receive_shadows=skin.receive_shadows,
                )

            # Camera-facing billboard particles (world-space simulation)
            cam_right, cam_up = self._view_basis(view_info)
            for emitter, tr in particle_emitters:
                verts = _build_particle_vertices(emitter)
                if verts is None:
                    continue
                texture = None
                if emitter.texture_path:
                    from core.resources import ResourceManager
                    texture = ResourceManager.load_image(emitter.texture_path)
                renderer.draw_particles(
                    verts,
                    view_mat,
                    proj_mat,
                    cam_right,
                    cam_up,
                    texture_surface=texture,
                    additive=emitter.blend_additive,
                )

            # World-space UI quads (unlit, depth-tested, alpha-blended)
            for ui_entity in ui3d_entities:
                surf = render_ui_entity_surface(ui_entity)
                if surf is None:
                    continue
                quad = build_world_ui_quad(ui_entity)
                if quad is None:
                    continue
                model, _wu, _hu = quad
                renderer.draw_ui_quad(
                    model, view_mat, proj_mat,
                    texture_surface=surf,
                    cache_key=ui_entity,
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
                    # UI entities get bounds matching their actual quad;
                    # screen-space UI is a 2D overlay (boxed by the viewport).
                    if measure_ui_entity(sel)[0] > 0:
                        if resolve_ui_mode(sel) == UICanvasComponent.MODE_WORLD:
                            quad = build_world_ui_quad(sel)
                            if quad is not None:
                                sel_rows.extend(_build_ui_quad_wireframe(quad[0]))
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
            self.last_frame_rgb = renderer.read_fbo_to_surface(self.target_surface)

    def _get_bone_matrices(self, entity: Entity, skin: SkinnedMeshRenderer):
        """Return the bone palette for a skinned entity (animated or bind pose)."""
        asset = skin.get_asset()
        if asset is None:
            return None
        if not asset.is_skinned:
            # Static (non-skinned) glTF: render rigidly via an identity palette.
            # Vertices carry joint index 0 / weight 1, so a single identity bone
            # reproduces the bind pose exactly.
            cached = getattr(skin, "_bind_bones", None)
            if cached is not None:
                return cached
            skin._bind_bones = [Matrix4.identity()]
            return skin._bind_bones
        animator = entity.get_component(Animator3D)
        if animator is not None:
            if not animator.bone_matrices:
                animator.update(0.0)  # ensure palette exists if sim system hasn't run
            bones = animator.bone_matrices
            if bones:
                return bones
        cached = getattr(skin, "_bind_bones", None)
        if cached is not None:
            return cached
        from core.mesh3d import bind_pose_palettes
        palettes = bind_pose_palettes(asset)
        bones = palettes[0] if palettes else None
        if bones is not None:
            skin._bind_bones = bones
        return bones

    @staticmethod
    def _view_basis(view_info: dict) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        """Extract world-space camera right/up vectors for billboarding.

        The first two rows of the view matrix are the camera's right and up
        basis vectors expressed in world space.
        """
        view = view_info["view"]._m
        right = (float(view[0, 0]), float(view[0, 1]), float(view[0, 2]))
        up = (float(view[1, 0]), float(view[1, 1]), float(view[1, 2]))
        return right, up

    def release(self) -> None:
        if self.renderer is not None:
            self.renderer.release()
            self.renderer = None
