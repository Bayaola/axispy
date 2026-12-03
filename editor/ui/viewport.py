import pygame
import math
import time
import numpy as np
from types import SimpleNamespace
from PyQt6.QtWidgets import QWidget, QPushButton, QVBoxLayout, QHBoxLayout, QLabel
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtCore import QTimer, Qt, pyqtSignal, QSize
import qtawesome as qta
from core.scene import Scene
from core.systems import (
    RenderSystem, Render3DSystem, AnimationSystem, ParticleSystem,
    Animation3DSystem, Particle3DSystem,
)
from core.systems.physics_system import PhysicsSystem
from core.systems.physics3d_system import Physics3DSystem
from core.systems.script_system import ScriptSystem
from core.systems.audio_system import AudioSystem
from core.systems.network_system import NetworkSystem
from core.systems.steering_system import SteeringSystem
from core.systems.ui_render_system import UIRenderSystem
from core.systems.ui_system import UISystem
from core.components.ui import UICanvasComponent, resolve_ui_mode
from core.ui_raster import measure_ui_entity, build_world_ui_quad
from core.systems.timer_system import TimerSystem
from core.systems.event_dispatch_system import EventDispatchSystem
from core.systems.lighting_system import LightingSystem
from core.serializer import SceneSerializer
from core.components import (
    Transform, Transform3D, CameraComponent, Camera3D, MeshRenderer,
    DirectionalLight3D, PointLight3D, SpotLight3D, SkinnedMeshRenderer,
    SpriteRenderer, BoxCollider2D, CircleCollider2D, PolygonCollider2D, TilemapComponent,
)
from core.components.light import PointLight2D, SpotLight2D, LightOccluder2D
from core.math3d import Matrix4, Ray
from core.vector import Vector2, Vector3
from core.input import Input
from core.input_map import InputMap
from editor.ui.gizmo import Gizmo, ScreenSpaceGizmo
from editor.ui.gizmo3d import Gizmo3D
from editor.ui.scene_icons import SceneIconOverlay
from editor.undo_manager import (
    TransformCommand, Transform3DCommand, DeleteEntitiesCommand,
    PropertyChangeCommand, MultiPropertyChangeCommand, TilemapEditCommand,
)


_QT_KEY_MAP = {
    Qt.Key.Key_Space.value: pygame.K_SPACE,
    Qt.Key.Key_Return.value: pygame.K_RETURN,
    Qt.Key.Key_Enter.value: pygame.K_RETURN,
    Qt.Key.Key_Escape.value: pygame.K_ESCAPE,
    Qt.Key.Key_Tab.value: pygame.K_TAB,
    Qt.Key.Key_Backspace.value: pygame.K_BACKSPACE,
    Qt.Key.Key_Delete.value: pygame.K_DELETE,
    Qt.Key.Key_Left.value: pygame.K_LEFT,
    Qt.Key.Key_Right.value: pygame.K_RIGHT,
    Qt.Key.Key_Up.value: pygame.K_UP,
    Qt.Key.Key_Down.value: pygame.K_DOWN,
    Qt.Key.Key_Shift.value: pygame.K_LSHIFT,
    Qt.Key.Key_Control.value: pygame.K_LCTRL,
    Qt.Key.Key_Alt.value: pygame.K_LALT,
    Qt.Key.Key_Home.value: pygame.K_HOME,
    Qt.Key.Key_End.value: pygame.K_END,
    Qt.Key.Key_PageUp.value: pygame.K_PAGEUP,
    Qt.Key.Key_PageDown.value: pygame.K_PAGEDOWN,
    Qt.Key.Key_Insert.value: pygame.K_INSERT,
    Qt.Key.Key_Minus.value: pygame.K_MINUS,
    Qt.Key.Key_Equal.value: pygame.K_EQUALS,
    Qt.Key.Key_BracketLeft.value: pygame.K_LEFTBRACKET,
    Qt.Key.Key_BracketRight.value: pygame.K_RIGHTBRACKET,
    Qt.Key.Key_Semicolon.value: pygame.K_SEMICOLON,
    Qt.Key.Key_Apostrophe.value: pygame.K_QUOTE,
    Qt.Key.Key_Comma.value: pygame.K_COMMA,
    Qt.Key.Key_Period.value: pygame.K_PERIOD,
    Qt.Key.Key_Slash.value: pygame.K_SLASH,
    Qt.Key.Key_Backslash.value: pygame.K_BACKSLASH,
    Qt.Key.Key_F1.value: pygame.K_F1,
    Qt.Key.Key_F2.value: pygame.K_F2,
    Qt.Key.Key_F3.value: pygame.K_F3,
    Qt.Key.Key_F4.value: pygame.K_F4,
    Qt.Key.Key_F5.value: pygame.K_F5,
    Qt.Key.Key_F6.value: pygame.K_F6,
    Qt.Key.Key_F7.value: pygame.K_F7,
    Qt.Key.Key_F8.value: pygame.K_F8,
    Qt.Key.Key_F9.value: pygame.K_F9,
    Qt.Key.Key_F10.value: pygame.K_F10,
    Qt.Key.Key_F11.value: pygame.K_F11,
    Qt.Key.Key_F12.value: pygame.K_F12,
}


def _qt_key_to_pygame(qt_key: int) -> int | None:
    """Map a Qt key constant to a pygame key code."""
    mapped = _QT_KEY_MAP.get(qt_key)
    if mapped is not None:
        return mapped
    if Qt.Key.Key_A.value <= qt_key <= Qt.Key.Key_Z.value:
        return pygame.K_a + (qt_key - Qt.Key.Key_A.value)
    if Qt.Key.Key_0.value <= qt_key <= Qt.Key.Key_9.value:
        return pygame.K_0 + (qt_key - Qt.Key.Key_0.value)
    return None


class _ViewportInputProvider:
    """Bridges PyQt widget keyboard/mouse events to core.input.Input during PIE."""

    def __init__(self, viewport: 'PygameViewport'):
        self._vp = viewport
        self._events: list = []

    def update(self, accumulate: bool = False):
        if accumulate:
            self._events.extend(self._vp._pie_event_queue)
        else:
            self._events = list(self._vp._pie_event_queue)
        self._vp._pie_event_queue.clear()

    def consume_step(self):
        self._events.clear()

    def get_events(self):
        return list(self._events)

    def get_key(self, key_code):
        return key_code in self._vp._pie_pressed_keys

    def get_mouse_button(self, button_index):
        if 0 <= button_index < len(self._vp._pie_mouse_buttons):
            return self._vp._pie_mouse_buttons[button_index]
        return False

    def get_mouse_position(self):
        return self._vp._pie_mouse_pos

    def get_game_mouse_position(self):
        wx, wy = self._vp._pie_mouse_pos
        mapped = self._vp._map_pie_mouse_pos(wx, wy)
        return mapped if mapped is not None else (-99999, -99999)

    def reset(self):
        self._events.clear()

