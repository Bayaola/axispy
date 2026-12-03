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
from core.ui_raster import (
    build_world_ui_quad,
    get_ui_surface_version,
    measure_ui_entity,
    render_ui_entity_surface,
)

_r3d_sys_logger = get_logger("render3d_system")
_IDENTITY_PALETTE = [Matrix4.identity()]


def _surface_has_alpha(surface) -> bool:
    """Cheaply detect whether a pygame surface may contain transparent pixels.

    A surface with the ``SRCALPHA`` flag is treated as potentially transparent;
    surfaces without it (e.g. converted 24-bit textures) are opaque. This avoids
    a per-pixel scan while still correctly classifying the common PNG-with-alpha
    case.
    """
    if surface is None:
        return False
    try:
        return bool(surface.get_flags() & pygame.SRCALPHA)
    except Exception:
        return False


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
    """Expand live particles into the (N*6, 12) billboard vertex layout via vectorized NumPy."""
    state = getattr(emitter, "_particle_state", None)
    if state is None:
        return None
    count = int(state.get("alive", 0))
    if count <= 0:
        return None

    life = np.maximum(state["life"][:count], 1e-5)
    t = np.clip(state["age"][:count] / life, 0.0, 1.0)
    s0 = state["size0"][:count]
    s1 = state["size1"][:count]
    sizes = s0 + (s1 - s0) * t

    c0 = np.asarray(emitter.start_color, dtype=np.float32) * (1.0 / 255.0)
    c1 = np.asarray(emitter.end_color, dtype=np.float32) * (1.0 / 255.0)
    colors = c0 + (c1 - c0) * t[:, None]

    centers = np.column_stack((state["px"][:count], state["py"][:count], state["pz"][:count]))

    out = np.empty((count * 6, 12), dtype=np.float32)
    out[:, 0:3] = np.repeat(centers, 6, axis=0)
    out[:, 3:7] = np.tile(_PARTICLE_CORNER_UV, (count, 1))
    out[:, 7] = np.repeat(sizes, 6)
    out[:, 8:12] = np.repeat(colors, 6, axis=0)
    return out


def _particle_emitter_bounds(emitter: ParticleEmitter3D) -> tuple[Vector3, float] | None:
    """Conservative world-space bounding sphere for a particle emitter.

    Particles are already simulated in world space, so the bound is computed
    from their live positions once per frame and reused for every camera view.
    """
    particles = getattr(emitter, "_particles", None)
    if not particles:
        return None
    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")
    max_size = 0.0
    for p in particles:
        pos = p.get("pos")
        if pos is None:
            continue
        x, y, z = pos.x, pos.y, pos.z
        if x < min_x: min_x = x
        if x > max_x: max_x = x
        if y < min_y: min_y = y
        if y > max_y: max_y = y
        if z < min_z: min_z = z
        if z > max_z: max_z = z
        life = max(float(p.get("lifetime", 1.0)), 1e-5)
        t = min(1.0, max(0.0, float(p.get("age", 0.0)) / life))
        size = float(p.get("size0", 1.0)) + (float(p.get("size1", 1.0)) - float(p.get("size0", 1.0))) * t
        if size > max_size:
            max_size = size
    if min_x == float("inf"):
        return None
    center = Vector3((min_x + max_x) * 0.5, (min_y + max_y) * 0.5, (min_z + max_z) * 0.5)
    radius = 0.5 * math.sqrt((max_x - min_x) ** 2 + (max_y - min_y) ** 2 + (max_z - min_z) ** 2)
    radius += max_size + 1e-3
    return center, radius


def _ui_quad_bounds(model: Matrix4) -> tuple[Vector3, float]:
    """World-space bounding sphere for a unit UI quad transformed by *model*."""
    pts = [
        model.transform_point(Vector3(cx, cy, 0.0))
        for cx in (-0.5, 0.5)
        for cy in (-0.5, 0.5)
    ]
    cx = sum(p.x for p in pts) * 0.25
    cy = sum(p.y for p in pts) * 0.25
    cz = sum(p.z for p in pts) * 0.25
    radius = max(
        math.sqrt((p.x - cx) ** 2 + (p.y - cy) ** 2 + (p.z - cz) ** 2)
        for p in pts
    ) + 1e-4
    return Vector3(cx, cy, cz), radius