class PygameViewport(QWidget):
    entity_modified = pyqtSignal(object)
    entity_selected = pyqtSignal(object)
    entity_deleted = pyqtSignal(object)
    model_drop_requested = pyqtSignal(str, float, float)

    def __init__(self, scene: Scene, parent=None, project_config: dict | None = None):
        super().__init__(parent)
        self.scene = scene
        self.setAcceptDrops(True)
        self.project_config = project_config or {}
        self.setMinimumSize(320, 240)
        self.bg_color = (33, 33, 33)
        self.game_resolution = (800, 600)  # Default, will be updated by load_project_settings
        
        # Accept focus so we can receive key events (Delete, Escape)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        
        # Initialize pygame explicitly for off-screen rendering
        if not pygame.get_init():
            pygame.init()
            
        self.surface = pygame.Surface((320, 240))
        self.physics_system = PhysicsSystem()
        self.animation_system = AnimationSystem()
        self.particle_system = ParticleSystem()
        self.animation3d_system = Animation3DSystem()
        self.particle3d_system = Particle3DSystem()
        self.ui_system = UISystem()
        self.render_system = RenderSystem(self.surface)
        self.ui_render_system = UIRenderSystem(self.render_system)
        self.ui_system.viewport_size = self.surface.get_size()
        self.render_system.use_camera_components = False
        self.render3d_system = Render3DSystem(target_surface=self.surface, use_fbo=True)
        self.render3d_system.use_camera_components = False
        self.lighting_system = LightingSystem(self.surface, self.project_config)
        self.lighting_system.enabled = True
        
        # Shadow preview settings
        self.shadow_extend = 2000  # Default, will be updated from project config
        self._update_shadow_extend_from_config()
        
        # Gizmo
        self.gizmo = Gizmo()
        self.gizmo3d = Gizmo3D()
        self.screen_gizmo = ScreenSpaceGizmo()

        # Editor icons for helper entities (cameras, lights, sounds, ...)
        self.icon_overlay = SceneIconOverlay()
        
        # Use a QTimer to simulate the game loop for the editor preview
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_frame)
        self.timer.start(16)  # ~60 FPS
        
        # Interaction variables
        self.dragging = False
        self.selected_entities = []
        self.transform_start_states = []
        self.gizmo_interaction_active = False
        self.physics_debug_mode = False
        self.collider_drag_state = None
        self.collider_handle_size = 18
        self.collider_handle_min_screen_distance = 88
        self.polygon_point_add_entity = None
        self._occ_point_add_entity = None  # LightOccluder2D polygon point add mode
        self._hovered_icon_entity = None  # Entity whose icon is hidden while hovered
        
        # Camera
        self.camera_x = 0.0
        self.camera_y = 0.0
        self.camera_zoom = 1.0
        self.panning = False
        self.last_mouse_pos = None

        # Marquee (rectangle) selection state — set when left-press lands on
        # empty space; Ctrl at press time makes the result additive.
        self._marquee_start = None
        self._marquee_rect = None
        self._marquee_ctrl = False

        # 3D editor orbit / fly camera
        self._orbit_yaw = 35.0
        self._orbit_pitch = 22.0
        self._orbit_distance = 4.2
        self._orbit_target = Vector3(0.0, 0.0, 0.0)
        self._fly_keys: set[int] = set()
        self._right_mouse_held: bool = False
        self._pick_tri_cache: dict = {}
        self._sync_editor_camera_3d()
        self.render3d_system.show_editor_grid = True

        # Enable mouse tracking to receive mouse move events even without button press
        self.setMouseTracking(True)

        # Play-in-editor state (P11-10)
        self.simulating = False
        self._saved_scene_json: str | None = None
        self._sim_physics_system: PhysicsSystem | None = None
        self._sim_script_system: ScriptSystem | None = None
        self._sim_audio_system: AudioSystem | None = None
        self._sim_network_system: NetworkSystem | None = None
        self._sim_steering_system: SteeringSystem | None = None
        self._sim_timer_system: TimerSystem | None = None
        self._sim_event_dispatch: EventDispatchSystem | None = None
        self._sim_accumulator: float = 0.0
        self._sim_fixed_dt: float = 1.0 / 60.0
        self._pie_pressed_keys: set[int] = set()
        self._pie_mouse_buttons: list[bool] = [False, False, False]
        self._pie_mouse_pos: tuple[float, float] = (0.0, 0.0)
        self._pie_event_queue: list = []
        self._pie_input_provider = _ViewportInputProvider(self)
        self._pie_input_pending_step: bool = False
        self._dirty: bool = True
        # True when CPU-side overlays (gizmo, selection, icons, UI) were drawn
        # onto self.surface after the 3D FBO readback — paintEvent must then
        # use the surface pixels, not the stale last_frame_rgb buffer.
        self._cpu_overlay_drawn: bool = False

        # Tilemap edit state
        self.tilemap_edit_mode = False
        self.tilemap_tool = "paint"
        self.tilemap_selected_tile = 1
        self.tilemap_active_layer = 0
        self.tilemap_entity = None  # Direct reference when using component UI
        self._tilemap_stroke_changes = None  # dict[(x,y)] = (old,new)
        self._tilemap_rect_start = None  # (tx, ty)

        self.setup_ui()
        self.bind_scene(self.scene)

    # --- Tilemap editor API (called by MainWindow dock) ---

    def mark_dirty(self):
        """Mark the viewport dirty so it re-renders on the next frame."""
        self._dirty = True

    def _map_pie_mouse_pos(self, wx: float, wy: float):
        w, h = self.surface.get_size()
        if w <= 0 or h <= 0:
            return None
        if wx < 0 or wy < 0 or wx >= w or wy >= h:
            return None
        return (wx, wy)

    def set_tilemap_edit_mode(self, enabled: bool):
        self.tilemap_edit_mode = bool(enabled)
        if not self.tilemap_edit_mode:
            self._tilemap_stroke_changes = None
            self._tilemap_rect_start = None
        self.mark_dirty()

    def set_tilemap_tool(self, tool_name: str):
        self.tilemap_tool = str(tool_name or "paint")
        self.mark_dirty()

    def set_tilemap_selected_tile(self, tile_id: int):
        try:
            self.tilemap_selected_tile = int(tile_id)
        except (ValueError, TypeError):
            self.tilemap_selected_tile = 1
        self.mark_dirty()

    def set_tilemap_entity(self, entity):
        """Set the tilemap entity for editing (used by component UI)"""
        self.tilemap_entity = entity
        self.mark_dirty()

    def set_tilemap_active_layer(self, layer_index: int):
        try:
            self.tilemap_active_layer = max(0, int(layer_index))
        except (ValueError, TypeError):
            self.tilemap_active_layer = 0
        self.mark_dirty()

    def _is_3d_scene(self) -> bool:
        if not self.scene or not self.scene.world:
            return False
        if getattr(self.scene, "dimension", "2d") == "3d":
            return True
        cache = getattr(self.scene.world, "_component_cache", {})
        return bool(
            cache.get(MeshRenderer)
            or cache.get(Camera3D)
            or cache.get(Transform3D)
            or cache.get(DirectionalLight3D)
            or cache.get(PointLight3D)
            or cache.get(SpotLight3D)
        )

    def _get_editor_camera_3d_matrices(self) -> tuple[Matrix4, Matrix4, Vector3, int, int]:
        w, h = self.surface.get_size()
        w = max(1, int(w))
        h = max(1, int(h))
        eye = self.render3d_system.editor_eye.copy()
        target = self.render3d_system.editor_target.copy()
        up = self.render3d_system.editor_up.copy()
        view = Matrix4.look_at(eye, target, up)
        proj = Matrix4.perspective(
            self.render3d_system.editor_fov,
            w / max(1, h),
            self.render3d_system.editor_near,
            self.render3d_system.editor_far,
        )
        return view, proj, eye, w, h

    def _get_pick_triangles(self, mesh, skin=None) -> np.ndarray | None:
        """Return cached local-space pick triangles (T,3,3) for a mesh component."""
        if skin is not None:
            key = ("skin", skin.mesh_path or "", skin.mesh_name or "")
        else:
            key = ("mesh", mesh.primitive or "cube", mesh.mesh_path or "")
        if key in self._pick_tri_cache:
            return self._pick_tri_cache[key]
        tris = None
        try:
            if skin is not None:
                asset = skin.get_asset()
                if asset is not None:
                    tris = asset.get_pick_triangles(skin.mesh_name)
            else:
                from core.gpu_3d_renderer import get_mesh_pick_triangles
                tris = get_mesh_pick_triangles(
                    primitive=mesh.primitive, mesh_path=mesh.mesh_path
                )
        except Exception:
            tris = None
        self._pick_tri_cache[key] = tris
        return tris

    def _ray_triangle_hit(
        self,
        ray,
        world_matrix: Matrix4,
        tris: np.ndarray,
        double_sided: bool,
    ) -> float | None:
        """Intersect a world-space ray with local-space triangles; return world-space distance or None."""
        try:
            inv_m = world_matrix.inverse()
        except Exception:
            return None
        local_origin = inv_m.transform_point(ray.origin)
        local_dir = inv_m.transform_direction(ray.direction)
        o = np.array([local_origin.x, local_origin.y, local_origin.z], dtype=np.float64)
        d = np.array([local_dir.x, local_dir.y, local_dir.z], dtype=np.float64)
        if not np.all(np.isfinite(d)) or float(d @ d) < 1e-12:
            return None

        a = tris[:, 0, :]
        e1 = tris[:, 1, :] - a
        e2 = tris[:, 2, :] - a
        # pvec = d x e2 ; det = e1 . pvec
        pvec = np.cross(np.broadcast_to(d, e2.shape), e2)
        det = np.einsum("ij,ij->i", e1, pvec)
        if double_sided:
            valid = np.abs(det) > 1e-9
        else:
            valid = det > 1e-9
        if not valid.any():
            return None
        idx = np.nonzero(valid)[0]
        det_v = det[idx]
        inv_det = 1.0 / det_v
        tvec = o - a[idx]
        u = np.einsum("ij,ij->i", tvec, pvec[idx]) * inv_det
        qvec = np.cross(tvec, e1[idx])
        v = (d @ qvec.T) * inv_det
        t = np.einsum("ij,ij->i", e2[idx], qvec) * inv_det
        hit = (u >= 0.0) & (v >= 0.0) & (u + v <= 1.0) & (t > 1e-6)
        if not hit.any():
            return None
        t_hit = float(np.min(t[hit]))
        local_pt = o + d * t_hit
        world_pt = world_matrix.transform_point(
            Vector3(float(local_pt[0]), float(local_pt[1]), float(local_pt[2]))
        )
        rel = world_pt - ray.origin
        return float(rel.dot(ray.direction))

    def _is_screen_ui_entity(self, entity) -> bool:
        """True when the entity renders as screen-space UI (including
        world-mode entities that fall back to screen rendering)."""
        return (measure_ui_entity(entity)[0] > 0
                and not (resolve_ui_mode(entity) == UICanvasComponent.MODE_WORLD
                         and entity.get_component(Transform3D) is not None))

    def _screen_ui_selection(self):
        """Selected screen-space UI entities — used when the selection has no
        real 3D object (entities without ``Transform3D``, e.g. canvas parents,
        are ignored since the gizmo can't manipulate them anyway)."""
        if not self.selected_entities:
            return []
        ui_ents = []
        for e in self.selected_entities:
            if e is None:
                continue
            if self._is_screen_ui_entity(e):
                ui_ents.append(e)
            elif e.get_component(Transform3D) is not None:
                return []  # a world-space/3D object is selected -> use 3D gizmo
        return ui_ents

    def _ui_viewport_scale(self):
        """(sx, sy): surface pixels per design pixel for screen-space UI."""
        design_w, design_h = self.render_system._get_design_size()
        surf_w, surf_h = self.surface.get_size()
        return surf_w / max(1, design_w), surf_h / max(1, design_h)

    def _pick_ui_screen_3d(self, mouse_pos):
        """Pick a screen-space UI entity by its design-pixel rect (top-left
        anchored, ``width``/``height`` from its widgets). Returns the top-most
        hit or None."""
        design_w, design_h = self.render_system._get_design_size()
        surf_w, surf_h = self.surface.get_size()
        if design_w <= 0 or design_h <= 0 or surf_w <= 0 or surf_h <= 0:
            return None
        # render_ui maps design coords into the full-surface viewport rect
        dx = mouse_pos[0] * design_w / surf_w
        dy = mouse_pos[1] * design_h / surf_h
        for entity in reversed(self.scene.world.entities):
            if not entity.is_visible() or not self._is_screen_ui_entity(entity):
                continue
            w_px, h_px = measure_ui_entity(entity)
            values = self.render_system._get_ui_screen_transform(entity)
            if values is None:
                continue
            x, y, rotation, scale_x, scale_y = values
            w = w_px * scale_x
            h = h_px * scale_y
            if w <= 0 or h <= 0:
                continue
            # Rect is top-left anchored; rotation is about its center
            cx, cy = x + w / 2.0, y + h / 2.0
            lx, ly = dx - cx, dy - cy
            if rotation:
                rad = math.radians(rotation)
                c, s = math.cos(rad), math.sin(rad)
                lx, ly = lx * c + ly * s, -lx * s + ly * c
            if abs(lx) <= w / 2.0 and abs(ly) <= h / 2.0:
                return entity
        return None

    def _pick_entity_3d(self, mouse_pos: tuple[float, float]):
        if not self.scene or not self.scene.world:
            return None
        view, proj, _eye, w, h = self._get_editor_camera_3d_matrices()
        ray = Matrix4.screen_to_ray(mouse_pos[0], mouse_pos[1], w, h, view, proj)

        # Screen-space UI is an overlay drawn on top of the 3D scene
        screen_ui_hit = self._pick_ui_screen_3d(mouse_pos)
        if screen_ui_hit is not None:
            return screen_ui_hit

        best_entity = None
        best_t = float("inf")
        for entity in self.scene.world.entities:
            if not entity.is_visible():
                continue
            tr = entity.get_component(Transform3D)
            if tr is None:
                continue
            if (resolve_ui_mode(entity) == UICanvasComponent.MODE_WORLD
                    and measure_ui_entity(entity)[0] > 0):
                # World-space UI quad — depth-tested like any 3D object
                hit = self.ui_system._ray_hit_ui_quad(entity, ray.origin, ray.direction)
                if hit is not None and hit[4] < best_t:
                    best_t = hit[4]
                    best_entity = entity
                continue
            mesh = entity.get_component(MeshRenderer)
            skin = entity.get_component(SkinnedMeshRenderer) if mesh is None else None
            if mesh is not None:
                if not mesh.visible:
                    continue
                tris = self._get_pick_triangles(mesh)
                double_sided = mesh.double_sided
            elif skin is not None:
                if not skin.visible or not skin.mesh_path:
                    continue
                tris = self._get_pick_triangles(None, skin)
                double_sided = skin.double_sided
            else:
                continue
            if tris is None or tris.shape[0] == 0:
                continue
            t_hit = self._ray_triangle_hit(ray, tr.world_matrix, tris, double_sided)
            if t_hit is not None and t_hit < best_t:
                best_t = t_hit
                best_entity = entity
        return best_entity

    # --- Marquee (rectangle) selection ---

    def _apply_marquee_selection(self, rect: pygame.Rect, additive: bool):
        """Select every entity whose bounds intersect the marquee rect."""
        if not self.scene or not self.scene.world:
            return
        if self._is_3d_scene():
            hits = self._marquee_entities_3d(rect)
        else:
            hits = self._marquee_entities_2d(rect)
        if additive:
            for entity in hits:
                if entity not in self.selected_entities:
                    self.selected_entities.append(entity)
        else:
            self.selected_entities = hits

    def _marquee_entities_2d(self, rect: pygame.Rect):
        wx0, wy0 = self._screen_to_world(rect.left, rect.top)
        wx1, wy1 = self._screen_to_world(rect.right, rect.bottom)
        min_x, max_x = min(wx0, wx1), max(wx0, wx1)
        min_y, max_y = min(wy0, wy1), max(wy0, wy1)
        hits = []
        for entity in self.scene.world.entities:
            if not entity.is_visible():
                continue
            bounds = self._entity_world_bounds_2d(entity)
            if bounds is None:
                continue
            left, top, right, bottom = bounds
            if left <= max_x and right >= min_x and top <= max_y and bottom >= min_y:
                hits.append(entity)
        return hits

    def _entity_world_bounds_2d(self, entity):
        """World-space AABB matching the click-pick bounds, or None."""
        # Screen-space UI lives in design pixels, not world space — convert
        # its rendered screen rect back to world coordinates.
        if self._is_screen_ui_entity(entity):
            ui_rect = self._ui_selection_rect_px(entity)
            if ui_rect is not None:
                x0, y0 = self._screen_to_world(ui_rect.left, ui_rect.top)
                x1, y1 = self._screen_to_world(ui_rect.right, ui_rect.bottom)
                return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        transform = entity.get_component(Transform)
        if transform is None:
            return None
        ui_w, ui_h = measure_ui_entity(entity)
        if ui_w > 0 and ui_h > 0:
            w = ui_w * abs(transform.scale_x)
            h = ui_h * abs(transform.scale_y)
        else:
            sprite = entity.get_component(SpriteRenderer)
            if sprite:
                # sprite.width/height are already scaled (world size)
                w = abs(sprite.width)
                h = abs(sprite.height)
            else:
                w = abs(50 * transform.scale_x)
                h = abs(50 * transform.scale_y)
        pivot = transform.pivot
        rad = math.radians(transform.rotation)
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        off_x = (0.5 - pivot.x) * w
        off_y = (0.5 - pivot.y) * h
        cx = transform.x + off_x * cos_r - off_y * sin_r
        cy = transform.y + off_x * sin_r + off_y * cos_r
        if transform.rotation != 0:
            sin_a = abs(math.sin(rad))
            cos_a = abs(math.cos(rad))
            fw = w * cos_a + h * sin_a
            fh = w * sin_a + h * cos_a
        else:
            fw, fh = w, h
        return (cx - fw / 2.0, cy - fh / 2.0, cx + fw / 2.0, cy + fh / 2.0)

    def _marquee_entities_3d(self, rect: pygame.Rect):
        view, proj, _eye, w, h = self._get_editor_camera_3d_matrices()
        hits = []
        for entity in self.scene.world.entities:
            if not entity.is_visible():
                continue
            bounds = self._entity_screen_bounds_3d(entity, view, proj, w, h)
            if bounds is None:
                continue
            if (bounds[0] <= rect.right and bounds[2] >= rect.left
                    and bounds[1] <= rect.bottom and bounds[3] >= rect.top):
                hits.append(entity)
        return hits

    def _entity_screen_bounds_3d(self, entity, view, proj, w, h):
        """Screen-pixel AABB for a pickable 3D entity, or None."""
        if self._is_screen_ui_entity(entity):
            return self._screen_ui_bounds_px(entity)

        tr = entity.get_component(Transform3D)
        if tr is None:
            return None

        mesh = entity.get_component(MeshRenderer)
        skin = entity.get_component(SkinnedMeshRenderer) if mesh is None else None
        tris = None
        if mesh is not None and mesh.visible:
            tris = self._get_pick_triangles(mesh)
        elif skin is not None and skin.visible and skin.mesh_path:
            tris = self._get_pick_triangles(None, skin)
        if tris is not None and tris.shape[0]:
            return self._tris_screen_bounds(tr, tris, view, proj, w, h)

        # World-space UI quad
        if (resolve_ui_mode(entity) == UICanvasComponent.MODE_WORLD
                and measure_ui_entity(entity)[0] > 0):
            quad = build_world_ui_quad(entity)
            if quad is not None:
                model, wu, hu = quad
                return self._points_screen_bounds(
                    [model.transform_point(Vector3(x, y, 0.0))
                     for x in (0.0, wu) for y in (0.0, hu)],
                    view, proj, w, h)
        return None

    def _screen_ui_bounds_px(self, entity):
        """On-screen pixel AABB of a screen-space UI entity."""
        rect = self._ui_selection_rect_px(entity)
        if rect is None:
            return None
        return (rect.x, rect.y, rect.x + rect.width, rect.y + rect.height)

    def _ui_selection_rect_px(self, entity):
        """Surface-pixel rect around a screen-space UI entity's rendered
        widgets, matching ``RenderSystem.render_ui`` placement (pivot-aware,
        rotation expanded to an AABB). Returns a ``pygame.Rect`` or None."""
        values = self.render_system._get_ui_screen_transform(entity)
        w_px, h_px = measure_ui_entity(entity)
        if values is None or w_px <= 0 or h_px <= 0:
            return None
        ux, uy, urot, usc_x, usc_y = values
        dw, dh = self.render_system._get_design_size()
        sw, sh = self.surface.get_size()
        if dw <= 0 or dh <= 0 or sw <= 0 or sh <= 0:
            return None
        if self._is_3d_scene():
            # Screen UI fills the whole surface in 3D scenes
            ox = oy = 0.0
            sxm, sym = sw / dw, sh / dh
        else:
            # 2D scenes map design pixels into the game-resolution rect
            if not (hasattr(self, "game_resolution") and self.game_resolution):
                return None
            tl_x, tl_y = self._world_to_screen(0.0, 0.0)
            br_x, br_y = self._world_to_screen(
                float(self.game_resolution[0]), float(self.game_resolution[1]))
            vx = min(tl_x, br_x)
            vy = min(tl_y, br_y)
            vw = abs(br_x - tl_x)
            vh = abs(br_y - tl_y)
            if vw <= 0 or vh <= 0:
                return None
            ox, oy = vx, vy
            sxm, sym = vw / dw, vh / dh
        w = w_px * abs(usc_x) * sxm
        h = h_px * abs(usc_y) * sym
        if w <= 0 or h <= 0:
            return None
        transform = entity.get_component(Transform) or entity.get_component(Transform3D)
        pivot = transform.pivot if transform is not None else Vector2(0.5, 0.5)
        cx = ox + ux * sxm + (0.5 - pivot.x) * w
        cy = oy + uy * sym + (0.5 - pivot.y) * h
        if urot:
            rad = math.radians(urot)
            sin_a, cos_a = abs(math.sin(rad)), abs(math.cos(rad))
            fw = w * cos_a + h * sin_a
            fh = w * sin_a + h * cos_a
        else:
            fw, fh = w, h
        return pygame.Rect(
            int(cx - fw / 2.0), int(cy - fh / 2.0), int(fw), int(fh))

    def _tris_screen_bounds(self, tr, tris, view, proj, w, h):
        """Screen-pixel AABB of a mesh's local-space triangle bounds."""
        verts = tris.reshape(-1, 3)
        mn = verts.min(axis=0)
        mx = verts.max(axis=0)
        wm = tr.world_matrix
        pts = [
            wm.transform_point(Vector3(
                float(mn[0] if i == 0 else mx[0]),
                float(mn[1] if j == 0 else mx[1]),
                float(mn[2] if k == 0 else mx[2])))
            for i in (0, 1) for j in (0, 1) for k in (0, 1)
        ]
        return self._points_screen_bounds(pts, view, proj, w, h)

    def _points_screen_bounds(self, points, view, proj, w, h):
        """Screen-pixel AABB covering the given world-space points."""
        min_x = min_y = float("inf")
        max_x = max_y = float("-inf")
        found = False
        for p in points:
            proj_pt = Matrix4.project_to_screen(p, view, proj, w, h)
            if proj_pt is None:
                continue
            found = True
            sx, sy = proj_pt[0], proj_pt[1]
            min_x = min(min_x, sx)
            max_x = max(max_x, sx)
            min_y = min(min_y, sy)
            max_y = max(max_y, sy)
        if not found:
            return None
        return (min_x, min_y, max_x, max_y)

    def _frame_selected_3d(self):
        targets = [
            e.get_component(Transform3D)
            for e in self.selected_entities
            if e is not None and e.get_component(Transform3D) is not None
        ]
        if targets:
            acc = Vector3.zero()
            for t in targets:
                acc += t.world_position
            self._orbit_target = acc / float(len(targets))
        else:
            self._orbit_target = Vector3.zero()
        self._orbit_distance = 4.2
        self._sync_editor_camera_3d()
        self.mark_dirty()

    def _step_fly_camera_3d(self, dt: float = 1.0 / 60.0) -> bool:
        if not self._fly_keys or not self._right_mouse_held or not self._is_3d_scene():
            return False
        fwd = (self._orbit_target - self.render3d_system.editor_eye).normalize()
        if fwd.sqr_magnitude() == 0.0:
            fwd = Vector3.forward()
        right = fwd.cross(Vector3.up()).normalize()
        if right.sqr_magnitude() == 0.0:
            right = Vector3.right()
        up = right.cross(fwd).normalize()

        move = Vector3.zero()
        if Qt.Key.Key_W.value in self._fly_keys:
            move += fwd
        if Qt.Key.Key_S.value in self._fly_keys:
            move -= fwd
        if Qt.Key.Key_D.value in self._fly_keys:
            move += right
        if Qt.Key.Key_A.value in self._fly_keys:
            move -= right
        if Qt.Key.Key_E.value in self._fly_keys:
            move += up
        if Qt.Key.Key_Q.value in self._fly_keys:
            move -= up
        if move.sqr_magnitude() == 0.0:
            return False
        speed = 5.0 * dt
        self._orbit_target += move.normalize() * speed
        self._sync_editor_camera_3d()
        return True

    def _sync_editor_camera_3d(self):
        yaw = math.radians(self._orbit_yaw)
        pitch = math.radians(max(-89.0, min(89.0, self._orbit_pitch)))
        dist = max(0.5, float(self._orbit_distance))
        cos_p = math.cos(pitch)
        eye = Vector3(
            self._orbit_target.x + dist * cos_p * math.sin(yaw),
            self._orbit_target.y + dist * math.sin(pitch),
            self._orbit_target.z + dist * cos_p * math.cos(yaw),
        )
        self.render3d_system.editor_eye = eye
        self.render3d_system.editor_target = self._orbit_target.copy()

    def bind_scene(self, scene: Scene):
        self.scene = scene
        self.render_system.surface = self.surface
        self.render3d_system.target_surface = self.surface
        self.lighting_system.surface = self.surface
        scene.world.systems = [
            system for system in scene.world.systems
            if not isinstance(
                system,
                (
                    PhysicsSystem,
                    ScriptSystem,
                    AudioSystem,
                    NetworkSystem,
                    SteeringSystem,
                    TimerSystem,
                    EventDispatchSystem,
                    AnimationSystem,
                    ParticleSystem,
                    Animation3DSystem,
                    Particle3DSystem,
                    Render3DSystem,
                    RenderSystem,
                    UIRenderSystem,
                    UISystem,
                    LightingSystem,
                ),
            )
        ]
        scene.world.add_system(self.animation_system)
        scene.world.add_system(self.particle_system)
        scene.world.add_system(self.animation3d_system)
        scene.world.add_system(self.particle3d_system)
        scene.world.add_system(self.ui_system)
        scene.world.add_system(self.render3d_system)
        scene.world.add_system(self.render_system)
        scene.world.add_system(self.lighting_system)
        scene.world.add_system(self.ui_render_system)
        # In 3D scenes the UI design resolution maps to the full viewport.
        self.render_system.ui_map_design_to_surface = (
            getattr(scene, "dimension", "2d") == "3d"
        )
        self.ui_system.ui_map_design_to_surface = self.render_system.ui_map_design_to_surface
        self.apply_scene_view_state(getattr(scene, "editor_view_state", {}))
        self.mark_dirty()

    def _update_shadow_extend_from_config(self):
        """Update shadow_extend from project config."""
        if self.project_config:
            lighting_cfg = self.project_config.get("lighting", {})
            self.shadow_extend = int(lighting_cfg.get("shadow_extend", 2000))
        else:
            self.shadow_extend = 2000

    def update_project_config(self, config: dict):
        """Update project config and refresh shadow_extend setting."""
        self.project_config = config or {}
        self._update_shadow_extend_from_config()
        # Also update lighting system's shadow_extend
        if self.lighting_system:
            self.lighting_system.shadow_extend = self.shadow_extend
        self.mark_dirty()

    def setup_ui(self):
        # Create an overlay layout for the toolbar
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(5, 5, 5, 5)
        
        # Top toolbar layout
        toolbar_layout = QHBoxLayout()
        toolbar_layout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        
        # Style for toolbar buttons
        btn_style = """
            QPushButton {
                background-color: rgba(50, 50, 50, 180);
                color: white;
                border: 1px solid rgba(100, 100, 100, 180);
                border-radius: 4px;
                padding: 4px 8px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: rgba(80, 80, 80, 200);
            }
            QPushButton:pressed {
                background-color: rgba(30, 30, 30, 200);
            }
            QPushButton:checked {
                background-color: rgba(60, 170, 90, 220);
                border: 1px solid rgba(120, 230, 150, 230);
            }
            QPushButton:checked:hover {
                background-color: rgba(70, 190, 100, 220);
            }
        """
        
        _icon_size = QSize(16, 16)

        # Zoom In Button
        self.btn_zoom_in = QPushButton()
        self.btn_zoom_in.setIcon(qta.icon("fa5s.search-plus", color="white"))
        self.btn_zoom_in.setIconSize(_icon_size)
        self.btn_zoom_in.setToolTip("Zoom In")
        self.btn_zoom_in.setFixedSize(30, 30)
        self.btn_zoom_in.setStyleSheet(btn_style)
        self.btn_zoom_in.clicked.connect(lambda: self.apply_zoom(1.2))
        
        # Zoom Out Button
        self.btn_zoom_out = QPushButton()
        self.btn_zoom_out.setIcon(qta.icon("fa5s.search-minus", color="white"))
        self.btn_zoom_out.setIconSize(_icon_size)
        self.btn_zoom_out.setToolTip("Zoom Out")
        self.btn_zoom_out.setFixedSize(30, 30)
        self.btn_zoom_out.setStyleSheet(btn_style)
        self.btn_zoom_out.clicked.connect(lambda: self.apply_zoom(1.0 / 1.2))
        
        # Reset View Button
        self.btn_reset_view = QPushButton()
        self.btn_reset_view.setIcon(qta.icon("fa5s.compress-arrows-alt", color="white"))
        self.btn_reset_view.setIconSize(_icon_size)
        self.btn_reset_view.setToolTip("Reset Zoom and Pan")
        self.btn_reset_view.setFixedSize(30, 30)
        self.btn_reset_view.setStyleSheet(btn_style)
        self.btn_reset_view.clicked.connect(self.reset_camera)
        
        # Gizmo Modes
        self.btn_translate = QPushButton()
        self.btn_translate.setIcon(qta.icon("fa5s.arrows-alt", color="white"))
        self.btn_translate.setIconSize(_icon_size)
        self.btn_translate.setToolTip("Translate Mode")
        self.btn_translate.setFixedSize(30, 30)
        self.btn_translate.setStyleSheet(btn_style)
        self.btn_translate.setCheckable(True)
        self.btn_translate.clicked.connect(lambda: self.set_gizmo_mode(Gizmo.MODE_TRANSLATE))

        self.btn_rotate = QPushButton()
        self.btn_rotate.setIcon(qta.icon("fa5s.sync-alt", color="white"))
        self.btn_rotate.setIconSize(_icon_size)
        self.btn_rotate.setToolTip("Rotate Mode")
        self.btn_rotate.setFixedSize(30, 30)
        self.btn_rotate.setStyleSheet(btn_style)
        self.btn_rotate.setCheckable(True)
        self.btn_rotate.clicked.connect(lambda: self.set_gizmo_mode(Gizmo.MODE_ROTATE))
        
        self.btn_scale = QPushButton()
        self.btn_scale.setIcon(qta.icon("fa5s.expand-alt", color="white"))
        self.btn_scale.setIconSize(_icon_size)
        self.btn_scale.setToolTip("Scale Mode")
        self.btn_scale.setFixedSize(30, 30)
        self.btn_scale.setStyleSheet(btn_style)
        self.btn_scale.setCheckable(True)
        self.btn_scale.clicked.connect(lambda: self.set_gizmo_mode(Gizmo.MODE_SCALE))

        self.btn_physics_debug = QPushButton()
        self.btn_physics_debug.setIcon(qta.icon("fa5s.bug", color="white"))
        self.btn_physics_debug.setIconSize(_icon_size)
        self.btn_physics_debug.setToolTip("Physics Debug Mode")
        self.btn_physics_debug.setFixedSize(30, 30)
        self.btn_physics_debug.setStyleSheet(btn_style)
        self.btn_physics_debug.setCheckable(True)
        self.btn_physics_debug.clicked.connect(self.set_physics_debug_mode)
        
        # Zoom Label
        self.zoom_label = QLabel("100%")
        self.zoom_label.setStyleSheet("color: white; background-color: rgba(50, 50, 50, 180); border-radius: 4px; padding: 4px;")
        
        toolbar_layout.addWidget(self.btn_translate)
        toolbar_layout.addWidget(self.btn_rotate)
        toolbar_layout.addWidget(self.btn_scale)
        toolbar_layout.addWidget(self.btn_physics_debug)

        # Play-in-editor button (P11-10)
        self.btn_play = QPushButton()
        self.btn_play.setIcon(qta.icon("fa5s.play", color="white"))
        self.btn_play.setIconSize(_icon_size)
        self.btn_play.setToolTip("Play / Stop Simulation")
        self.btn_play.setFixedSize(30, 30)
        self.btn_play.setStyleSheet(btn_style)
        self.btn_play.setCheckable(True)
        self.btn_play.clicked.connect(self._toggle_simulation)
        toolbar_layout.addWidget(self.btn_play)

        toolbar_layout.addSpacing(10)
        toolbar_layout.addWidget(self.btn_zoom_out)
        toolbar_layout.addWidget(self.btn_zoom_in)
        toolbar_layout.addWidget(self.btn_reset_view)
        toolbar_layout.addWidget(self.zoom_label)
        
        main_layout.addLayout(toolbar_layout)
        main_layout.addStretch()
        self._sync_toolbar_mode_buttons()

    def update_zoom_label(self):
        if hasattr(self, 'zoom_label'):
            self.zoom_label.setText(f"{int(self.camera_zoom * 100)}%")

    def _sync_toolbar_mode_buttons(self):
        mode = self.gizmo.mode
        self.btn_translate.setChecked(mode == Gizmo.MODE_TRANSLATE)
        self.btn_rotate.setChecked(mode == Gizmo.MODE_ROTATE)
        self.btn_scale.setChecked(mode == Gizmo.MODE_SCALE)

    def set_gizmo_mode(self, mode):
        self.gizmo.set_mode(mode)
        self.gizmo3d.set_mode(mode)
        self.screen_gizmo.set_mode(mode)
        self._sync_toolbar_mode_buttons()
        self.mark_dirty()

    def set_physics_debug_mode(self, enabled):
        self.physics_debug_mode = bool(enabled)
        if not self.physics_debug_mode:
            self.collider_drag_state = None
        if hasattr(self, 'btn_physics_debug'):
            self.btn_physics_debug.setChecked(self.physics_debug_mode)
        self.mark_dirty()

    def toggle_physics_debug(self):
        self.set_physics_debug_mode(not self.physics_debug_mode)

    def get_scene_view_state(self):
        return {
            "gizmo_mode": self.gizmo.mode,
            "physics_debug_mode": bool(self.physics_debug_mode),
            "camera_zoom": float(self.camera_zoom),
            "camera_x": float(self.camera_x),
            "camera_y": float(self.camera_y)
        }

    def apply_scene_view_state(self, state):
        if not isinstance(state, dict):
            return
        mode = state.get("gizmo_mode", self.gizmo.mode)
        try:
            mode = int(mode)
        except (TypeError, ValueError):
            mode = self.gizmo.mode
        if mode not in (Gizmo.MODE_TRANSLATE, Gizmo.MODE_ROTATE, Gizmo.MODE_SCALE):
            mode = Gizmo.MODE_TRANSLATE
        self.set_gizmo_mode(mode)

        zoom = state.get("camera_zoom", self.camera_zoom)
        cam_x = state.get("camera_x", self.camera_x)
        cam_y = state.get("camera_y", self.camera_y)
        try:
            zoom = float(zoom)
        except (TypeError, ValueError):
            zoom = self.camera_zoom
        try:
            cam_x = float(cam_x)
        except (TypeError, ValueError):
            cam_x = self.camera_x
        try:
            cam_y = float(cam_y)
        except (TypeError, ValueError):
            cam_y = self.camera_y

        self.camera_zoom = max(0.1, min(zoom, 10.0))
        self.camera_x = cam_x
        self.camera_y = cam_y
        if self.render_system:
            self.render_system.camera_zoom = self.camera_zoom
            self.render_system.camera_x = self.camera_x
            self.render_system.camera_y = self.camera_y
        self.update_zoom_label()

        self.set_physics_debug_mode(bool(state.get("physics_debug_mode", self.physics_debug_mode)))
        self.mark_dirty()

    def is_polygon_point_add_active(self, entity=None):
        if entity is None:
            return self.polygon_point_add_entity is not None
        return self.polygon_point_add_entity == entity

    def start_polygon_point_add_mode(self, entity):
        if not entity:
            self.polygon_point_add_entity = None
            return
        polygon = entity.get_component(PolygonCollider2D)
        transform = entity.get_component(Transform)
        if polygon is None or transform is None:
            self.polygon_point_add_entity = None
            return
        self.polygon_point_add_entity = entity
        if entity not in self.selected_entities:
            self.selected_entities = [entity]
            self.gizmo.set_targets(self.selected_entities)
            self.entity_selected.emit(self.selected_entities)
        self.mark_dirty()

    def stop_polygon_point_add_mode(self):
        self.polygon_point_add_entity = None
        self.mark_dirty()

    def _add_polygon_point_from_screen(self, screen_x, screen_y):
        entity = self.polygon_point_add_entity
        if not entity:
            return False
        transform = entity.get_component(Transform)
        polygon = entity.get_component(PolygonCollider2D)
        if not transform or not polygon:
            self.stop_polygon_point_add_mode()
            return False
        world_x, world_y = self._screen_to_world(screen_x, screen_y)
        old_points = [Vector2(point.x, point.y) for point in polygon.points]
        new_points = [Vector2(point.x, point.y) for point in polygon.points]
        new_points.append(polygon.world_to_local_point(transform, world_x, world_y))
        polygon.points = new_points
        mw = self.window()
        if hasattr(mw, "undo_manager"):
            mw.undo_manager.push(PropertyChangeCommand(
                [entity],
                PolygonCollider2D,
                "points",
                [old_points],
                [Vector2(point.x, point.y) for point in new_points]
            ))
        self.entity_modified.emit(entity)
        return True

    def _add_occ_polygon_point_from_screen(self, screen_x, screen_y):
        entity = self._occ_point_add_entity
        if not entity:
            return False
        transform = entity.get_component(Transform)
        occluder = entity.get_component(LightOccluder2D)
        if not transform or not occluder or occluder.shape != "polygon":
            self._occ_point_add_entity = None
            return False
        world_x, world_y = self._screen_to_world(screen_x, screen_y)
        old_points = [Vector2(p.x, p.y) for p in occluder.points]
        local_x = world_x - transform.x - occluder.offset_x
        local_y = world_y - transform.y - occluder.offset_y
        new_points = [Vector2(p.x, p.y) for p in occluder.points]
        new_points.append(Vector2(local_x, local_y))
        occluder.points = new_points
        mw = self.window()
        if hasattr(mw, "undo_manager"):
            mw.undo_manager.push(PropertyChangeCommand(
                [entity],
                LightOccluder2D,
                "points",
                [old_points],
                [Vector2(p.x, p.y) for p in new_points]
            ))
        self.entity_modified.emit(entity)
        return True

    def apply_zoom(self, factor):
        # Zoom towards center of viewport
        center_x = self.width() / 2
        center_y = self.height() / 2
        
        world_x_before, world_y_before = self._screen_to_world(center_x, center_y)
        
        self.camera_zoom *= factor
        self.camera_zoom = max(0.1, min(self.camera_zoom, 10.0))
        
        if self.render_system:
            self.render_system.camera_zoom = self.camera_zoom
            self.render_system.camera_x = self.camera_x
            self.render_system.camera_y = self.camera_y

        world_x_after, world_y_after = self._screen_to_world(center_x, center_y)
        
        self.camera_x += (world_x_before - world_x_after)
        self.camera_y += (world_y_before - world_y_after)
        
        if self.render_system:
            self.render_system.camera_zoom = self.camera_zoom
            self.render_system.camera_x = self.camera_x
            self.render_system.camera_y = self.camera_y
            
        self.update_zoom_label()
        self.mark_dirty()

    def reset_camera(self):
        self.camera_x = 0.0
        self.camera_y = 0.0
        self.camera_zoom = 1.0
        
        if self.render_system:
            self.render_system.camera_zoom = self.camera_zoom
            self.render_system.camera_x = self.camera_x
            self.render_system.camera_y = self.camera_y
            
        self.update_zoom_label()
        self.mark_dirty()

    def _toggle_simulation(self):
        if self.simulating:
            self.stop_simulation()
        else:
            self.start_simulation()

    def start_simulation(self):
        """Snapshot the scene, attach runtime systems, configure PIE input, and begin simulating."""
        if self.simulating or not self.scene:
            return
        # Save current scene state
        self._saved_scene_json = SceneSerializer.to_json(self.scene)
        # Load input actions config if defined
        if "input_actions" in self.project_config:
            InputMap.load_from_config(self.project_config)
        # Attach runtime systems for simulation (matching RuntimePlayer parity)
        self._sim_physics_system = PhysicsSystem()
        self._sim_physics3d_system = None
        if getattr(self.scene, "dimension", "2d") == "3d":
            gravity_cfg = self.project_config.get("physics3d", {})
            gravity = None
            if isinstance(gravity_cfg, dict):
                g = gravity_cfg.get("gravity")
                if isinstance(g, (list, tuple)) and len(g) >= 3:
                    gravity = Vector3(float(g[0]), float(g[1]), float(g[2]))
            self._sim_physics3d_system = (
                Physics3DSystem(gravity=gravity) if gravity is not None else Physics3DSystem()
            )
        self._sim_script_system = ScriptSystem()
        self._sim_audio_system = AudioSystem()
        self._sim_network_system = NetworkSystem()
        self._sim_steering_system = SteeringSystem()
        self._sim_timer_system = TimerSystem()
        self._sim_event_dispatch = EventDispatchSystem()
        sim_systems = [
            self._sim_physics_system,
            self._sim_script_system,
            self._sim_audio_system,
            self._sim_network_system,
            self._sim_steering_system,
            self._sim_timer_system,
            self._sim_event_dispatch,
        ]
        if self._sim_physics3d_system is not None:
            sim_systems.insert(1, self._sim_physics3d_system)
        for sys_inst in sim_systems:
            self.scene.world.add_system(sys_inst)
        # Configure PIE input bridging
        self._pie_pressed_keys.clear()
        self._pie_mouse_buttons = [False, False, False]
        self._pie_event_queue.clear()
        self._pie_input_provider.reset()
        self._pie_input_pending_step = False
        Input.set_provider(self._pie_input_provider)
        Input.set_mouse_mapper(self._map_pie_mouse_pos)
        self.scene.world.sync_interpolation_state()
        # Switch render system to use camera components
        self.render_system.use_camera_components = True
        self.render_system.skip_ui_render = False
        self.render3d_system.use_camera_components = True
        self.render3d_system.show_editor_grid = False
        self.render3d_system.selected_entities = []
        self._fly_keys.clear()
        self._right_mouse_held = False
        # Clear editor camera override so lighting uses camera components
        self.lighting_system.editor_camera_x = None
        self.lighting_system.editor_camera_y = None
        self.lighting_system.editor_camera_zoom = None
        self._sim_accumulator = 0.0
        self._last_sim_frame_time = time.monotonic()
        self.simulating = True
        self.mark_dirty()
        self.setFocus()
        if hasattr(self, 'btn_play'):
            self.btn_play.setChecked(True)
            self.btn_play.setIcon(qta.icon("fa5s.stop", color="#ff5555"))
            self.btn_play.setToolTip("Stop Simulation")

    def stop_simulation(self):
        """Stop simulating and restore the scene to its pre-play state."""
        if not self.simulating:
            return
        self.simulating = False
        # Tear down PIE input bridging
        self._pie_pressed_keys.clear()
        self._pie_mouse_buttons = [False, False, False]
        self._pie_event_queue.clear()
        self._pie_input_provider.reset()
        self._pie_input_pending_step = False
        if Input._provider is self._pie_input_provider:
            Input.clear_provider()
            Input.set_mouse_mapper(None)
        if pygame.mixer.get_init():
            pygame.mixer.stop()
            pygame.mixer.music.stop()
        # Remove runtime systems
        for sys_inst in (
            self._sim_physics_system,
            self._sim_physics3d_system,
            self._sim_script_system,
            self._sim_audio_system,
            self._sim_network_system,
            self._sim_steering_system,
            self._sim_timer_system,
            self._sim_event_dispatch,
        ):
            if sys_inst is not None:
                self.scene.world.remove_system(sys_inst)
        self._sim_physics_system = None
        self._sim_physics3d_system = None
        self._sim_script_system = None
        self._sim_audio_system = None
        self._sim_network_system = None
        self._sim_steering_system = None
        self._sim_timer_system = None
        self._sim_event_dispatch = None
        # Restore scene from snapshot
        if self._saved_scene_json:
            restored = SceneSerializer.from_json(self._saved_scene_json)
            self._saved_scene_json = None
            self.bind_scene(restored)
            # Notify editor to refresh
            mw = self.window()
            if mw and hasattr(mw, 'scene'):
                mw.scene = self.scene
                if hasattr(mw, 'hierarchy_dock'):
                    mw.hierarchy_dock.scene = self.scene
                    mw.hierarchy_dock.refresh()
                if hasattr(mw, 'inspector_dock'):
                    mw.inspector_dock.set_entity(None)
        # Restore editor render mode
        self.render_system.use_camera_components = False
        self.render_system.skip_ui_render = True
        self.render3d_system.use_camera_components = False
        self.render3d_system.show_editor_grid = True
        self.render3d_system.selected_entities = []
        self.selected_entities = []
        self.gizmo.set_targets([])
        self.gizmo3d.set_targets([])
        self.mark_dirty()
        if hasattr(self, 'btn_play'):
            self.btn_play.setChecked(False)
            self.btn_play.setIcon(qta.icon("fa5s.play", color="white"))
            self.btn_play.setToolTip("Play Simulation")

    def update_frame(self, force: bool = False):
        # P11-10: Simulation mode — run full game loop with synced input
        if self.simulating and self.scene:
            self.surface.fill(self.bg_color)
            # Sim playback may fall back to the surface pixels in paintEvent;
            # always composite the 3D FBO into the surface here.
            self.render3d_system.blit_frame_to_surface = True
            now = time.monotonic()
            dt = now - getattr(self, "_last_sim_frame_time", now)
            self._last_sim_frame_time = now
            dt = min(max(dt, 0.0), 0.25)
            self._sim_accumulator += dt
            Input.update(accumulate=self._pie_input_pending_step)
            InputMap.update(
                accumulate=self._pie_input_pending_step,
                events=Input._last_polled_events,
            )
            self._pie_input_pending_step = True

            step_count = 0
            while self._sim_accumulator >= self._sim_fixed_dt and step_count < 4:
                self.scene.world.simulate(self._sim_fixed_dt)
                Input.consume_step()
                InputMap.consume_step()
                self._pie_input_pending_step = False
                self._sim_accumulator -= self._sim_fixed_dt
                step_count += 1

            alpha = self._sim_accumulator / self._sim_fixed_dt
            self.render_system.design_size = self.game_resolution if hasattr(self, 'game_resolution') and self.game_resolution else None
            self.ui_system.design_size = self.render_system.design_size
            self.scene.world.render(dt, alpha)
            self.update()
            return

        if self._step_fly_camera_3d(1.0 / 60.0):
            self._dirty = True

        if not force and not self._dirty:
            return
        self._dirty = False
        self._cpu_overlay_drawn = False

        # Clear with background color
        self.surface.fill(self.bg_color)
        
        # Update scene (with UI rendering deferred)
        self.render_system.skip_ui_render = True
        self.render_system.design_size = self.game_resolution if hasattr(self, 'game_resolution') and self.game_resolution else None
        self.ui_system.design_size = self.render_system.design_size
        # Sync lighting system with editor camera
        self.lighting_system.editor_camera_x = self.camera_x
        self.lighting_system.editor_camera_y = self.camera_y
        self.lighting_system.editor_camera_zoom = self.camera_zoom
        is_3d = self._is_3d_scene()
        if is_3d:
            self.render3d_system.show_editor_grid = True
            self.render3d_system.selected_entities = list(self.selected_entities)
        else:
            self.render3d_system.show_editor_grid = False
            self.render3d_system.selected_entities = []
        primary_capture_polygon = self._get_primary_camera_capture_polygon()
        if is_3d:
            # Skip the FBO->surface composite when no CPU overlays will be
            # drawn afterwards — paintEvent then uses the zero-copy RGB buffer.
            self.render3d_system.blit_frame_to_surface = self._expect_cpu_overlay(
                primary_capture_polygon
            )
        if self.scene:
            if self.ui_system and self.scene.world._system_has_work(self.ui_system):
                self.ui_system.update(0.0, self.scene.world.entities)
            if self.animation3d_system and self.scene.world._system_has_work(self.animation3d_system):
                self.animation3d_system.update(0.0, self.scene.world.entities)
            self.scene.world.render(1 / 60.0, 1.0)
            
        # Draw game resolution boundary and render UI inside it
        if is_3d:
            if self.scene:
                rect = pygame.Rect(0, 0, self.surface.get_width(), self.surface.get_height())
                if self.render_system.render_ui(self.scene.world.entities, viewport_rect=rect):
                    self._cpu_overlay_drawn = True
        elif hasattr(self, 'game_resolution') and self.game_resolution:
            tl_x, tl_y = self._world_to_screen(0.0, 0.0)
            br_x, br_y = self._world_to_screen(float(self.game_resolution[0]), float(self.game_resolution[1]))
            rect = pygame.Rect(
                int(min(tl_x, br_x)),
                int(min(tl_y, br_y)),
                max(1, int(abs(br_x - tl_x))),
                max(1, int(abs(br_y - tl_y)))
            )
            pygame.draw.rect(self.surface, (255, 255, 255), rect, max(1, int(2 * self.camera_zoom)))
            
            # Render UI entities inside the game resolution rect (WYSIWYG)
            if self.scene:
                self.render_system.render_ui(self.scene.world.entities, viewport_rect=rect)

        if primary_capture_polygon:
            pygame.draw.polygon(self.surface, (255, 210, 80), primary_capture_polygon, 2)
            self._cpu_overlay_drawn = True

        # Draw selection bounding box
        for entity in self.selected_entities:
            if not entity:
                continue
            # Screen-space UI widgets get a rect matching their rendered size
            ui_w, ui_h = measure_ui_entity(entity)
            if ui_w > 0 and ui_h > 0 and self._is_screen_ui_entity(entity):
                ui_rect = self._ui_selection_rect_px(entity)
                if ui_rect is not None:
                    t = pygame.time.get_ticks() / 200.0
                    factor = (math.sin(t) + 1) / 2
                    val = int(255 * factor)
                    pygame.draw.rect(self.surface, (val, 255, val), ui_rect, 2)
                    self._cpu_overlay_drawn = True
                continue
            transform = entity.get_component(Transform)
            sprite = entity.get_component(SpriteRenderer)
            if transform:
                # Use sprite size or default 50x50
                if sprite:
                    # sprite.width/height are already scaled (world size)
                    scaled_w = abs(sprite.width * self.camera_zoom)
                    scaled_h = abs(sprite.height * self.camera_zoom)
                else:
                    # Default 50x50 needs scaling
                    scaled_w = abs(50 * transform.scale_x * self.camera_zoom)
                    scaled_h = abs(50 * transform.scale_y * self.camera_zoom)
                
                # Calculate rotated AABB dimensions
                if transform.rotation != 0:
                    rad = math.radians(transform.rotation)
                    sin_a = abs(math.sin(rad))
                    cos_a = abs(math.cos(rad))
                    final_w = scaled_w * cos_a + scaled_h * sin_a
                    final_h = scaled_w * sin_a + scaled_h * cos_a
                else:
                    final_w = scaled_w
                    final_h = scaled_h
                
                # Screen position of the entity origin (the pivot point)
                screen_x, screen_y = self._world_to_screen(transform.x, transform.y)

                # The sprite is drawn so its pivot sits on the transform
                # position; shift the bounds center by the pivot offset so the
                # rect matches the rendered sprite instead of its center.
                pivot = transform.pivot
                off_x = (0.5 - pivot.x) * scaled_w
                off_y = (0.5 - pivot.y) * scaled_h
                if transform.rotation != 0:
                    rad = math.radians(transform.rotation)
                    cos_a, sin_a = math.cos(rad), math.sin(rad)
                    off_x, off_y = off_x * cos_a - off_y * sin_a, off_x * sin_a + off_y * cos_a
                screen_x += off_x
                screen_y += off_y

                # Calculate color blending from green (0, 255, 0) to white (255, 255, 255)
                # Oscilate factor between 0.0 and 1.0
                t = pygame.time.get_ticks() / 200.0  # Adjust speed
                factor = (math.sin(t) + 1) / 2
                val = int(255 * factor)
                color = (val, 255, val)
                
                # Draw rect centered at screen_x, screen_y
                rect = pygame.Rect(0, 0, int(final_w), int(final_h))
                rect.center = (int(screen_x), int(screen_y))
                pygame.draw.rect(self.surface, color, rect, 2)
                self._cpu_overlay_drawn = True

        # Screen-space UI in 3D scenes gets a 2D selection rect matching its
        # exact widget bounds (the 3D wireframe skips overlay UI).
        if is_3d:
            for entity in self.selected_entities:
                if not entity or not self._is_screen_ui_entity(entity):
                    continue
                rect = self._ui_selection_rect_px(entity)
                if rect is None:
                    continue
                pygame.draw.rect(self.surface, (0, 255, 0), rect, 2)
                self._cpu_overlay_drawn = True

        # Marquee selection rectangle
        if self._marquee_rect is not None:
            r = self._marquee_rect
            fill = pygame.Surface((max(1, r.width), max(1, r.height)), pygame.SRCALPHA)
            fill.fill((90, 170, 255, 45))
            self.surface.blit(fill, (r.x, r.y))
            pygame.draw.rect(self.surface, (90, 170, 255), r, 1)
            self._cpu_overlay_drawn = True

        if self.physics_debug_mode:
            self._draw_physics_debug()
            self._cpu_overlay_drawn = True

        # Draw helper-entity icons (cameras, lights, sounds, ...)
        self._draw_entity_icons()

        # Draw Gizmo
        if is_3d:
            screen_ui = self._screen_ui_selection()
            if screen_ui:
                self.screen_gizmo.set_targets(screen_ui)
                sx, sy = self._ui_viewport_scale()
                self.screen_gizmo.render(self.surface, sx, sy)
                self._cpu_overlay_drawn = True
            else:
                self.gizmo3d.set_targets(self.selected_entities)
                if self.gizmo3d.targets:
                    self._cpu_overlay_drawn = True
                view, proj, eye, w, h = self._get_editor_camera_3d_matrices()
                self.gizmo3d.render(self.surface, view, proj, w, h, eye)
        else:
            gizmo_cam_x, gizmo_cam_y, gizmo_zoom = self._get_gizmo_camera()
            self.gizmo.render(self.surface, gizmo_cam_x, gizmo_cam_y, gizmo_zoom)

        # Tilemap overlays (grid + hover) in editor mode
        if self.tilemap_edit_mode:
            self._draw_tilemap_overlay()
            self._cpu_overlay_drawn = True
        
        # Trigger PyQt repaint
        self.update()

    def _pick_icon_entity(self, mouse_pos: tuple[float, float]):
        """Return the entity whose screen-space icon is under the mouse, or None."""
        if not self.scene or not self.scene.world or not self.icon_overlay:
            return None
        is_3d = self._is_3d_scene()
        x, y = mouse_pos
        reach = self.icon_overlay.icon_half_size() + 4
        for entity in self.scene.world.entities:
            if not entity.is_visible():
                continue
            if self.icon_overlay.icon_for(entity) is None:
                continue
            if is_3d:
                tr = entity.get_component(Transform3D)
                if tr is None:
                    continue
                view, proj, _eye, w, h = self._get_editor_camera_3d_matrices()
                projected = Matrix4.project_to_screen(tr.world_position, view, proj, w, h)
                if projected is None:
                    continue
                sx, sy = projected[0], projected[1]
            else:
                tr = entity.get_component(Transform)
                if tr is None:
                    continue
                sx, sy = self._world_to_screen(tr.x, tr.y)
            if abs(x - sx) <= reach and abs(y - sy) <= reach:
                return entity
        return None

    def _draw_entity_icons(self):
        """Draw editor icons for entities with non-visual marker components."""
        if not self.scene or not self.scene.world or not self.icon_overlay:
            return
        is_3d = self._is_3d_scene()
        view = proj = None
        w = h = 0
        if is_3d:
            view, proj, _eye, w, h = self._get_editor_camera_3d_matrices()
        half = self.icon_overlay.icon_half_size()
        font = self.icon_overlay.font
        selected = set(self.selected_entities)

        for entity in self.scene.world.entities:
            if not entity.is_visible():
                continue
            # Hide the icon while the mouse is over its entity so it doesn't
            # block manipulation of overlapping helper entities.
            if entity is self._hovered_icon_entity:
                continue
            icon = self.icon_overlay.icon_for(entity)
            if icon is None:
                continue
            if is_3d:
                tr = entity.get_component(Transform3D)
                if tr is None:
                    continue
                projected = Matrix4.project_to_screen(
                    tr.world_position, view, proj, w, h
                )
                if projected is None:
                    continue
                sx, sy = projected[0], projected[1]
            else:
                tr = entity.get_component(Transform)
                if tr is None:
                    continue
                sx, sy = self._world_to_screen(tr.x, tr.y)

            rect = icon.get_rect(center=(int(sx), int(sy)))
            self.surface.blit(icon, rect)
            self._cpu_overlay_drawn = True

            if entity in selected:
                pygame.draw.rect(
                    self.surface, (255, 235, 90),
                    rect.inflate(6, 6), 1,
                )

            name = getattr(entity, "name", "") or ""
            if name and font is not None:
                if len(name) > 18:
                    name = name[:17] + "…"
                label = font.render(name, True, (232, 236, 244))
                shadow = font.render(name, True, (10, 12, 16))
                lx = int(sx) - label.get_width() // 2
                ly = rect.bottom + 2
                self.surface.blit(shadow, (lx + 1, ly + 1))
                self.surface.blit(label, (lx, ly))

    def _get_selected_tilemap_target(self):
        # First check if we have a direct tilemap entity reference (from component UI)
        if self.tilemap_entity:
            entity = self.tilemap_entity
            tilemap = entity.get_component(TilemapComponent)
            transform = entity.get_component(Transform)
            if not tilemap or not transform:
                return None
            if not tilemap.layers:
                return None
            layer_index = max(0, min(int(self.tilemap_active_layer), len(tilemap.layers) - 1))
            return entity, transform, tilemap, tilemap.layers[layer_index], layer_index
        
        # Fall back to selected entities
        if not self.selected_entities:
            return None
        if len(self.selected_entities) != 1:
            return None
        entity = self.selected_entities[0]
        if not entity:
            return None
        tilemap = entity.get_component(TilemapComponent)
        transform = entity.get_component(Transform)
        if not tilemap or not transform:
            return None
        if not tilemap.layers:
            return None
        layer_index = max(0, min(int(self.tilemap_active_layer), len(tilemap.layers) - 1))
        return entity, transform, tilemap, tilemap.layers[layer_index], layer_index

    def _world_to_tile(self, world_x: float, world_y: float, transform: Transform, tilemap: TilemapComponent):
        cell_w = max(1, int(getattr(tilemap, "cell_width", tilemap.tileset.tile_width)))
        cell_h = max(1, int(getattr(tilemap, "cell_height", tilemap.tileset.tile_height)))
        origin_x = float(transform.x)
        origin_y = float(transform.y)
        tx = int((world_x - origin_x) // cell_w)
        ty = int((world_y - origin_y) // cell_h)
        return tx, ty

    def _apply_tile_at(self, layer, tx: int, ty: int, value: int):
        # Use infinite expansion - no bounds checking needed
        old_value = layer.get_world(tx, ty)
        if int(old_value) == int(value):
            return False
        if self._tilemap_stroke_changes is None:
            self._tilemap_stroke_changes = {}
        key = (int(tx), int(ty))
        if key in self._tilemap_stroke_changes:
            old = self._tilemap_stroke_changes[key][0]
            self._tilemap_stroke_changes[key] = (old, int(value))
        else:
            self._tilemap_stroke_changes[key] = (int(old_value), int(value))
        layer.set_world(tx, ty, int(value))
        return True

    def _commit_tilemap_stroke(self, entity, layer_index: int):
        if not self._tilemap_stroke_changes:
            self._tilemap_stroke_changes = None
            return
        changes = [(x, y, old, new) for (x, y), (old, new) in self._tilemap_stroke_changes.items() if int(old) != int(new)]
        self._tilemap_stroke_changes = None
        if not changes:
            return
        mw = self.window()
        if hasattr(mw, "undo_manager"):
            mw.undo_manager.push(TilemapEditCommand(entity, layer_index, changes))

    def _flood_fill(self, layer, start_x: int, start_y: int, new_value: int):
        start_x = int(start_x)
        start_y = int(start_y)
        # Use world coordinates for infinite expansion
        target = layer.get_world(start_x, start_y)
        if int(target) == int(new_value):
            return
        stack = [(start_x, start_y)]
        visited = set()
        while stack:
            x, y = stack.pop()
            if (x, y) in visited:
                continue
            visited.add((x, y))
            if layer.get_world(x, y) != target:
                continue
            self._apply_tile_at(layer, x, y, new_value)
            # Expand in all four directions
            stack.append((x - 1, y))
            stack.append((x + 1, y))
            stack.append((x, y - 1))
            stack.append((x, y + 1))

    def _draw_tilemap_overlay(self):
        target = self._get_selected_tilemap_target()
        if not target:
            return
        entity, transform, tilemap, layer, _layer_index = target
        cell_w = max(1, int(getattr(tilemap, "cell_width", tilemap.tileset.tile_width)))
        cell_h = max(1, int(getattr(tilemap, "cell_height", tilemap.tileset.tile_height)))
        origin_x = float(transform.x)
        origin_y = float(transform.y)

        # Visible bounds in world space (approx)
        left_world, top_world = self._screen_to_world(0, 0)
        right_world, bottom_world = self._screen_to_world(self.surface.get_width(), self.surface.get_height())
        min_x = min(left_world, right_world)
        max_x = max(left_world, right_world)
        min_y = min(top_world, bottom_world)
        max_y = max(top_world, bottom_world)

        # For infinite tilemap, draw grid within visible bounds
        start_tx = int((min_x - origin_x) // cell_w) - 1
        end_tx = int((max_x - origin_x) // cell_w) + 1
        start_ty = int((min_y - origin_y) // cell_h) - 1
        end_ty = int((max_y - origin_y) // cell_h) + 1

        # Grid lines
        grid_color = (255, 255, 255, 70)
        line_w = max(1, int(1 * self.camera_zoom))
        for tx in range(start_tx, end_tx + 2):
            wx = origin_x + (tx * cell_w)
            x1, y1 = self._world_to_screen(wx, origin_y + start_ty * cell_h)
            x2, y2 = self._world_to_screen(wx, origin_y + (end_ty + 1) * cell_h)
            pygame.draw.line(self.surface, grid_color, (int(x1), int(y1)), (int(x2), int(y2)), line_w)
        for ty in range(start_ty, end_ty + 2):
            wy = origin_y + (ty * cell_h)
            x1, y1 = self._world_to_screen(origin_x + start_tx * cell_w, wy)
            x2, y2 = self._world_to_screen(origin_x + (end_tx + 1) * cell_w, wy)
            pygame.draw.line(self.surface, grid_color, (int(x1), int(y1)), (int(x2), int(y2)), line_w)

        # Hover cell highlight
        if self.last_mouse_pos:
            world_x, world_y = self._screen_to_world(self.last_mouse_pos.x(), self.last_mouse_pos.y())
            tx, ty = self._world_to_tile(world_x, world_y, transform, tilemap)
            wx0 = origin_x + tx * cell_w
            wy0 = origin_y + ty * cell_h
            sx0, sy0 = self._world_to_screen(wx0, wy0)
            sx1, sy1 = self._world_to_screen(wx0 + cell_w, wy0 + cell_h)
            rect = pygame.Rect(
                int(min(sx0, sx1)),
                int(min(sy0, sy1)),
                max(1, int(abs(sx1 - sx0))),
                max(1, int(abs(sy1 - sy0))),
            )
            hover_color = (255, 255, 100, 40)
            pygame.draw.rect(self.surface, hover_color, rect, max(1, int(2 * self.camera_zoom)))

    def _get_primary_camera_capture_polygon(self):
        if not self.scene or not self.scene.world:
            return None
        camera_entries = []
        for entity in self.scene.world.entities:
            transform = entity.get_component(Transform)
            camera = entity.get_component(CameraComponent)
            if not transform or not camera or not camera.active:
                continue
            if camera.viewport_width <= 0 or camera.viewport_height <= 0:
                continue
            camera_entries.append((transform, camera))
        if not camera_entries:
            return None
        camera_entries.sort(key=lambda item: item[1].priority)
        transform, camera = camera_entries[0]

        render_w = int(self.game_resolution[0]) if self.game_resolution else self.surface.get_width()
        render_h = int(self.game_resolution[1]) if self.game_resolution else self.surface.get_height()
        viewport_w_px = max(1.0, float(render_w) * max(0.0, min(1.0, float(camera.viewport_width))))
        viewport_h_px = max(1.0, float(render_h) * max(0.0, min(1.0, float(camera.viewport_height))))
        camera_zoom = max(0.01, float(camera.zoom))

        world_w = viewport_w_px / camera_zoom
        world_h = viewport_h_px / camera_zoom
        half_w = world_w * 0.5
        half_h = world_h * 0.5

        angle_rad = math.radians(float(transform.rotation) + float(camera.rotation))
        cos_a = math.cos(angle_rad)
        sin_a = math.sin(angle_rad)
        center_x = float(transform.x)
        center_y = float(transform.y)
        local_corners = [
            (-half_w, -half_h),
            (half_w, -half_h),
            (half_w, half_h),
            (-half_w, half_h)
        ]
        screen_points = []
        for local_x, local_y in local_corners:
            world_x = center_x + (local_x * cos_a) - (local_y * sin_a)
            world_y = center_y + (local_x * sin_a) + (local_y * cos_a)
            screen_x, screen_y = self._world_to_screen(world_x, world_y)
            screen_points.append((int(screen_x), int(screen_y)))
        if len(screen_points) != 4:
            return None
        return screen_points

    def _expect_cpu_overlay(self, capture_polygon=None) -> bool:
        """Conservative prediction of CPU overlay drawing after the 3D readback.

        When this returns False, the 3D renderer skips compositing the FBO
        into ``self.surface`` and ``paintEvent`` uses the zero-copy RGB buffer
        directly. Must over-predict (return True) whenever unsure, since a
        missed overlay would leave the surface without the 3D frame.
        """
        if (
            self.selected_entities
            or self.physics_debug_mode
            or self.tilemap_edit_mode
            or capture_polygon
        ):
            return True
        if not self.scene or not self.scene.world:
            return False
        entities = self.scene.world.entities
        # Screen-space UI is rasterized onto the surface by render_ui.
        if self.render_system._get_ui_entities(entities):
            return True
        # Helper-entity icons (cameras, lights, sounds, ...).
        if self.icon_overlay is not None:
            for entity in entities:
                if entity.is_visible() and self.icon_overlay.icon_for(entity) is not None:
                    return True
        return False

    def _get_gizmo_camera(self):
        zoom = max(0.1, float(self.camera_zoom))
        center_x = self.surface.get_width() * 0.5
        center_y = self.surface.get_height() * 0.5
        return (
            self.camera_x - (center_x / zoom),
            self.camera_y - (center_y / zoom),
            zoom
        )

    def hideEvent(self, event):
        if hasattr(self, "timer") and self.timer.isActive() and not self.simulating:
            self.timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        if hasattr(self, "timer") and not self.timer.isActive():
            self.timer.start(16)
        self.mark_dirty()
        super().showEvent(event)

    def leaveEvent(self, event):
        if self._hovered_icon_entity is not None:
            self._hovered_icon_entity = None
            self.mark_dirty()
        super().leaveEvent(event)

    def resizeEvent(self, event):
        # Resize internal pygame surface
        w, h = event.size().width(), event.size().height()
        if w > 0 and h > 0:
            self.surface = pygame.Surface((w, h))
            # Update the render system and lighting system with the new surface
            if self.render_system:
                self.render_system.surface = self.surface
            if self.render3d_system:
                self.render3d_system.target_surface = self.surface
            if self.lighting_system:
                self.lighting_system.surface = self.surface
            if self.ui_system:
                self.ui_system.viewport_size = self.surface.get_size()
        self.mark_dirty()
        super().resizeEvent(event)

    def paintEvent(self, event):
        w, h = self.surface.get_width(), self.surface.get_height()
        # Fast path: wrap the renderer's RGB readback buffer directly (no copy).
        rgb = getattr(self.render3d_system, "last_frame_rgb", None) if self.render3d_system else None
        # The RGB buffer only contains the FBO scene — it predates any CPU
        # overlays (gizmo, selection, icons, UI) drawn onto the surface this
        # frame, so it can't be used when overlays were drawn.
        if (rgb is not None and rgb.shape[0] == h and rgb.shape[1] == w
                and not getattr(self, "_cpu_overlay_drawn", False)):
            self._frame_rgb_buf = rgb  # keep buffer alive for QImage
            image = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
        else:
            # Use tostring to ensure consistent format
            data = pygame.image.tostring(self.surface, 'RGB')
            # QImage needs bytesPerLine for packed RGB data (width * 3)
            image = QImage(data, w, h, w * 3, QImage.Format.Format_RGB888)
        
        # Draw onto the widget
        painter = QPainter(self)
        painter.drawImage(0, 0, image)

    def _screen_to_world(self, screen_x, screen_y):
        if self.render_system and self.scene and self.scene.world:
            return self.render_system.screen_to_world(
                screen_x,
                screen_y,
                entities=self.scene.world.entities
            )
        return (
            (screen_x / self.camera_zoom) + self.camera_x,
            (screen_y / self.camera_zoom) + self.camera_y
        )

    def _world_to_screen(self, world_x, world_y):
        if self.render_system and self.scene and self.scene.world:
            return self.render_system.world_to_screen(
                world_x,
                world_y,
                entities=self.scene.world.entities
            )
        return (
            (world_x - self.camera_x) * self.camera_zoom,
            (world_y - self.camera_y) * self.camera_zoom
        )

    def _build_collider_handles(self):
        handles = []
        for entity in self.selected_entities:
            transform = entity.get_component(Transform)
            if not transform:
                continue

            box = entity.get_component(BoxCollider2D)
            circle = entity.get_component(CircleCollider2D)
            polygon = entity.get_component(PolygonCollider2D)
            occluder = entity.get_component(LightOccluder2D)
            spot_light = entity.get_component(SpotLight2D)
            if not box and not circle and not polygon and not occluder and not spot_light:
                continue

            # Detect if both collider and occluder exist on same entity to offset handles
            has_collider = box or circle or polygon
            has_occluder = occluder is not None
            collider_offset_angle = 45 if (has_collider and has_occluder) else 0
            occluder_offset_angle = 225 if (has_collider and has_occluder) else 0
            collider_offset_dist = 12 if (has_collider and has_occluder) else 0
            occluder_offset_dist = 12 if (has_collider and has_occluder) else 0

            if box:
                center_x = transform.x + box.offset_x
                center_y = transform.y + box.offset_y
                half_w = max(0.5, abs(box.width) * 0.5)
                half_h = max(0.5, abs(box.height) * 0.5)
                handle_defs = [
                    ("width", 1, center_x + half_w, center_y),
                    ("width", -1, center_x - half_w, center_y),
                    ("height", 1, center_x, center_y + half_h),
                    ("height", -1, center_x, center_y - half_h),
                ]
                for attr, direction, world_x, world_y in handle_defs:
                    screen_x, screen_y = self._world_to_screen(world_x, world_y)
                    center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                    dx = screen_x - center_screen_x
                    dy = screen_y - center_screen_y
                    distance = math.hypot(dx, dy)
                    if distance < self.collider_handle_min_screen_distance:
                        if distance == 0:
                            if attr == "width":
                                dx = direction
                                dy = 0
                            else:
                                dx = 0
                                dy = direction
                            distance = 1.0
                        scale = self.collider_handle_min_screen_distance / distance
                        screen_x = center_screen_x + (dx * scale)
                        screen_y = center_screen_y + (dy * scale)
                    # Apply collider offset if both collider and occluder exist
                    if collider_offset_dist > 0:
                        offset_rad = math.radians(collider_offset_angle)
                        screen_x += math.cos(offset_rad) * collider_offset_dist
                        screen_y += math.sin(offset_rad) * collider_offset_dist
                    handles.append({
                        "entity": entity,
                        "component": box,
                        "component_type": BoxCollider2D,
                        "attr": attr,
                        "direction": direction,
                        "center_x": center_x,
                        "center_y": center_y,
                        "screen_x": screen_x,
                        "screen_y": screen_y
                    })
                center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                move_offset = self.collider_handle_min_screen_distance * 0.75
                offset_sx = center_screen_x - move_offset
                offset_sy = center_screen_y - move_offset
                # Apply collider offset if both collider and occluder exist
                if collider_offset_dist > 0:
                    offset_rad = math.radians(collider_offset_angle)
                    offset_sx += math.cos(offset_rad) * collider_offset_dist
                    offset_sy += math.sin(offset_rad) * collider_offset_dist
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": box,
                    "component_type": BoxCollider2D,
                    "attr": "offset",
                    "direction": 0,
                    "center_x": center_x,
                    "center_y": center_y,
                    "screen_x": offset_sx,
                    "screen_y": offset_sy
                })
                # Rotation handle for box
                rot_offset = self.collider_handle_min_screen_distance * 1.2
                rot_sx = center_screen_x + rot_offset
                rot_sy = center_screen_y
                # Apply collider offset if both collider and occluder exist
                if collider_offset_dist > 0:
                    offset_rad = math.radians(collider_offset_angle)
                    rot_sx += math.cos(offset_rad) * collider_offset_dist
                    rot_sy += math.sin(offset_rad) * collider_offset_dist
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": box,
                    "component_type": BoxCollider2D,
                    "attr": "rotation",
                    "direction": 0,
                    "center_x": center_x,
                    "center_y": center_y,
                    "screen_x": rot_sx,
                    "screen_y": rot_sy
                })

            if circle:
                center_x = transform.x + circle.offset_x
                center_y = transform.y + circle.offset_y
                radius = max(0.5, abs(circle.radius))
                handle_defs = [
                    ("radius", 1, center_x + radius, center_y),
                    ("radius", -1, center_x - radius, center_y),
                    ("radius", 1, center_x, center_y + radius),
                    ("radius", -1, center_x, center_y - radius),
                ]
                for _, direction, world_x, world_y in handle_defs:
                    screen_x, screen_y = self._world_to_screen(world_x, world_y)
                    center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                    dx = screen_x - center_screen_x
                    dy = screen_y - center_screen_y
                    distance = math.hypot(dx, dy)
                    if distance < self.collider_handle_min_screen_distance:
                        if distance == 0:
                            dx = direction
                            dy = 0
                            distance = 1.0
                        scale = self.collider_handle_min_screen_distance / distance
                        screen_x = center_screen_x + (dx * scale)
                        screen_y = center_screen_y + (dy * scale)
                    # Apply collider offset if both collider and occluder exist
                    if collider_offset_dist > 0:
                        offset_rad = math.radians(collider_offset_angle)
                        screen_x += math.cos(offset_rad) * collider_offset_dist
                        screen_y += math.sin(offset_rad) * collider_offset_dist
                    handles.append({
                        "entity": entity,
                        "component": circle,
                        "component_type": CircleCollider2D,
                        "attr": "radius",
                        "direction": direction,
                        "center_x": center_x,
                        "center_y": center_y,
                        "screen_x": screen_x,
                        "screen_y": screen_y
                    })
                center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                move_offset = self.collider_handle_min_screen_distance * 0.75
                offset_sx = center_screen_x - move_offset
                offset_sy = center_screen_y - move_offset
                # Apply collider offset if both collider and occluder exist
                if collider_offset_dist > 0:
                    offset_rad = math.radians(collider_offset_angle)
                    offset_sx += math.cos(offset_rad) * collider_offset_dist
                    offset_sy += math.sin(offset_rad) * collider_offset_dist
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": circle,
                    "component_type": CircleCollider2D,
                    "attr": "offset",
                    "direction": 0,
                    "center_x": center_x,
                    "center_y": center_y,
                    "screen_x": offset_sx,
                    "screen_y": offset_sy
                })
                # Rotation handle for circle
                rot_offset = self.collider_handle_min_screen_distance * 1.2
                rot_sx = center_screen_x + rot_offset
                rot_sy = center_screen_y
                # Apply collider offset if both collider and occluder exist
                if collider_offset_dist > 0:
                    offset_rad = math.radians(collider_offset_angle)
                    rot_sx += math.cos(offset_rad) * collider_offset_dist
                    rot_sy += math.sin(offset_rad) * collider_offset_dist
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": circle,
                    "component_type": CircleCollider2D,
                    "attr": "rotation",
                    "direction": 0,
                    "center_x": center_x,
                    "center_y": center_y,
                    "screen_x": rot_sx,
                    "screen_y": rot_sy
                })
            if polygon:
                points = polygon.points
                if len(points) >= 3:
                    world_points = polygon.get_world_points(transform)
                    center_x = sum(point.x for point in world_points) / len(world_points)
                    center_y = sum(point.y for point in world_points) / len(world_points)
                    for index, point in enumerate(world_points):
                        screen_x, screen_y = self._world_to_screen(point.x, point.y)
                        # Apply collider offset if both collider and occluder exist
                        if collider_offset_dist > 0:
                            offset_rad = math.radians(collider_offset_angle)
                            screen_x += math.cos(offset_rad) * collider_offset_dist
                            screen_y += math.sin(offset_rad) * collider_offset_dist
                        handles.append({
                            "entity": entity,
                            "transform": transform,
                            "component": polygon,
                            "component_type": PolygonCollider2D,
                            "attr": "point",
                            "point_index": index,
                            "direction": 0,
                            "center_x": center_x,
                            "center_y": center_y,
                            "screen_x": screen_x,
                            "screen_y": screen_y
                        })
                    center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                    move_offset = self.collider_handle_min_screen_distance * 0.75
                    offset_sx = center_screen_x - move_offset
                    offset_sy = center_screen_y - move_offset
                    # Apply collider offset if both collider and occluder exist
                    if collider_offset_dist > 0:
                        offset_rad = math.radians(collider_offset_angle)
                        offset_sx += math.cos(offset_rad) * collider_offset_dist
                        offset_sy += math.sin(offset_rad) * collider_offset_dist
                    handles.append({
                        "entity": entity,
                        "transform": transform,
                        "component": polygon,
                        "component_type": PolygonCollider2D,
                        "attr": "offset",
                        "direction": 0,
                        "center_x": center_x,
                        "center_y": center_y,
                        "screen_x": offset_sx,
                        "screen_y": offset_sy
                    })
                    # Rotation handle for polygon
                    rot_offset = self.collider_handle_min_screen_distance * 1.2
                    rot_sx = center_screen_x + rot_offset
                    rot_sy = center_screen_y
                    # Apply collider offset if both collider and occluder exist
                    if collider_offset_dist > 0:
                        offset_rad = math.radians(collider_offset_angle)
                        rot_sx += math.cos(offset_rad) * collider_offset_dist
                        rot_sy += math.sin(offset_rad) * collider_offset_dist
                    handles.append({
                        "entity": entity,
                        "transform": transform,
                        "component": polygon,
                        "component_type": PolygonCollider2D,
                        "attr": "rotation",
                        "direction": 0,
                        "center_x": center_x,
                        "center_y": center_y,
                        "screen_x": rot_sx,
                        "screen_y": rot_sy
                    })

            # LightOccluder2D handles
            occluder = entity.get_component(LightOccluder2D)
            if occluder:
                center_x = transform.x + occluder.offset_x
                center_y = transform.y + occluder.offset_y
                if occluder.shape == "box":
                    half_w = max(0.5, abs(occluder.width) * 0.5)
                    half_h = max(0.5, abs(occluder.height) * 0.5)
                    handle_defs = [
                        ("width", 1, center_x + half_w, center_y),
                        ("width", -1, center_x - half_w, center_y),
                        ("height", 1, center_x, center_y + half_h),
                        ("height", -1, center_x, center_y - half_h),
                    ]
                    for attr, direction, world_x, world_y in handle_defs:
                        screen_x, screen_y = self._world_to_screen(world_x, world_y)
                        center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                        dx = screen_x - center_screen_x
                        dy = screen_y - center_screen_y
                        distance = math.hypot(dx, dy)
                        if distance < self.collider_handle_min_screen_distance:
                            if distance == 0:
                                if attr == "width":
                                    dx = direction
                                    dy = 0
                                else:
                                    dx = 0
                                    dy = direction
                                distance = 1.0
                            scale = self.collider_handle_min_screen_distance / distance
                            screen_x = center_screen_x + (dx * scale)
                            screen_y = center_screen_y + (dy * scale)
                        # Apply occluder offset if both collider and occluder exist
                        if occluder_offset_dist > 0:
                            offset_rad = math.radians(occluder_offset_angle)
                            screen_x += math.cos(offset_rad) * occluder_offset_dist
                            screen_y += math.sin(offset_rad) * occluder_offset_dist
                        handles.append({
                            "entity": entity,
                            "component": occluder,
                            "component_type": LightOccluder2D,
                            "attr": attr,
                            "direction": direction,
                            "center_x": center_x,
                            "center_y": center_y,
                            "screen_x": screen_x,
                            "screen_y": screen_y
                        })
                elif occluder.shape == "circle":
                    occ_radius = max(0.5, abs(occluder.radius))
                    handle_defs = [
                        ("radius", 1, center_x + occ_radius, center_y),
                        ("radius", -1, center_x - occ_radius, center_y),
                        ("radius", 1, center_x, center_y + occ_radius),
                        ("radius", -1, center_x, center_y - occ_radius),
                    ]
                    for _, direction, world_x, world_y in handle_defs:
                        screen_x, screen_y = self._world_to_screen(world_x, world_y)
                        center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                        dx = screen_x - center_screen_x
                        dy = screen_y - center_screen_y
                        distance = math.hypot(dx, dy)
                        if distance < self.collider_handle_min_screen_distance:
                            if distance == 0:
                                dx = direction
                                dy = 0
                                distance = 1.0
                            scale = self.collider_handle_min_screen_distance / distance
                            screen_x = center_screen_x + (dx * scale)
                            screen_y = center_screen_y + (dy * scale)
                        # Apply occluder offset if both collider and occluder exist
                        if occluder_offset_dist > 0:
                            offset_rad = math.radians(occluder_offset_angle)
                            screen_x += math.cos(offset_rad) * occluder_offset_dist
                            screen_y += math.sin(offset_rad) * occluder_offset_dist
                        handles.append({
                            "entity": entity,
                            "component": occluder,
                            "component_type": LightOccluder2D,
                            "attr": "radius",
                            "direction": direction,
                            "center_x": center_x,
                            "center_y": center_y,
                            "screen_x": screen_x,
                            "screen_y": screen_y
                        })
                elif occluder.shape == "polygon" and len(occluder.points) >= 3:
                    world_points = [
                        (transform.x + occluder.offset_x + p.x, transform.y + occluder.offset_y + p.y)
                        for p in occluder.points
                    ]
                    center_x = sum(p[0] for p in world_points) / len(world_points)
                    center_y = sum(p[1] for p in world_points) / len(world_points)
                    for index, (world_x, world_y) in enumerate(world_points):
                        screen_x, screen_y = self._world_to_screen(world_x, world_y)
                        # Apply occluder offset if both collider and occluder exist
                        if occluder_offset_dist > 0:
                            offset_rad = math.radians(occluder_offset_angle)
                            screen_x += math.cos(offset_rad) * occluder_offset_dist
                            screen_y += math.sin(offset_rad) * occluder_offset_dist
                        handles.append({
                            "entity": entity,
                            "transform": transform,
                            "component": occluder,
                            "component_type": LightOccluder2D,
                            "attr": "point",
                            "point_index": index,
                            "direction": 0,
                            "center_x": center_x,
                            "center_y": center_y,
                            "screen_x": screen_x,
                            "screen_y": screen_y
                        })

                # Offset handle for all occluder shapes
                center_screen_x, center_screen_y = self._world_to_screen(center_x, center_y)
                move_offset = self.collider_handle_min_screen_distance * 0.75
                offset_sx = center_screen_x - move_offset
                offset_sy = center_screen_y - move_offset
                # Apply occluder offset if both collider and occluder exist
                if occluder_offset_dist > 0:
                    offset_rad = math.radians(occluder_offset_angle)
                    offset_sx += math.cos(offset_rad) * occluder_offset_dist
                    offset_sy += math.sin(offset_rad) * occluder_offset_dist
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": occluder,
                    "component_type": LightOccluder2D,
                    "attr": "offset",
                    "direction": 0,
                    "center_x": center_x,
                    "center_y": center_y,
                    "screen_x": offset_sx,
                    "screen_y": offset_sy
                })
                # Rotation handle for occluder
                rot_offset = self.collider_handle_min_screen_distance * 1.2
                rot_sx = center_screen_x + rot_offset
                rot_sy = center_screen_y
                # Apply occluder offset if both collider and occluder exist
                if occluder_offset_dist > 0:
                    offset_rad = math.radians(occluder_offset_angle)
                    rot_sx += math.cos(offset_rad) * occluder_offset_dist
                    rot_sy += math.sin(offset_rad) * occluder_offset_dist
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": occluder,
                    "component_type": LightOccluder2D,
                    "attr": "rotation",
                    "direction": 0,
                    "center_x": center_x,
                    "center_y": center_y,
                    "screen_x": rot_sx,
                    "screen_y": rot_sy
                })

            # SpotLight2D handles: angle, cone_angle, offset
            if spot_light:
                sl_cx = transform.x + spot_light.offset_x
                sl_cy = transform.y + spot_light.offset_y
                sl_screen_cx, sl_screen_cy = self._world_to_screen(sl_cx, sl_cy)
                sl_radius_screen = max(self.collider_handle_min_screen_distance, spot_light.radius * self.camera_zoom)

                # Angle handle — placed at the tip of the direction vector
                angle_rad = math.radians(spot_light.angle)
                angle_hx = sl_screen_cx + math.cos(angle_rad) * sl_radius_screen
                angle_hy = sl_screen_cy + math.sin(angle_rad) * sl_radius_screen
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": spot_light,
                    "component_type": SpotLight2D,
                    "attr": "angle",
                    "direction": 0,
                    "center_x": sl_cx,
                    "center_y": sl_cy,
                    "screen_x": angle_hx,
                    "screen_y": angle_hy
                })

                # Cone angle handles — placed at the edges of the cone
                half_cone = spot_light.cone_angle
                for cone_dir in (1, -1):
                    cone_edge_rad = math.radians(spot_light.angle + half_cone * cone_dir)
                    cone_dist = sl_radius_screen * 0.7
                    cone_hx = sl_screen_cx + math.cos(cone_edge_rad) * cone_dist
                    cone_hy = sl_screen_cy + math.sin(cone_edge_rad) * cone_dist
                    handles.append({
                        "entity": entity,
                        "transform": transform,
                        "component": spot_light,
                        "component_type": SpotLight2D,
                        "attr": "cone_angle",
                        "direction": cone_dir,
                        "center_x": sl_cx,
                        "center_y": sl_cy,
                        "screen_x": cone_hx,
                        "screen_y": cone_hy
                    })

                # Offset handle — at the center of the light
                move_offset = self.collider_handle_min_screen_distance * 0.75
                handles.append({
                    "entity": entity,
                    "transform": transform,
                    "component": spot_light,
                    "component_type": SpotLight2D,
                    "attr": "offset",
                    "direction": 0,
                    "center_x": sl_cx,
                    "center_y": sl_cy,
                    "screen_x": sl_screen_cx - move_offset,
                    "screen_y": sl_screen_cy - move_offset
                })

        return handles

    def _draw_physics_debug(self):
        selected_collider_color = (255, 230, 80)
        handle_color = (255, 130, 80)
        move_handle_color = (90, 245, 120)
        rotation_handle_color = (255, 200, 100)

        handles = self._build_collider_handles()

        for entity in self.selected_entities:
            transform = entity.get_component(Transform)
            if not transform:
                continue

            box = entity.get_component(BoxCollider2D)
            circle = entity.get_component(CircleCollider2D)
            polygon = entity.get_component(PolygonCollider2D)
            occluder = entity.get_component(LightOccluder2D)
            spot_light = entity.get_component(SpotLight2D)
            if not box and not circle and not polygon and not occluder and not spot_light:
                continue

            color = selected_collider_color

            if box:
                center_x = transform.x + box.offset_x
                center_y = transform.y + box.offset_y
                half_w = max(0.5, abs(box.width) * 0.5)
                half_h = max(0.5, abs(box.height) * 0.5)
                # Apply component rotation
                total_rot = (transform.rotation + box.rotation) % 360
                if abs(total_rot) < 0.001 or abs(total_rot - 360) < 0.001:
                    # Axis-aligned
                    left_top = self._world_to_screen(center_x - half_w, center_y - half_h)
                    right_bottom = self._world_to_screen(center_x + half_w, center_y + half_h)
                    rect = pygame.Rect(
                        int(min(left_top[0], right_bottom[0])),
                        int(min(left_top[1], right_bottom[1])),
                        max(1, int(abs(right_bottom[0] - left_top[0]))),
                        max(1, int(abs(right_bottom[1] - left_top[1])))
                    )
                    pygame.draw.rect(self.surface, color, rect, 2)
                else:
                    # Rotated box
                    rad = math.radians(total_rot)
                    cos_a = math.cos(rad)
                    sin_a = math.sin(rad)
                    corners = [(-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h)]
                    screen_pts = []
                    for lx, ly in corners:
                        rx = lx * cos_a - ly * sin_a + center_x
                        ry = lx * sin_a + ly * cos_a + center_y
                        sx, sy = self._world_to_screen(rx, ry)
                        screen_pts.append((int(sx), int(sy)))
                    if len(screen_pts) >= 3:
                        pygame.draw.polygon(self.surface, color, screen_pts, 2)

            if circle:
                center_x = transform.x + circle.offset_x
                center_y = transform.y + circle.offset_y
                screen_x, screen_y = self._world_to_screen(center_x, center_y)
                screen_radius = max(1, int(abs(circle.radius) * self.camera_zoom))
                pygame.draw.circle(self.surface, color, (int(screen_x), int(screen_y)), screen_radius, 2)
            if polygon and len(polygon.points) >= 3:
                screen_points = []
                for point in polygon.get_world_points(transform):
                    screen_x, screen_y = self._world_to_screen(point.x, point.y)
                    screen_points.append((int(screen_x), int(screen_y)))
                if len(screen_points) >= 3:
                    pygame.draw.polygon(self.surface, color, screen_points, 2)

            if occluder:
                occ_color = (200, 180, 60)  # Distinct from collider yellow
                cx = transform.x + occluder.offset_x
                cy = transform.y + occluder.offset_y
                if occluder.shape == "box":
                    hw = max(0.5, abs(occluder.width) * 0.5)
                    hh = max(0.5, abs(occluder.height) * 0.5)
                    # Apply component rotation
                    total_rot = (transform.rotation + occluder.rotation) % 360
                    if abs(total_rot) < 0.001 or abs(total_rot - 360) < 0.001:
                        # Axis-aligned
                        lt = self._world_to_screen(cx - hw, cy - hh)
                        rb = self._world_to_screen(cx + hw, cy + hh)
                        r = pygame.Rect(
                            int(min(lt[0], rb[0])), int(min(lt[1], rb[1])),
                            max(1, int(abs(rb[0] - lt[0]))), max(1, int(abs(rb[1] - lt[1])))
                        )
                        pygame.draw.rect(self.surface, occ_color, r, 2)
                    else:
                        # Rotated box
                        rad = math.radians(total_rot)
                        cos_a = math.cos(rad)
                        sin_a = math.sin(rad)
                        corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
                        screen_pts = []
                        for lx, ly in corners:
                            rx = lx * cos_a - ly * sin_a + cx
                            ry = lx * sin_a + ly * cos_a + cy
                            sx, sy = self._world_to_screen(rx, ry)
                            screen_pts.append((int(sx), int(sy)))
                        if len(screen_pts) >= 3:
                            pygame.draw.polygon(self.surface, occ_color, screen_pts, 2)
                elif occluder.shape == "circle":
                    sx, sy = self._world_to_screen(cx, cy)
                    sr = max(1, int(abs(occluder.radius) * self.camera_zoom))
                    pygame.draw.circle(self.surface, occ_color, (int(sx), int(sy)), sr, 2)
                elif occluder.shape == "polygon" and len(occluder.points) >= 3:
                    pts = []
                    for p in occluder.points:
                        wx = transform.x + occluder.offset_x + p.x
                        wy = transform.y + occluder.offset_y + p.y
                        sx, sy = self._world_to_screen(wx, wy)
                        pts.append((int(sx), int(sy)))
                    if len(pts) >= 3:
                        pygame.draw.polygon(self.surface, occ_color, pts, 2)

                # Draw shadow preview for occluder
                self._draw_shadow_preview_for_occluder(occluder, transform)

            if spot_light:
                sl_color = (120, 200, 255)  # Light blue for spot light
                sl_cx = transform.x + spot_light.offset_x
                sl_cy = transform.y + spot_light.offset_y
                sl_scx, sl_scy = self._world_to_screen(sl_cx, sl_cy)
                sl_sr = max(1, int(spot_light.radius * self.camera_zoom))
                # Draw outer radius circle (dashed feel via thinner line)
                pygame.draw.circle(self.surface, sl_color, (int(sl_scx), int(sl_scy)), sl_sr, 1)
                # Draw cone edges
                angle_rad = math.radians(spot_light.angle)
                half_cone = spot_light.cone_angle
                for cone_dir in (1, -1):
                    edge_rad = math.radians(spot_light.angle + half_cone * cone_dir)
                    ex = sl_scx + math.cos(edge_rad) * sl_sr
                    ey = sl_scy + math.sin(edge_rad) * sl_sr
                    pygame.draw.line(self.surface, sl_color, (int(sl_scx), int(sl_scy)), (int(ex), int(ey)), 2)
                # Draw direction line
                dir_ex = sl_scx + math.cos(angle_rad) * sl_sr
                dir_ey = sl_scy + math.sin(angle_rad) * sl_sr
                pygame.draw.line(self.surface, sl_color, (int(sl_scx), int(sl_scy)), (int(dir_ex), int(dir_ey)), 1)
                # Draw cone arc
                n_arc = 20
                start_angle = spot_light.angle - half_cone
                end_angle = spot_light.angle + half_cone
                arc_pts = []
                for i in range(n_arc + 1):
                    t = start_angle + (end_angle - start_angle) * i / n_arc
                    r = math.radians(t)
                    arc_pts.append((int(sl_scx + math.cos(r) * sl_sr), int(sl_scy + math.sin(r) * sl_sr)))
                if len(arc_pts) >= 2:
                    pygame.draw.lines(self.surface, sl_color, False, arc_pts, 2)

        spot_angle_color = (100, 180, 255)   # Blue for spot angle handle
        spot_cone_color = (160, 120, 255)    # Purple for spot cone handles

        for handle in handles:
            is_spot = handle.get("component_type") is SpotLight2D
            if handle["attr"] == "offset":
                color = move_handle_color
                handle_size = self.collider_handle_size + 4
            elif handle["attr"] == "rotation":
                color = rotation_handle_color
                handle_size = self.collider_handle_size
            elif is_spot and handle["attr"] == "angle":
                color = spot_angle_color
                handle_size = self.collider_handle_size + 2
            elif is_spot and handle["attr"] == "cone_angle":
                color = spot_cone_color
                handle_size = self.collider_handle_size
            else:
                color = handle_color
                handle_size = self.collider_handle_size
            rect = pygame.Rect(
                int(handle["screen_x"]) - (handle_size // 2),
                int(handle["screen_y"]) - (handle_size // 2),
                handle_size,
                handle_size
            )
            if handle["attr"] == "offset":
                pygame.draw.circle(self.surface, color, rect.center, handle_size // 2)
                pygame.draw.circle(self.surface, (20, 20, 20), rect.center, handle_size // 2, 1)
            elif handle["attr"] == "rotation":
                pygame.draw.circle(self.surface, color, rect.center, handle_size // 2)
                pygame.draw.circle(self.surface, (20, 20, 20), rect.center, handle_size // 2, 2)
            elif is_spot and handle["attr"] == "angle":
                # Diamond shape for angle handle
                cx, cy = rect.center
                hs = handle_size // 2
                diamond = [(cx, cy - hs), (cx + hs, cy), (cx, cy + hs), (cx - hs, cy)]
                pygame.draw.polygon(self.surface, color, diamond)
                pygame.draw.polygon(self.surface, (20, 20, 20), diamond, 1)
            elif is_spot and handle["attr"] == "cone_angle":
                # Triangle shape for cone handles
                cx, cy = rect.center
                hs = handle_size // 2
                triangle = [(cx, cy - hs), (cx + hs, cy + hs), (cx - hs, cy + hs)]
                pygame.draw.polygon(self.surface, color, triangle)
                pygame.draw.polygon(self.surface, (20, 20, 20), triangle, 1)
            else:
                pygame.draw.rect(self.surface, color, rect)
                pygame.draw.rect(self.surface, (20, 20, 20), rect, 1)

    def _draw_shadow_preview_for_occluder(self, occluder: LightOccluder2D, transform: Transform):
        """Draw shadow preview extending from occluder using shadow_extend setting."""
        shadow_color = (50, 30, 80, 100)  # Semi-transparent purple for shadow preview
        
        # Get occluder polygon in world space
        occluder_poly = []
        cx = transform.x + occluder.offset_x
        cy = transform.y + occluder.offset_y
        
        if occluder.shape == "box":
            hw = max(0.5, abs(occluder.width) * 0.5)
            hh = max(0.5, abs(occluder.height) * 0.5)
            total_rot = (transform.rotation + occluder.rotation) % 360
            rad = math.radians(total_rot)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
            corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
            for lx, ly in corners:
                rx = lx * cos_a - ly * sin_a + cx
                ry = lx * sin_a + ly * cos_a + cy
                occluder_poly.append((rx, ry))
        elif occluder.shape == "circle":
            # For circle, draw a simple shadow cone extending outward
            sr = max(0.5, abs(occluder.radius))
            for i in range(8):
                angle = (i / 8) * 2 * math.pi
                x = cx + sr * math.cos(angle)
                y = cy + sr * math.sin(angle)
                occluder_poly.append((x, y))
        elif occluder.shape == "polygon" and len(occluder.points) >= 3:
            for p in occluder.points:
                wx = cx + p.x
                wy = cy + p.y
                occluder_poly.append((wx, wy))
        
        if len(occluder_poly) < 2:
            return
        
        # Draw shadow volume extending from each edge
        shadow_color_rgb = shadow_color[:3]
        for i in range(len(occluder_poly)):
            p1 = occluder_poly[i]
            p2 = occluder_poly[(i + 1) % len(occluder_poly)]
            
            # Calculate edge midpoint and direction
            mid_x = (p1[0] + p2[0]) * 0.5
            mid_y = (p1[1] + p2[1]) * 0.5
            
            # Direction from center to edge midpoint
            dx = mid_x - cx
            dy = mid_y - cy
            dist = math.hypot(dx, dy)
            if dist < 0.001:
                continue
            
            # Normalize and extend
            nx = dx / dist
            ny = dy / dist
            
            # Shadow volume extends outward
            shadow_end_x = mid_x + nx * self.shadow_extend
            shadow_end_y = mid_y + ny * self.shadow_extend
            
            # Convert to screen coordinates
            screen_mid = self._world_to_screen(mid_x, mid_y)
            screen_end = self._world_to_screen(shadow_end_x, shadow_end_y)
            
            # Draw shadow line (thin, semi-transparent)
            pygame.draw.line(self.surface, shadow_color_rgb, 
                           (int(screen_mid[0]), int(screen_mid[1])),
                           (int(screen_end[0]), int(screen_end[1])), 1)

    def _hit_test_collider_handle(self, mouse_pos):
        x, y = mouse_pos
        best = None
        best_dist = float("inf")
        for handle in self._build_collider_handles():
            if handle["attr"] == "offset":
                hit_radius = ((self.collider_handle_size + 4) * 0.5) + 4
            else:
                hit_radius = (self.collider_handle_size * 0.5) + 4
            dx = handle["screen_x"] - x
            dy = handle["screen_y"] - y
            dist = math.hypot(dx, dy)
            if dist <= hit_radius and dist < best_dist:
                best = handle
                best_dist = dist
        return best

    def _begin_collider_resize(self, handle, mouse_pos):
        entity = handle["entity"]
        if entity not in self.selected_entities:
            self.selected_entities = [entity]
            self.gizmo.set_targets(self.selected_entities)
            self.entity_selected.emit(self.selected_entities)

        comp = handle["component"]
        attr = handle["attr"]
        state = {
            "entity": entity,
            "component": comp,
            "component_type": handle["component_type"],
            "attr": attr,
            "direction": handle["direction"],
            "center_x": handle["center_x"],
            "center_y": handle["center_y"],
        }
        if attr == "offset":
            transform = entity.get_component(Transform)
            if not transform:
                return
            mouse_world_x, mouse_world_y = self._screen_to_world(mouse_pos[0], mouse_pos[1])
            state["transform"] = transform
            state["grab_dx"] = mouse_world_x - handle["center_x"]
            state["grab_dy"] = mouse_world_y - handle["center_y"]
            state["old_offset_x"] = comp.offset_x
            state["old_offset_y"] = comp.offset_y
        elif attr == "rotation":
            comp = handle["component"]
            state["old_rotation"] = comp.rotation
            mouse_world_x, mouse_world_y = self._screen_to_world(mouse_pos[0], mouse_pos[1])
            state["initial_angle"] = math.atan2(
                mouse_world_y - handle["center_y"],
                mouse_world_x - handle["center_x"]
            )
        elif attr == "angle" and handle["component_type"] is SpotLight2D:
            state["old_value"] = comp.angle
        elif attr == "cone_angle" and handle["component_type"] is SpotLight2D:
            state["old_value"] = comp.cone_angle
        elif attr == "point":
            transform = entity.get_component(Transform)
            if not transform:
                return
            state["transform"] = transform
            state["point_index"] = handle.get("point_index", -1)
            state["old_points"] = [Vector2(point.x, point.y) for point in comp.points]
        else:
            state["old_value"] = getattr(comp, attr)
        self.collider_drag_state = state

    def _update_collider_resize(self, mouse_pos):
        if not self.collider_drag_state:
            return
        world_x, world_y = self._screen_to_world(mouse_pos[0], mouse_pos[1])
        state = self.collider_drag_state
        comp = state["component"]
        attr = state["attr"]
        direction = state["direction"]
        cx = state["center_x"]
        cy = state["center_y"]

        if attr == "width":
            if direction > 0:
                new_width = max(1.0, (world_x - cx) * 2.0)
            else:
                new_width = max(1.0, (cx - world_x) * 2.0)
            comp.width = new_width
        elif attr == "height":
            if direction > 0:
                new_height = max(1.0, (world_y - cy) * 2.0)
            else:
                new_height = max(1.0, (cy - world_y) * 2.0)
            comp.height = new_height
        elif attr == "radius":
            dx = world_x - cx
            dy = world_y - cy
            comp.radius = max(0.5, math.hypot(dx, dy))
        elif attr == "rotation":
            comp = state["component"]
            current_angle = math.atan2(
                world_y - cy,
                world_x - cx
            )
            angle_delta = current_angle - state["initial_angle"]
            comp.rotation = state["old_rotation"] + math.degrees(angle_delta)
        elif attr == "angle" and state["component_type"] is SpotLight2D:
            # Angle = direction from center to mouse in degrees
            screen_cx, screen_cy = self._world_to_screen(cx, cy)
            mouse_sx, mouse_sy = mouse_pos
            comp.angle = math.degrees(math.atan2(mouse_sy - screen_cy, mouse_sx - screen_cx))
        elif attr == "cone_angle" and state["component_type"] is SpotLight2D:
            # Cone angle = angular distance from direction to mouse
            screen_cx, screen_cy = self._world_to_screen(cx, cy)
            mouse_sx, mouse_sy = mouse_pos
            mouse_angle = math.degrees(math.atan2(mouse_sy - screen_cy, mouse_sx - screen_cx))
            delta = abs(mouse_angle - comp.angle)
            if delta > 180:
                delta = 360 - delta
            comp.cone_angle = max(1.0, min(180.0, delta))
        elif attr == "offset":
            transform = state["transform"]
            center_x = world_x - state["grab_dx"]
            center_y = world_y - state["grab_dy"]
            comp.offset_x = center_x - transform.x
            comp.offset_y = center_y - transform.y
        elif attr == "point":
            transform = state["transform"]
            point_index = state["point_index"]
            if point_index < 0 or point_index >= len(comp.points):
                return
            new_points = [Vector2(point.x, point.y) for point in comp.points]
            new_points[point_index] = comp.world_to_local_point(transform, world_x, world_y)
            comp.points = new_points

    def _commit_collider_resize(self):
        state = self.collider_drag_state
        if not state:
            return

        comp = state["component"]
        attr = state["attr"]
        mw = self.window()
        if not hasattr(mw, "undo_manager"):
            return

        if attr == "rotation":
            comp = state["component"]
            old_rotation = state["old_rotation"]
            new_rotation = comp.rotation
            if abs(new_rotation - old_rotation) > 1e-6:
                mw.undo_manager.push(PropertyChangeCommand(
                    [state["entity"]],
                    state["component_type"],
                    "rotation",
                    [old_rotation],
                    new_rotation
                ))
            return
        if attr == "offset":
            old_offset_x = state["old_offset_x"]
            old_offset_y = state["old_offset_y"]
            new_offset_x = comp.offset_x
            new_offset_y = comp.offset_y
            if abs(new_offset_x - old_offset_x) > 1e-6 or abs(new_offset_y - old_offset_y) > 1e-6:
                mw.undo_manager.push(MultiPropertyChangeCommand(
                    [state["entity"]],
                    state["component_type"],
                    ["offset_x", "offset_y"],
                    [[old_offset_x], [old_offset_y]],
                    [new_offset_x, new_offset_y]
                ))
            return
        if attr == "point":
            old_points = state["old_points"]
            new_points = [Vector2(point.x, point.y) for point in comp.points]
            if len(old_points) != len(new_points):
                changed = True
            else:
                changed = any(
                    abs(old_points[index].x - new_points[index].x) > 1e-6
                    or abs(old_points[index].y - new_points[index].y) > 1e-6
                    for index in range(len(new_points))
                )
            if changed:
                mw.undo_manager.push(PropertyChangeCommand(
                    [state["entity"]],
                    state["component_type"],
                    "points",
                    [old_points],
                    new_points
                ))
            return

        old_value = state["old_value"]
        new_value = getattr(comp, attr)
        if abs(new_value - old_value) <= 1e-6:
            return
        mw.undo_manager.push(PropertyChangeCommand(
            [state["entity"]],
            state["component_type"],
            attr,
            [old_value],
            new_value
        ))

    def mousePressEvent(self, event):
        mouse_pos = (event.position().x(), event.position().y())
        if self.simulating:
            self._pie_mouse_pos = mouse_pos
            btn_idx = {
                Qt.MouseButton.LeftButton: 0,
                Qt.MouseButton.MiddleButton: 1,
                Qt.MouseButton.RightButton: 2,
            }.get(event.button())
            if btn_idx is not None:
                self._pie_mouse_buttons[btn_idx] = True
                self._pie_event_queue.append(
                    SimpleNamespace(
                        type=pygame.MOUSEBUTTONDOWN,
                        pos=mouse_pos,
                        button=btn_idx + 1,
                    )
                )
            super().mousePressEvent(event)
            return

        self.mark_dirty()

        # Tilemap edit interaction (takes precedence over selection/gizmo when enabled)
        if event.button() == Qt.MouseButton.LeftButton and self.tilemap_edit_mode:
            target = self._get_selected_tilemap_target()
            if target:
                entity, transform, tilemap, layer, layer_index = target
                world_x, world_y = self._screen_to_world(mouse_pos[0], mouse_pos[1])
                tx, ty = self._world_to_tile(world_x, world_y, transform, tilemap)
                tool = str(self.tilemap_tool)
                if tool in ("paint", "erase"):
                    value = self.tilemap_selected_tile if tool == "paint" else 0
                    self._tilemap_stroke_changes = {}
                    if self._apply_tile_at(layer, tx, ty, value):
                        self.entity_modified.emit(entity)
                    self.last_mouse_pos = event.position()
                    return
                if tool == "picker":
                    picked = layer.get_world(tx, ty)
                    mw = self.window()
                    if mw and hasattr(mw, "tilemap_editor_dock"):
                        mw.tilemap_editor_dock.preview._selected_tile_id = int(picked)
                        mw.tilemap_editor_dock.selected_tile_changed.emit(int(picked))
                        mw.tilemap_editor_dock.preview.update()
                    self.last_mouse_pos = event.position()
                    return
                if tool == "rect":
                    self._tilemap_stroke_changes = {}
                    self._tilemap_rect_start = (tx, ty)
                    self.last_mouse_pos = event.position()
                    return
                if tool == "fill":
                    self._tilemap_stroke_changes = {}
                    self._flood_fill(layer, tx, ty, int(self.tilemap_selected_tile))
                    self._commit_tilemap_stroke(entity, layer_index)
                    self.entity_modified.emit(entity)
                    self.last_mouse_pos = event.position()
                    return
        if event.button() == Qt.MouseButton.LeftButton and self.polygon_point_add_entity:
            if self._add_polygon_point_from_screen(mouse_pos[0], mouse_pos[1]):
                self.last_mouse_pos = event.position()
                return

        if event.button() == Qt.MouseButton.LeftButton and self._occ_point_add_entity:
            if self._add_occ_polygon_point_from_screen(mouse_pos[0], mouse_pos[1]):
                self.last_mouse_pos = event.position()
                return

        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_3d_scene():
                view, proj, eye, w, h = self._get_editor_camera_3d_matrices()
                screen_ui = self._screen_ui_selection()
                if screen_ui:
                    self.screen_gizmo.set_targets(screen_ui)
                    sx, sy = self._ui_viewport_scale()
                    if self.screen_gizmo.handle_event("MOUSEBUTTONDOWN", mouse_pos, sx, sy):
                        self.gizmo_interaction_active = True
                        self.capture_start_states()
                        self.last_mouse_pos = event.position()
                        return
                else:
                    self.gizmo3d.set_targets(self.selected_entities)
                    if self.gizmo3d.handle_event("MOUSEBUTTONDOWN", mouse_pos, view, proj, w, h, eye):
                        self.gizmo_interaction_active = True
                        self.capture_start_states()
                        self.last_mouse_pos = event.position()
                        return

                clicked_entity = self._pick_entity_3d(mouse_pos)
                ctrl_pressed = event.modifiers() & Qt.KeyboardModifier.ControlModifier
                if clicked_entity:
                    if ctrl_pressed:
                        if clicked_entity in self.selected_entities:
                            self.selected_entities.remove(clicked_entity)
                        else:
                            self.selected_entities.append(clicked_entity)
                    else:
                        self.selected_entities = [clicked_entity]
                elif not ctrl_pressed:
                    self.selected_entities = []
                if clicked_entity is None:
                    self._marquee_start = mouse_pos
                    self._marquee_rect = None
                    self._marquee_ctrl = bool(ctrl_pressed)
                else:
                    self._marquee_start = None
                    self._marquee_rect = None
                self.gizmo3d.set_targets(self.selected_entities)
                self.entity_selected.emit(self.selected_entities)
                self.last_mouse_pos = event.position()
                super().mousePressEvent(event)
                return

            if self.physics_debug_mode:
                handle = self._hit_test_collider_handle(mouse_pos)
                if handle:
                    self._begin_collider_resize(handle, mouse_pos)
                    self.last_mouse_pos = event.position()
                    return

            gizmo_cam_x, gizmo_cam_y, gizmo_zoom = self._get_gizmo_camera()
            if self.gizmo.handle_event("MOUSEBUTTONDOWN", mouse_pos, gizmo_cam_x, gizmo_cam_y, gizmo_zoom):
                self.gizmo_interaction_active = True
                self.capture_start_states()
                return

        if event.button() == Qt.MouseButton.LeftButton:
            
            # Picking logic
            x, y = mouse_pos
            world_x, world_y = self._screen_to_world(x, y)
            
            clicked_entity = None
            
            # Iterate in reverse order to select top-most entity first
            for entity in reversed(self.scene.world.entities):
                if not entity.is_visible():
                    continue
                transform = entity.get_component(Transform)
                if transform:
                    # UI widgets live in screen space — pick by their rendered
                    # pixel rect (same bounds as the selection box).
                    ui_w, ui_h = measure_ui_entity(entity)
                    if ui_w > 0 and ui_h > 0 and self._is_screen_ui_entity(entity):
                        ui_rect = self._ui_selection_rect_px(entity)
                        if ui_rect is not None and ui_rect.collidepoint(x, y):
                            clicked_entity = entity
                            break
                        continue

                    sprite = entity.get_component(SpriteRenderer)

                    if sprite:
                        # sprite.width/height are already scaled (world size)
                        w = abs(sprite.width)
                        h = abs(sprite.height)
                    else:
                        # Default 50x50 needs scaling
                        w = abs(50 * transform.scale_x)
                        h = abs(50 * transform.scale_y)
                    
                    # Rotate AABB
                    if transform.rotation != 0:
                        rad = math.radians(transform.rotation)
                        sin_a = abs(math.sin(rad))
                        cos_a = abs(math.cos(rad))
                        final_w = w * cos_a + h * sin_a
                        final_h = w * sin_a + h * cos_a
                    else:
                        final_w = w
                        final_h = h

                    # Center of the drawn sprite: the pivot sits on the
                    # transform position, so the center is offset by
                    # (0.5 - pivot) * size (rotated with the entity).
                    pivot = transform.pivot
                    rad = math.radians(transform.rotation)
                    cos_r, sin_r = math.cos(rad), math.sin(rad)
                    off_x = (0.5 - pivot.x) * w
                    off_y = (0.5 - pivot.y) * h
                    cx = transform.x + off_x * cos_r - off_y * sin_r
                    cy = transform.y + off_x * sin_r + off_y * cos_r

                    left = cx - final_w / 2
                    right = cx + final_w / 2
                    top = cy - final_h / 2
                    bottom = cy + final_h / 2
                    
                    if left <= world_x <= right and top <= world_y <= bottom:
                        clicked_entity = entity
                        break
            
            modifiers = event.modifiers()
            ctrl_pressed = modifiers & Qt.KeyboardModifier.ControlModifier
            
            if clicked_entity:
                if ctrl_pressed:
                    if clicked_entity in self.selected_entities:
                        self.selected_entities.remove(clicked_entity)
                    else:
                        self.selected_entities.append(clicked_entity)
                else:
                    self.selected_entities = [clicked_entity]
                    
                # If we clicked an entity (even if already selected), start dragging
                # Only if not Ctrl-click (which toggles selection)
                if not ctrl_pressed:
                    self.dragging = True
                    self.capture_start_states()
                self._marquee_start = None
                self._marquee_rect = None
            else:
                if not ctrl_pressed:
                    self.selected_entities = []
                # Empty-space press: start a potential marquee selection
                self._marquee_start = mouse_pos
                self._marquee_rect = None
                self._marquee_ctrl = bool(ctrl_pressed)
            
            self.gizmo.set_targets(self.selected_entities)
            self.entity_selected.emit(self.selected_entities)
                
        elif event.button() == Qt.MouseButton.MiddleButton or event.button() == Qt.MouseButton.RightButton:
            self.panning = True
            if event.button() == Qt.MouseButton.RightButton:
                self._right_mouse_held = True
            self.last_mouse_pos = event.position()
            
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        mouse_pos = (event.position().x(), event.position().y())
        if self.simulating:
            self._pie_mouse_pos = mouse_pos
            self._pie_event_queue.append(
                SimpleNamespace(type=pygame.MOUSEMOTION, pos=mouse_pos, buttons=tuple(self._pie_mouse_buttons))
            )
            self.last_mouse_pos = event.position()
            super().mouseMoveEvent(event)
            return

        if (
            self.panning
            or self.dragging
            or self.collider_drag_state
            or self.gizmo_interaction_active
            or self.tilemap_edit_mode
            or self._tilemap_stroke_changes is not None
            or self._marquee_rect is not None
        ):
            self.mark_dirty()

        if self.tilemap_edit_mode and self._tilemap_stroke_changes is not None:
            target = self._get_selected_tilemap_target()
            if target:
                entity, transform, tilemap, layer, _layer_index = target
                tool = str(self.tilemap_tool)
                if tool in ("paint", "erase"):
                    world_x, world_y = self._screen_to_world(mouse_pos[0], mouse_pos[1])
                    tx, ty = self._world_to_tile(world_x, world_y, transform, tilemap)
                    value = self.tilemap_selected_tile if tool == "paint" else 0
                    if self._apply_tile_at(layer, tx, ty, value):
                        self.entity_modified.emit(entity)
                    self.last_mouse_pos = event.position()
                    return

        # Marquee selection: left button held on empty space, drag past a
        # small threshold to draw the selection rectangle.
        if (self._marquee_start is not None
                and event.buttons() & Qt.MouseButton.LeftButton
                and not (self.panning or self.dragging or self.gizmo_interaction_active
                         or self.collider_drag_state or self.tilemap_edit_mode)):
            x0, y0 = self._marquee_start
            x1, y1 = mouse_pos
            if abs(x1 - x0) >= 4 or abs(y1 - y0) >= 4:
                self._marquee_rect = pygame.Rect(
                    int(min(x0, x1)), int(min(y0, y1)),
                    int(abs(x1 - x0)) + 1, int(abs(y1 - y0)) + 1)
                self.mark_dirty()
                self.last_mouse_pos = event.position()
                super().mouseMoveEvent(event)
                return

        if self.collider_drag_state:
            self._update_collider_resize(mouse_pos)
            if self.selected_entities:
                self.entity_modified.emit(self.selected_entities[0])
            self.last_mouse_pos = event.position()
            return

        # Handle Gizmo hover/drag
        if self._is_3d_scene():
            screen_ui = self._screen_ui_selection()
            if screen_ui:
                self.screen_gizmo.set_targets(screen_ui)
                sx, sy = self._ui_viewport_scale()
                prev_hover = self.screen_gizmo.hover_axis
                if self.screen_gizmo.handle_event("MOUSEMOTION", mouse_pos, sx, sy):
                    if self.screen_gizmo.active_axis != ScreenSpaceGizmo.AXIS_NONE and self.selected_entities:
                        self.entity_modified.emit(self.selected_entities[0])
                    self.last_mouse_pos = event.position()
                    return
                if self.screen_gizmo.hover_axis != prev_hover:
                    self.mark_dirty()
            else:
                view, proj, eye, w, h = self._get_editor_camera_3d_matrices()
                self.gizmo3d.set_targets(self.selected_entities)
                prev_hover = self.gizmo3d.hover_axis
                if self.gizmo3d.handle_event("MOUSEMOTION", mouse_pos, view, proj, w, h, eye):
                    if self.gizmo3d.active_axis != Gizmo3D.AXIS_NONE and self.selected_entities:
                        self.entity_modified.emit(self.selected_entities[0])
                    self.last_mouse_pos = event.position()
                    return
                if self.gizmo3d.hover_axis != prev_hover:
                    self.mark_dirty()
        else:
            gizmo_cam_x, gizmo_cam_y, gizmo_zoom = self._get_gizmo_camera()
            prev_hover = self.gizmo.hover_axis
            if self.gizmo.handle_event("MOUSEMOTION", mouse_pos, gizmo_cam_x, gizmo_cam_y, gizmo_zoom):
                if self.gizmo.mode == Gizmo.MODE_SCALE and self.gizmo.active_axis != Gizmo.AXIS_NONE:
                    self._sync_collider_scales()
                if self.gizmo.active_axis != Gizmo.AXIS_NONE and self.selected_entities:
                    if self.selected_entities:
                        self.entity_modified.emit(self.selected_entities[0])
                # Even if gizmo handled it, update last_mouse_pos for next frame consistency
                self.last_mouse_pos = event.position()
                return
            if self.gizmo.hover_axis != prev_hover:
                self.mark_dirty()

        if self.panning and self.last_mouse_pos:
            dx = event.position().x() - self.last_mouse_pos.x()
            dy = event.position().y() - self.last_mouse_pos.y()
            if self._is_3d_scene():
                shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                middle_held = bool(event.buttons() & Qt.MouseButton.MiddleButton)
                if shift_held or (middle_held and not self._right_mouse_held):
                    fwd = (self._orbit_target - self.render3d_system.editor_eye).normalize()
                    right = fwd.cross(Vector3.up()).normalize()
                    up = right.cross(fwd).normalize()
                    pan_scale = max(0.002, self._orbit_distance * 0.002)
                    self._orbit_target -= right * (dx * pan_scale)
                    self._orbit_target += up * (dy * pan_scale)
                else:
                    self._orbit_yaw -= dx * 0.45
                    self._orbit_pitch = max(-89.0, min(89.0, self._orbit_pitch + dy * 0.45))
                self._sync_editor_camera_3d()
            else:
                self.camera_x -= dx / self.camera_zoom
                self.camera_y -= dy / self.camera_zoom

                if self.render_system:
                    self.render_system.camera_x = self.camera_x
                    self.render_system.camera_y = self.camera_y
                
        elif self.dragging and self.selected_entities and self.last_mouse_pos:
            dx = (event.position().x() - self.last_mouse_pos.x()) / self.camera_zoom
            dy = (event.position().y() - self.last_mouse_pos.y()) / self.camera_zoom
            
            for entity in self.selected_entities:
                transform = entity.get_component(Transform)
                if transform:
                    transform.x += dx
                    transform.y += dy
            
            if self.selected_entities:
                self.entity_modified.emit(self.selected_entities[0])
                
        self.last_mouse_pos = event.position()

        # Update icon hover state when no interaction is active
        if not (
            self.panning
            or self.dragging
            or self.collider_drag_state
            or self.gizmo_interaction_active
            or self.tilemap_edit_mode
            or self._tilemap_stroke_changes is not None
            or self._marquee_rect is not None
        ):
            hovered = self._pick_icon_entity((event.position().x(), event.position().y()))
            if hovered is not self._hovered_icon_entity:
                self._hovered_icon_entity = hovered
                self.mark_dirty()

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        mouse_pos = (event.position().x(), event.position().y())
        if self.simulating:
            self._pie_mouse_pos = mouse_pos
            btn_idx = {
                Qt.MouseButton.LeftButton: 0,
                Qt.MouseButton.MiddleButton: 1,
                Qt.MouseButton.RightButton: 2,
            }.get(event.button())
            if btn_idx is not None:
                self._pie_mouse_buttons[btn_idx] = False
                self._pie_event_queue.append(
                    SimpleNamespace(
                        type=pygame.MOUSEBUTTONUP,
                        pos=mouse_pos,
                        button=btn_idx + 1,
                    )
                )
            super().mouseReleaseEvent(event)
            return

        self.mark_dirty()
        if event.button() == Qt.MouseButton.LeftButton:
            if self._marquee_start is not None:
                rect = self._marquee_rect
                additive = self._marquee_ctrl
                self._marquee_start = None
                self._marquee_rect = None
                self._marquee_ctrl = False
                if rect is not None:
                    self._apply_marquee_selection(rect, additive)
                    if self._is_3d_scene():
                        if self._screen_ui_selection():
                            self.screen_gizmo.set_targets(self._screen_ui_selection())
                        else:
                            self.gizmo3d.set_targets(self.selected_entities)
                    else:
                        self.gizmo.set_targets(self.selected_entities)
                    self.entity_selected.emit(self.selected_entities)

            if self.tilemap_edit_mode:
                target = self._get_selected_tilemap_target()
                if target:
                    entity, transform, tilemap, layer, layer_index = target
                    tool = str(self.tilemap_tool)
                    if tool == "rect" and self._tilemap_rect_start is not None:
                        world_x, world_y = self._screen_to_world(mouse_pos[0], mouse_pos[1])
                        end_tx, end_ty = self._world_to_tile(world_x, world_y, transform, tilemap)
                        start_tx, start_ty = self._tilemap_rect_start
                        self._tilemap_rect_start = None
                        # No bounds checking for infinite tilemap
                        x0 = min(start_tx, end_tx)
                        x1 = max(start_tx, end_tx)
                        y0 = min(start_ty, end_ty)
                        y1 = max(start_ty, end_ty)
                        value = int(self.tilemap_selected_tile)
                        for ty in range(y0, y1 + 1):
                            for tx in range(x0, x1 + 1):
                                self._apply_tile_at(layer, tx, ty, value)
                    self._commit_tilemap_stroke(entity, layer_index)
                    if self.selected_entities:
                        self.entity_modified.emit(self.selected_entities[0])
                    super().mouseReleaseEvent(event)
                    return

            if self.collider_drag_state:
                self._commit_collider_resize()
                self.collider_drag_state = None
                super().mouseReleaseEvent(event)
                return

            # Check if we need to commit changes
            if self.gizmo_interaction_active or self.dragging:
                self.commit_transform()

            if self._is_3d_scene():
                if self._screen_ui_selection():
                    sx, sy = self._ui_viewport_scale()
                    self.screen_gizmo.handle_event("MOUSEBUTTONUP", mouse_pos, sx, sy)
                else:
                    view, proj, eye, w, h = self._get_editor_camera_3d_matrices()
                    self.gizmo3d.handle_event("MOUSEBUTTONUP", mouse_pos, view, proj, w, h, eye)
            else:
                gizmo_cam_x, gizmo_cam_y, gizmo_zoom = self._get_gizmo_camera()
                self.gizmo.handle_event("MOUSEBUTTONUP", mouse_pos, gizmo_cam_x, gizmo_cam_y, gizmo_zoom)
            self.gizmo_interaction_active = False
            self.dragging = False
            
        elif event.button() == Qt.MouseButton.MiddleButton or event.button() == Qt.MouseButton.RightButton:
            self.panning = False
            if event.button() == Qt.MouseButton.RightButton:
                self._right_mouse_held = False
                self._fly_keys.clear()
            
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self.simulating:
            dy = 1 if event.angleDelta().y() > 0 else (-1 if event.angleDelta().y() < 0 else 0)
            dx = 1 if event.angleDelta().x() > 0 else (-1 if event.angleDelta().x() < 0 else 0)
            self._pie_event_queue.append(SimpleNamespace(type=pygame.MOUSEWHEEL, x=dx, y=dy))
            event.accept()
            return

        if self._is_3d_scene():
            factor = 0.9 if event.angleDelta().y() > 0 else 1.1
            self._orbit_distance = max(0.8, min(100.0, self._orbit_distance * factor))
            self._sync_editor_camera_3d()
            self.mark_dirty()
            super().wheelEvent(event)
            return

        zoom_factor = 1.1 if event.angleDelta().y() > 0 else 0.9
        
        mouse_x = event.position().x()
        mouse_y = event.position().y()
        
        world_x_before, world_y_before = self._screen_to_world(mouse_x, mouse_y)
        
        self.camera_zoom *= zoom_factor
        # clamp zoom
        self.camera_zoom = max(0.1, min(self.camera_zoom, 10.0))

        if self.render_system:
            self.render_system.camera_zoom = self.camera_zoom
            self.render_system.camera_x = self.camera_x
            self.render_system.camera_y = self.camera_y
        
        world_x_after, world_y_after = self._screen_to_world(mouse_x, mouse_y)
        
        self.camera_x += (world_x_before - world_x_after)
        self.camera_y += (world_y_before - world_y_after)
        
        if self.render_system:
            self.render_system.camera_zoom = self.camera_zoom
            self.render_system.camera_x = self.camera_x
            self.render_system.camera_y = self.camera_y
            
        self.update_zoom_label()
        self.mark_dirty()
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        if self.simulating:
            pg_key = _qt_key_to_pygame(event.key())
            is_repeat = event.isAutoRepeat()
            if pg_key is not None:
                self._pie_pressed_keys.add(pg_key)
                self._pie_event_queue.append(
                    SimpleNamespace(
                        type=pygame.KEYDOWN,
                        key=pg_key,
                        unicode=event.text(),
                        repeat=is_repeat,
                    )
                )
            if event.text():
                self._pie_event_queue.append(
                    SimpleNamespace(type=pygame.TEXTINPUT, text=event.text())
                )
            event.accept()
            return

        if event.key() in (
            Qt.Key.Key_W.value,
            Qt.Key.Key_A.value,
            Qt.Key.Key_S.value,
            Qt.Key.Key_D.value,
            Qt.Key.Key_Q.value,
            Qt.Key.Key_E.value,
        ) and self._is_3d_scene():
            self._fly_keys.add(event.key())
            if self._right_mouse_held:
                event.accept()
                return

        self.mark_dirty()
        if event.key() == Qt.Key.Key_F3:
            self.toggle_physics_debug()
        elif event.key() == Qt.Key.Key_F and self._is_3d_scene():
            self._frame_selected_3d()
        elif event.key() == Qt.Key.Key_Delete:
            if self.selected_entities:
                deletable_entities = [entity for entity in self.selected_entities if not self._is_protected_entity(entity)]
                if not deletable_entities:
                    super().keyPressEvent(event)
                    return
                mw = self.window()
                if hasattr(mw, 'undo_manager'):
                    cmd = DeleteEntitiesCommand(self.scene.world, deletable_entities)
                    # Execute first, then push? Or push executes?
                    # Command pattern usually: create, execute, push.
                    # But UndoManager.push doesn't execute.
                    # DeleteEntitiesCommand.execute() does the deletion.
                    cmd.execute()
                    mw.undo_manager.push(cmd)
                else:
                    # Fallback
                    for entity in deletable_entities:
                        self.scene.world.destroy_entity(entity)
                
                # Deselect and hide gizmo
                self.selected_entities = []
                self.gizmo.set_targets([])
                self.gizmo3d.set_targets([])
                self.entity_selected.emit([])
                
                # Notify main window to refresh hierarchy
                self.entity_deleted.emit(None)
                
        elif event.key() == Qt.Key.Key_Escape:
            if self.polygon_point_add_entity:
                self.stop_polygon_point_add_mode()
            if self._occ_point_add_entity:
                self._occ_point_add_entity = None
            if self.selected_entities:
                # Deselect and hide gizmo
                self.selected_entities = []
                self.gizmo.set_targets([])
                self.gizmo3d.set_targets([])
                self.entity_selected.emit([])
                
        elif event.key() == Qt.Key.Key_T:
            self.set_gizmo_mode(Gizmo.MODE_TRANSLATE)
        elif event.key() == Qt.Key.Key_R:
            self.set_gizmo_mode(Gizmo.MODE_ROTATE)
        elif event.key() == Qt.Key.Key_S and not self._is_3d_scene():
            # 'S' is fly-camera backward in 3D scenes; don't hijack it for scale.
            self.set_gizmo_mode(Gizmo.MODE_SCALE)
                
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if not event.isAutoRepeat():
            self._fly_keys.discard(event.key())
        if self.simulating:
            pg_key = _qt_key_to_pygame(event.key())
            if pg_key is not None and not event.isAutoRepeat():
                self._pie_pressed_keys.discard(pg_key)
                self._pie_event_queue.append(
                    SimpleNamespace(type=pygame.KEYUP, key=pg_key)
                )
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._fly_keys.clear()
        self._right_mouse_held = False
        if self.simulating:
            self._pie_pressed_keys.clear()
            self._pie_mouse_buttons = [False, False, False]
        super().focusOutEvent(event)

    def _is_protected_entity(self, entity):
        if not entity:
            return False
        if entity.name != "Main Camera":
            return False
        return (entity.get_component(CameraComponent) is not None
                or entity.get_component(Camera3D) is not None)

    # --- Collider scaling -------------------------------------------------

    def _snapshot_collider_dims(self, entity):
        """Capture absolute collider dimensions for proportional scale sync.

        PolygonCollider2D is excluded: its points are local-space and already
        scale through ``transform.scale_x/y`` at query time.
        """
        snap = []
        box = entity.get_component(BoxCollider2D)
        if box is not None:
            snap.append((box, "box",
                         (box.width, box.height, box.offset_x, box.offset_y)))
        circle = entity.get_component(CircleCollider2D)
        if circle is not None:
            snap.append((circle, "circle",
                         (circle.radius, circle.offset_x, circle.offset_y)))
        return snap

    @staticmethod
    def _restore_collider_dims(snap):
        for comp, kind, vals in snap or ():
            if kind == "box":
                comp.width, comp.height = vals[0], vals[1]
                comp.offset_x, comp.offset_y = vals[2], vals[3]
            elif kind == "circle":
                comp.radius = vals[0]
                comp.offset_x, comp.offset_y = vals[1], vals[2]

    def _sync_collider_scales(self):
        """Scale 2D collider dimensions by the transform scale ratio since the
        current gizmo drag started. Idempotent: dims are recomputed from the
        drag-start snapshot each call, so there is no drift."""
        for i, entity in enumerate(self.selected_entities):
            start = (self.transform_start_states[i]
                     if i < len(self.transform_start_states) else None)
            if not start or start.get("kind") != "2d" or "colliders" not in start:
                continue
            t = entity.get_component(Transform)
            if t is None:
                continue
            sx0 = start.get("scale_x") or 1.0
            sy0 = start.get("scale_y") or 1.0
            rx = (t.scale_x / sx0) if sx0 else 1.0
            ry = (t.scale_y / sy0) if sy0 else 1.0
            arx, ary = abs(rx), abs(ry)
            rc = (arx + ary) * 0.5
            for comp, kind, vals in start["colliders"]:
                if kind == "box":
                    w, h, ox, oy = vals
                    comp.width = None if w is None else w * arx
                    comp.height = None if h is None else h * ary
                    comp.offset_x = ox * rx
                    comp.offset_y = oy * ry
                else:
                    r, ox, oy = vals
                    comp.radius = None if r is None else r * rc
                    comp.offset_x = ox * rx
                    comp.offset_y = oy * ry

    def capture_start_states(self):
        self.transform_start_states = []
        for entity in self.selected_entities:
            t3d = entity.get_component(Transform3D)
            if t3d is not None:
                self.transform_start_states.append({
                    'kind': '3d',
                    'x': t3d.x,
                    'y': t3d.y,
                    'z': t3d.z,
                    'rotation': t3d.rotation,
                    'scale_x': t3d.scale_x,
                    'scale_y': t3d.scale_y,
                    'scale_z': t3d.scale_z,
                })
                continue
            t = entity.get_component(Transform)
            if t:
                self.transform_start_states.append({
                    'kind': '2d',
                    'x': t.x,
                    'y': t.y,
                    'rotation': t.rotation,
                    'scale_x': t.scale_x,
                    'scale_y': t.scale_y,
                    'colliders': self._snapshot_collider_dims(entity),
                })
            else:
                self.transform_start_states.append(None)

    def commit_transform(self):
        if not self.transform_start_states:
            return

        final_states = []
        changed_2d = False
        changed_3d = False
        entities_2d = []
        starts_2d = []
        finals_2d = []
        entities_3d = []
        starts_3d = []
        finals_3d = []

        for i, entity in enumerate(self.selected_entities):
            start = self.transform_start_states[i] if i < len(self.transform_start_states) else None
            t3d = entity.get_component(Transform3D)
            if t3d is not None and start and start.get('kind') == '3d':
                state = {
                    'kind': '3d',
                    'x': t3d.x,
                    'y': t3d.y,
                    'z': t3d.z,
                    'rotation': t3d.rotation,
                    'scale_x': t3d.scale_x,
                    'scale_y': t3d.scale_y,
                    'scale_z': t3d.scale_z,
                }
                final_states.append(state)
                entities_3d.append(entity)
                starts_3d.append(start)
                finals_3d.append(state)
                if state != start:
                    changed_3d = True
                continue

            t = entity.get_component(Transform)
            if t:
                state = {
                    'kind': '2d',
                    'x': t.x,
                    'y': t.y,
                    'rotation': t.rotation,
                    'scale_x': t.scale_x,
                    'scale_y': t.scale_y,
                    'colliders': self._snapshot_collider_dims(entity),
                }
                final_states.append(state)
                if start and start.get('kind', '2d') == '2d':
                    entities_2d.append(entity)
                    starts_2d.append(start)
                    finals_2d.append(state)
                    if state != start:
                        changed_2d = True
            else:
                final_states.append(None)

        mw = self.window()
        if hasattr(mw, 'undo_manager'):
            if changed_3d and entities_3d:
                mw.undo_manager.push(Transform3DCommand(entities_3d, starts_3d, finals_3d))
            if changed_2d and entities_2d:
                mw.undo_manager.push(TransformCommand(entities_2d, starts_2d, finals_2d))

        self.transform_start_states = []

    # -- Model drag & drop ---------------------------------------------------

    _MODEL_EXTENSIONS = (".glb", ".gltf", ".obj")

    def _accepted_model_paths(self, mime_data) -> list[str]:
        if not mime_data or not mime_data.hasUrls():
            return []
        paths = []
        for url in mime_data.urls():
            local = url.toLocalFile()
            if local and local.lower().endswith(self._MODEL_EXTENSIONS):
                paths.append(local)
        return paths

    def dragEnterEvent(self, event):
        if self._accepted_model_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._accepted_model_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = self._accepted_model_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        pos = event.position()
        for path in paths:
            self.model_drop_requested.emit(path, float(pos.x()), float(pos.y()))
        event.acceptProposedAction()