def _within_render_distance(center: Vector3, radius: float, cam_pos, max_dist: float) -> bool:
    """Return True when *center* is within *max_dist* of the camera.

    ``max_dist <= 0`` means unlimited. *cam_pos* may be a ``Vector3`` or an
    ``(x, y, z)`` tuple. The bounding-sphere radius is added to the limit so
    large objects are only culled once their nearest surface is out of range.
    """
    if max_dist <= 0.0:
        return True
    if hasattr(cam_pos, "x"):
        px, py, pz = cam_pos.x, cam_pos.y, cam_pos.z
    else:
        px, py, pz = cam_pos[0], cam_pos[1], cam_pos[2]
    dx = center.x - px
    dy = center.y - py
    dz = center.z - pz
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)
    return dist - radius <= max_dist


_LOD_TYPE = None


def _get_lod_type():
    global _LOD_TYPE
    if _LOD_TYPE is None:
        from core.components.lod import LODGroupComponent
        _LOD_TYPE = LODGroupComponent
    return _LOD_TYPE


def _lod_level_for(entity, distance: float):
    """Return the entity's active LODLevel for a camera distance, or None.

    Only ``"distance"`` mode is resolved here (used by the shadow pass, which
    has no viewport). ``"screen_size"`` mode returns None so shadow casters
    conservatively keep their base settings.
    """
    lod = entity.get_component(_get_lod_type())
    if lod is None or getattr(lod, "mode", "distance") != "distance":
        return None
    try:
        return lod.select(float(distance))
    except Exception:
        return None


def _lod_level_for_view(entity, center, radius: float, cam_pos, view_info):
    """LOD selection for a camera view, honoring the group's ``mode``.

    ``"distance"`` uses world units; ``"screen_size"`` uses the approximate
    on-screen radius in pixels so thresholds can be authored in px.
    """
    lod = entity.get_component(_get_lod_type())
    if lod is None:
        return None, None
    mode = getattr(lod, "mode", "distance")
    dist = _lod_distance(center, cam_pos)
    if mode == "screen_size":
        metric = _screen_size_metric(center, radius, cam_pos, view_info)
    else:
        metric = dist
    try:
        return lod.select(metric), lod
    except Exception:
        return None, lod


def _screen_size_metric(center, radius: float, cam_pos, view_info) -> float:
    """Approximate on-screen radius in pixels for a bounding sphere."""
    cam = view_info.get("camera") if isinstance(view_info, dict) else None
    vh = float(view_info.get("viewport", (0, 0, 1, 1))[3]) if isinstance(view_info, dict) else 1.0
    fov = getattr(cam, "fov", None) if cam is not None else None
    ortho = bool(getattr(cam, "orthographic", False) or getattr(cam, "is_orthographic", False)) if cam is not None else True
    dist = _lod_distance(center, cam_pos)
    if ortho or not fov or dist <= 1e-4:
        # Orthographic/unknown projection: fall back to distance so thresholds
        # still produce stable (if approximate) behavior.
        return dist
    tan_half = math.tan(math.radians(float(fov)) * 0.5)
    if tan_half <= 1e-6:
        return dist
    return (radius / dist) * (vh / (2.0 * tan_half))


def _lod_distance(center, cam_pos) -> float:
    return math.sqrt(
        (center.x - cam_pos[0]) ** 2
        + (center.y - cam_pos[1]) ** 2
        + (center.z - cam_pos[2]) ** 2
    )


def _lod_texture_override(level):
    """Load a LOD level's texture_path override, or None."""
    if level is None or not getattr(level, "texture_path", None):
        return None
    try:
        from core.resources import ResourceManager
        return ResourceManager.load_image(str(level.texture_path))
    except Exception:
        return None


def _mesh_lod_params(mesh, level):
    """Resolve effective draw params for a MeshRenderer + LODLevel."""
    if level is None:
        return None
    tex = _lod_texture_override(level) or mesh.get_texture_surface()
    return {
        "mesh_path": level.mesh_path or mesh.mesh_path,
        "texture_surface": tex,
        "color": level.color if level.color is not None else mesh.color,
        "double_sided": level.double_sided if level.double_sided is not None else mesh.double_sided,
        "receive_shadows": level.receive_shadows if level.receive_shadows is not None else mesh.receive_shadows,
        "cast_shadows": level.cast_shadows if level.cast_shadows is not None else mesh.cast_shadows,
        "mesh_override": bool(level.mesh_path and level.mesh_path != mesh.mesh_path),
        "impostor": bool(getattr(level, "impostor", False)),
    }


def _skinned_lod_params(skin, prim, level):
    """Resolve effective draw params for a SkinnedMeshRenderer prim + LODLevel."""
    tex = _lod_texture_override(level) or skin.get_texture_surface()
    return {
        "texture_surface": tex,
        "color": level.color if level is not None and level.color is not None else skin.color,
        "double_sided": (level.double_sided if level is not None and level.double_sided is not None
                         else bool(skin.double_sided or prim.double_sided)),
        "receive_shadows": (level.receive_shadows if level is not None and level.receive_shadows is not None
                            else skin.receive_shadows),
        "cast_shadows": (level.cast_shadows if level is not None and level.cast_shadows is not None
                         else skin.cast_shadows),
        "impostor": bool(getattr(level, "impostor", False)) if level is not None else False,
    }


def _norm_billboard_color(color) -> tuple:
    """Normalize a 0-255 or 0-1 color tuple to 0-1 floats for billboards."""
    if color is None:
        return (1.0, 1.0, 1.0, 1.0)
    vals = list(color)[:3]
    if len(vals) < 3:
        vals = [1.0, 1.0, 1.0]
    out = [float(v) for v in vals]
    if any(v > 1.0 for v in out):
        out = [v / 255.0 for v in out]
    alpha = 1.0
    if len(color) >= 4:
        a = float(color[3])
        alpha = a / 255.0 if a > 1.0 else a
    return (out[0], out[1], out[2], max(0.0, min(1.0, alpha)))


def _build_billboard_vertices(center, size: float, color=(1.0, 1.0, 1.0, 1.0)) -> np.ndarray:
    """Single camera-facing billboard in the (6, 12) particle vertex layout."""
    out = np.zeros((6, 12), dtype=np.float32)
    out[:, 0] = float(center.x)
    out[:, 1] = float(center.y)
    out[:, 2] = float(center.z)
    corners = _PARTICLE_CORNER_UV
    out[:, 3:5] = corners[:, 0:2]
    out[:, 5:7] = corners[:, 2:4]
    out[:, 7] = float(size)
    out[:, 8:12] = color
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
        self.viewport_rect: tuple[int, int, int, int] | None = None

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
        # When False, skip compositing the FBO into target_surface after
        # readback (the RGB array is still produced). The editor viewport
        # sets this when it knows no CPU overlays will be drawn on top.
        self.blit_frame_to_surface: bool = True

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

    def _world_bounds(
        self,
        world_matrix: Matrix4,
        local_bounds: tuple[float, float, float, float] | None = None,
        inflate: float = 1.0,
    ) -> tuple[Vector3, float]:
        """World-space bounding sphere (center, radius) for frustum culling.

        When *local_bounds* (cx, cy, cz, r in mesh local space) is supplied, the
        center is transformed by the world matrix and the radius is scaled by
        the largest world-space column-norm of the upper 3x3 (a conservative
        upper bound for non-uniform scale). *inflate* expands the radius (used
        for skinned meshes whose vertices can move outside the bind-pose sphere
        during animation). Falls back to a unit-sphere heuristic when no local
        bounds are available.
        """
        m = world_matrix._m
        if local_bounds is not None:
            lx, ly, lz, lr = local_bounds
            wx = float(m[0, 0] * lx + m[0, 1] * ly + m[0, 2] * lz + m[0, 3])
            wy = float(m[1, 0] * lx + m[1, 1] * ly + m[1, 2] * lz + m[1, 3])
            wz = float(m[2, 0] * lx + m[2, 1] * ly + m[2, 2] * lz + m[2, 3])
            center = Vector3(wx, wy, wz)
            sx = float(np.sqrt(m[0, 0] ** 2 + m[1, 0] ** 2 + m[2, 0] ** 2))
            sy = float(np.sqrt(m[0, 1] ** 2 + m[1, 1] ** 2 + m[2, 1] ** 2))
            sz = float(np.sqrt(m[0, 2] ** 2 + m[1, 2] ** 2 + m[2, 2] ** 2))
            radius = lr * max(sx, sy, sz, 0.0) * inflate
        else:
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
        if self.viewport_rect is not None:
            base_x, base_y, base_w, base_h = self.viewport_rect
            base_x = int(base_x)
            base_y = int(base_y)
            base_w = max(1, int(base_w))
            base_h = max(1, int(base_h))
        else:
            base_x, base_y, base_w, base_h = 0, 0, max(1, int(width)), max(1, int(height))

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
                vx = base_x + int(cam.viewport_x * base_w)
                vy = base_y + int(cam.viewport_y * base_h)
                vw = max(1, int(cam.viewport_width * base_w))
                vh = max(1, int(cam.viewport_height * base_h))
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
            aspect = base_w / max(1, base_h)
            views.append(
                {
                    "camera": None,
                    "viewport": (base_x, base_y, base_w, base_h),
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
        shadow_max_render_distance = 0.0
        shadow_map_size = int(getattr(renderer, "shadow_size", 0) or 0)
        if views:
            primary = views[0]
            primary_cam = primary.get("camera")
            if primary_cam is not None:
                shadow_max_render_distance = max(
                    0.0, float(getattr(primary_cam, "max_render_distance", 0.0) or 0.0)
                )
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
                    m = Matrix4.from_trs(pos, rot, scale)
                else:
                    m = tr.world_matrix
            else:
                m = tr.world_matrix
            # The pivot is the point of the entity's local volume placed at
            # ``position``. Offset the mesh so its volume center sits on the
            # pivot (transform position). Meshes already centered at the local
            # origin are unaffected (bounds center is (0, 0, 0)).
            mesh = entity.get_component(MeshRenderer)
            if mesh is not None:
                bounds = renderer.get_mesh_bounds(mesh.primitive, mesh.mesh_path)
                if bounds is not None:
                    m = m * Matrix4.translation(-float(bounds[0]), -float(bounds[1]), -float(bounds[2]))
            return m

        mesh_draws = []
        for entity in mesh_entities:
            mesh = entity.get_component(MeshRenderer)
            if not mesh.visible:
                continue
            tr = entity.get_component(Transform3D)
            wm = _draw_matrix(entity, tr)
            local_bounds = renderer.get_mesh_bounds(mesh.primitive, mesh.mesh_path)
            mesh_draws.append((mesh, tr, wm, self._world_bounds(wm, local_bounds), entity))

        skinned_draws = []
        for entity in skinned_entities:
            skin = entity.get_component(SkinnedMeshRenderer)
            if not skin.visible:
                continue
            asset = skin.get_asset()
            if asset is None:
                continue
            tr = entity.get_component(Transform3D)
            wm = _draw_matrix(entity, tr)
            instances = asset.iter_render_instances(skin.mesh_name)
            if not instances:
                continue
            animator = entity.get_component(Animator3D)
            if animator is not None and asset.clips and not animator.world_matrices and not animator.bone_matrices:
                animator.update(0.0)
            anim_worlds = animator.world_matrices if animator is not None else None
            bind_worlds = asset.bind_world_mats
            for node_idx, skin_idx, prim in instances:
                if skin_idx is not None:
                    bones = self._get_bone_matrices(entity, skin, skin_index=skin_idx)
                    if bones is None:
                        continue
                    node_wm = wm
                    bone_key = self._bone_cache_key(skin.entity, skin_idx)
                    inflate = 1.5
                else:
                    bones = _IDENTITY_PALETTE
                    bone_key = ("identity",)
                    inflate = 1.0
                    if node_idx is not None and anim_worlds and node_idx < len(anim_worlds):
                        node_wm = wm * anim_worlds[node_idx]
                    elif node_idx is not None and node_idx < len(bind_worlds):
                        node_wm = wm * Matrix4(bind_worlds[node_idx])
                    else:
                        node_wm = wm
                local_bounds = renderer.get_skinned_mesh_bounds(skin.mesh_path, prim.key)
                skinned_draws.append(
                    (skin, tr, node_wm, bones, prim, bone_key,
                     self._world_bounds(node_wm, local_bounds, inflate=inflate), entity)
                )

        # Per-frame bounds for emitters and world-space UI so each camera view
        # can frustum-cull before rasterizing/uploading/drawing.
        particle_draws = []
        for emitter, _tr in particle_emitters:
            bounds = _particle_emitter_bounds(emitter)
            if bounds is not None:
                particle_draws.append((emitter, bounds[0], bounds[1]))

        ui3d_draws = []
        for ui_entity in ui3d_entities:
            quad = build_world_ui_quad(ui_entity)
            if quad is None:
                continue
            ui3d_draws.append((ui_entity, quad[0], *_ui_quad_bounds(quad[0])))

        if use_shadows:
            # Culling against the light frustum skips casters that can't
            # contribute to the shadow map (outside shadow_distance or view).
            light_frustum = _ClipFrustum(dir_light["light_vp"]._m)
            renderer.begin_shadow_pass(dir_light["light_vp"])
            shadow_cam = shadow_anchor[0] if shadow_anchor is not None else None
            for mesh, tr, wm, (center, radius), entity in mesh_draws:
                if not mesh.cast_shadows:
                    continue
                if not light_frustum.contains(center, radius):
                    continue
                if shadow_cam is not None:
                    sdist = _lod_distance(center, shadow_cam)
                    level = _lod_level_for(entity, sdist)
                    if level is not None and (level.visible is False or getattr(level, "impostor", False)):
                        continue
                    eff = _mesh_lod_params(mesh, level)
                    if eff is not None and eff["cast_shadows"] is False:
                        continue
                    if (shadow_max_render_distance > 0.0
                            and not _within_render_distance(center, radius, shadow_cam, shadow_max_render_distance)):
                        continue
                else:
                    eff = None
                renderer.draw_shadow_mesh(
                    model=wm,
                    primitive=mesh.primitive,
                    mesh_path=mesh.mesh_path if eff is None else eff["mesh_path"],
                    double_sided=mesh.double_sided if eff is None else eff["double_sided"],
                )

            for skin, tr, wm, bones, prim, bone_key, (center, radius), entity in skinned_draws:
                if not skin.cast_shadows or prim.alpha_mode == "BLEND":
                    continue
                if not light_frustum.contains(center, radius):
                    continue
                if shadow_cam is not None:
                    sdist = _lod_distance(center, shadow_cam)
                    level = _lod_level_for(entity, sdist)
                    if level is not None and (level.visible is False or getattr(level, "impostor", False)):
                        continue
                    eff = _skinned_lod_params(skin, prim, level)
                    if eff["cast_shadows"] is False:
                        continue
                    if (shadow_max_render_distance > 0.0
                            and not _within_render_distance(center, radius, shadow_cam, shadow_max_render_distance)):
                        continue
                else:
                    eff = None
                renderer.draw_skinned_shadow_mesh(
                    mesh_path=skin.mesh_path,
                    mesh_name=prim.key,
                    bone_matrices=bones,
                    model=wm,
                    double_sided=bool(skin.double_sided or prim.double_sided) if eff is None else eff["double_sided"],
                    bone_cache_key=bone_key,
                )

        # Rasterize world-space UI surfaces once per frame (not per camera view).
        ui3d_surfs = {}
        for ui_entity, _ui_model, _ui_center, _ui_radius in ui3d_draws:
            surf = render_ui_entity_surface(ui_entity)
            if surf is not None:
                ui3d_surfs[id(ui_entity)] = (surf, get_ui_surface_version(ui_entity))

        primary_clear = views[0]["clear_color"] if views else self.clear_color
        has_subrect = (
            self.viewport_rect is not None
            and tuple(int(v) for v in self.viewport_rect) != (0, 0, width, height)
        )
        if has_subrect:
            renderer.begin_target(width, height, clear_color=(0, 0, 0, 255), use_fbo=self.use_fbo)
            px, py, pw, ph = (int(v) for v in self.viewport_rect)
            gl_py = height - (py + ph)
            sx0 = max(0, px)
            sy0 = max(0, gl_py)
            sx1 = min(width, px + pw)
            sy1 = min(height, gl_py + ph)
            renderer.set_scissor((sx0, sy0, max(0, sx1 - sx0), max(0, sy1 - sy0)))
            renderer.clear_target(primary_clear)
        else:
            renderer.begin_target(width, height, clear_color=primary_clear, use_fbo=self.use_fbo)

        for view_info in views:
            vx, vy, vw, vh = view_info["viewport"]
            gl_y = height - (vy + vh)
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

            # View/projection and fixed texture units are constant for the whole
            # view; set them once instead of on every draw call.
            renderer.set_view_projection(view_mat, proj_mat)

            # Conservative sphere-vs-frustum culling for this view.
            frustum = _ClipFrustum(proj_mat._m @ view_mat._m)
            cam_pos = view_info["camera_pos"]
            view_cam = view_info.get("camera")
            max_render_distance = (
                max(0.0, float(getattr(view_cam, "max_render_distance", 0.0) or 0.0))
                if view_cam is not None else 0.0
            )

            # Split opaque and transparent meshes. Opaque draws first (depth
            # writes on), then transparent sorted back-to-front (depth writes
            # off) so alpha compositing is correct.
            cam_right, cam_up = self._view_basis(view_info)
            opaque_meshes = []
            transparent_meshes = []
            for mesh, tr, wm, (center, radius), entity in mesh_draws:
                level, _lod = _lod_level_for_view(entity, center, radius, cam_pos, view_info)
                if level is not None and level.visible is False:
                    continue
                eff = _mesh_lod_params(mesh, level)
                cull_center, cull_radius = center, float(radius)
                if eff is not None and eff["mesh_override"]:
                    # Per-level bounds: the swapped-in LOD mesh gets its own
                    # bounding sphere instead of the inflated base-mesh one.
                    lb = renderer.get_mesh_bounds(mesh.primitive, eff["mesh_path"])
                    if lb is not None:
                        cull_center, cull_radius = self._world_bounds(wm, lb)
                if not _within_render_distance(cull_center, cull_radius, cam_pos, max_render_distance):
                    continue
                if not frustum.contains(cull_center, cull_radius):
                    continue
                if eff is not None:
                    eff["cull_center"] = cull_center
                    eff["cull_radius"] = cull_radius
                entry = (mesh, tr, wm, cull_center, eff)
                tex = eff["texture_surface"] if eff is not None else mesh.get_texture_surface()
                if (eff is not None and eff.get("impostor")) or _surface_has_alpha(tex):
                    transparent_meshes.append(entry)
                else:
                    opaque_meshes.append(entry)

            if len(opaque_meshes) > 1:
                opaque_meshes.sort(
                    key=lambda e: (
                        ((e[4]["mesh_path"] if e[4] is not None else e[0].mesh_path) or e[0].primitive or ""),
                        id(e[4]["texture_surface"] if e[4] is not None else e[0].get_texture_surface()),
                    )
                )

            for mesh, tr, wm, _center, eff in opaque_meshes:
                if eff is not None and eff.get("impostor"):
                    verts = _build_billboard_vertices(
                        eff.get("cull_center", _center),
                        max(eff.get("cull_radius", 1.0), 1e-3),
                        _norm_billboard_color(eff["color"]),
                    )
                    renderer.draw_particles(
                        verts, view_mat, proj_mat, cam_right, cam_up,
                        texture_surface=eff["texture_surface"], additive=False,
                    )
                    continue
                renderer.draw_mesh(
                    model=wm,
                    view=view_mat,
                    proj=proj_mat,
                    primitive=mesh.primitive,
                    mesh_path=mesh.mesh_path if eff is None else eff["mesh_path"],
                    texture_surface=mesh.get_texture_surface() if eff is None else eff["texture_surface"],
                    color=mesh.color if eff is None else eff["color"],
                    double_sided=mesh.double_sided if eff is None else eff["double_sided"],
                    use_checker_fallback=mesh.use_checker_fallback,
                    receive_shadows=mesh.receive_shadows if eff is None else eff["receive_shadows"],
                    transparent=False,
                )

            if transparent_meshes:
                # Back-to-front by distance from camera.
                transparent_meshes.sort(
                    key=lambda e: -(
                        (e[3].x - cam_pos[0]) ** 2
                        + (e[3].y - cam_pos[1]) ** 2
                        + (e[3].z - cam_pos[2]) ** 2
                    )
                )
                for mesh, tr, wm, _center, eff in transparent_meshes:
                    if eff is not None and eff.get("impostor"):
                        verts = _build_billboard_vertices(
                            eff.get("cull_center", _center),
                            max(eff.get("cull_radius", 1.0), 1e-3),
                            _norm_billboard_color(eff["color"]),
                        )
                        renderer.draw_particles(
                            verts, view_mat, proj_mat, cam_right, cam_up,
                            texture_surface=eff["texture_surface"], additive=False,
                        )
                        continue
                    renderer.draw_mesh(
                        model=wm,
                        view=view_mat,
                        proj=proj_mat,
                        primitive=mesh.primitive,
                        mesh_path=mesh.mesh_path if eff is None else eff["mesh_path"],
                        texture_surface=mesh.get_texture_surface() if eff is None else eff["texture_surface"],
                        color=mesh.color if eff is None else eff["color"],
                        double_sided=mesh.double_sided if eff is None else eff["double_sided"],
                        use_checker_fallback=mesh.use_checker_fallback,
                        receive_shadows=mesh.receive_shadows if eff is None else eff["receive_shadows"],
                        transparent=True,
                    )

            opaque_skins = []
            transparent_skins = []
            for skin, tr, wm, bones, prim, bone_key, (center, radius), entity in skinned_draws:
                level, _lod = _lod_level_for_view(entity, center, radius, cam_pos, view_info)
                if level is not None and level.visible is False:
                    continue
                if not _within_render_distance(center, radius, cam_pos, max_render_distance):
                    continue
                if not frustum.contains(center, radius):
                    continue
                eff = _skinned_lod_params(skin, prim, level)
                eff["cull_center"] = center
                eff["cull_radius"] = float(radius)
                entry = (skin, tr, wm, bones, prim, bone_key, center, eff)
                if eff.get("impostor") or prim.alpha_mode == "BLEND" or _surface_has_alpha(eff["texture_surface"]):
                    transparent_skins.append(entry)
                else:
                    opaque_skins.append(entry)

            for skin, tr, wm, bones, prim, bone_key, _center, eff in opaque_skins:
                if eff.get("impostor"):
                    verts = _build_billboard_vertices(
                        eff.get("cull_center", _center),
                        max(eff.get("cull_radius", 1.0), 1e-3),
                        _norm_billboard_color(eff["color"]),
                    )
                    renderer.draw_particles(
                        verts, view_mat, proj_mat, cam_right, cam_up,
                        texture_surface=eff["texture_surface"], additive=False,
                    )
                    continue
                renderer.draw_skinned_mesh(
                    model=wm,
                    view=view_mat,
                    proj=proj_mat,
                    mesh_path=skin.mesh_path,
                    mesh_name=prim.key,
                    bone_matrices=bones,
                    texture_surface=eff["texture_surface"],
                    color=eff["color"],
                    double_sided=eff["double_sided"],
                    use_checker_fallback=skin.use_checker_fallback,
                    receive_shadows=eff["receive_shadows"],
                    transparent=False,
                    bone_cache_key=bone_key,
                )

            if transparent_skins:
                transparent_skins.sort(
                    key=lambda e: -(
                        (e[6].x - cam_pos[0]) ** 2
                        + (e[6].y - cam_pos[1]) ** 2
                        + (e[6].z - cam_pos[2]) ** 2
                    )
                )
                for skin, tr, wm, bones, prim, bone_key, _center, eff in transparent_skins:
                    if eff.get("impostor"):
                        verts = _build_billboard_vertices(
                            eff.get("cull_center", _center),
                            max(eff.get("cull_radius", 1.0), 1e-3),
                            _norm_billboard_color(eff["color"]),
                        )
                        renderer.draw_particles(
                            verts, view_mat, proj_mat, cam_right, cam_up,
                            texture_surface=eff["texture_surface"], additive=False,
                        )
                        continue
                    renderer.draw_skinned_mesh(
                        model=wm,
                        view=view_mat,
                        proj=proj_mat,
                        mesh_path=skin.mesh_path,
                        mesh_name=prim.key,
                        bone_matrices=bones,
                        texture_surface=eff["texture_surface"],
                        color=eff["color"],
                        double_sided=eff["double_sided"],
                        use_checker_fallback=skin.use_checker_fallback,
                        receive_shadows=eff["receive_shadows"],
                        transparent=True,
                        bone_cache_key=bone_key,
                    )

            # Camera-facing billboard particles (world-space simulation)
            cam_right, cam_up = self._view_basis(view_info)
            for emitter, p_center, p_radius in particle_draws:
                if not _within_render_distance(p_center, p_radius, cam_pos, max_render_distance):
                    continue
                if not frustum.contains(p_center, p_radius):
                    continue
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
            for ui_entity, ui_model, ui_center, ui_radius in ui3d_draws:
                if not _within_render_distance(ui_center, ui_radius, cam_pos, max_render_distance):
                    continue
                if not frustum.contains(ui_center, ui_radius):
                    continue
                ui_entry = ui3d_surfs.get(id(ui_entity))
                if ui_entry is None:
                    continue
                surf, ui_ver = ui_entry
                renderer.draw_ui_quad(
                    ui_model, view_mat, proj_mat,
                    texture_surface=surf,
                    cache_key=ui_entity,
                    version=ui_ver,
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

        if has_subrect:
            renderer.set_scissor(None)

        if self.use_fbo and self.target_surface is not None:
            self.last_frame_rgb = renderer.read_fbo_to_surface(
                self.target_surface, blit=self.blit_frame_to_surface
            )

    def _get_bone_matrices(
        self, entity: Entity, skin: SkinnedMeshRenderer, skin_index: int = 0
    ):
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
            bones = animator.get_bone_palette(skin_index)
            if bones:
                return bones
        cached_palettes = getattr(skin, "_bind_palettes", None)
        if cached_palettes is None:
            from core.mesh3d import bind_pose_palettes
            cached_palettes = bind_pose_palettes(asset)
            skin._bind_palettes = cached_palettes
        if 0 <= skin_index < len(cached_palettes):
            return cached_palettes[skin_index]
        return cached_palettes[0] if cached_palettes else None

    def _bone_cache_key(self, entity: Entity, skin_index: int = 0):
        """Return a stable bone-palette cache key, or None for animated meshes.

        Static/bind-pose skinned meshes reuse the same palette every frame, so
        the packed bytes are cached once. Animated meshes (Animator3D playing)
        change bones every frame and get ``None`` to avoid poisoning the cache
        with one-shot keys.
        """
        if entity is None:
            return None
        animator = entity.get_component(Animator3D)
        if animator is not None and animator.is_playing:
            return None
        return ("bind", entity.id, skin_index)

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
