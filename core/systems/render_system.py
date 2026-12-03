from __future__ import annotations
from collections import OrderedDict
import math
import weakref
import pygame
from core.ecs import System, Entity
from core.components.transform import Transform
from core.components.transform3d import Transform3D
from core.vector import Vector2
from core.components.camera import CameraComponent
from core.components.lod import LODGroupComponent
from core.components.sprite_renderer import SpriteRenderer
from core.components.animator import AnimatorComponent
from core.components.particle_emitter import ParticleEmitterComponent
from core.components.tilemap import TilemapComponent
from core.components.ui import (
    TextRenderer, ButtonComponent, TextInputComponent, SliderComponent,
    ProgressBarComponent, CheckBoxComponent, ImageRenderer,
    HBoxContainerComponent, VBoxContainerComponent, GridBoxContainerComponent,
    UICanvasComponent, resolve_ui_mode,
)


class RenderSystem(System):
    def __init__(self, surface: pygame.Surface):
        super().__init__()
        self.update_phase = "render"
        self.surface = surface
        self.use_camera_components = True
        self.camera_x = 0.0
        self.camera_y = 0.0
        self.camera_zoom = 1.0
        self.camera_rotation = 0.0
        self.design_size = None  # (width, height) of the game design resolution
        self.skip_ui_render = False  # When True, update() won't call render_ui()
        self.ui_overlay_system = None  # UIRenderSystem delegate; draws UI after lighting
        # When True, screen-space UI design coordinates are scaled to fill the
        # render surface (used in 3D mode where the surface is display-sized).
        self.ui_map_design_to_surface = False
        self._particle_surface_cache = OrderedDict()
        self._particle_cache_max = 1024
        self.interpolation_alpha = 1.0
        self._sorted_entities_cache = None
        self._sort_entity_count: int = -1
        self._sort_entity_version: int = -1
        self._sort_layer_snapshot: list | None = None
        self._sort_layer_version: int = -1
        self._ui_entity_cache: set | None = None
        self._ui_cache_entity_count: int = -1
        self._ui_cache_entity_version: int = -1
        self._ui_cache_component_version: int = -1
        self._cached_surface_size = self._surface_size()
        self._font_cache: dict[tuple, pygame.font.Font] = {}
        self._text_surface_cache: OrderedDict[tuple, pygame.Surface] = OrderedDict()
        self._text_surface_cache_max: int = 256
        self._sprite_scale_cache: OrderedDict[tuple, pygame.Surface] = OrderedDict()
        self._sprite_scale_cache_max: int = 512
        self._flip_cache: OrderedDict[tuple, pygame.Surface] = OrderedDict()
        self._flip_cache_max: int = 256
        self.smooth_present = True
        self.gpu_renderer = None
        # Set True whenever this system draws onto its surface during a frame;
        # the runtime uses it to skip the costly 3D overlay texture upload.
        self.overlay_dirty = False

    def set_gpu_renderer(self, gpu_renderer) -> None:
        """Attach (or detach) an SDL2 GPURenderer backend."""
        self.gpu_renderer = gpu_renderer

    def _get_font(self, font_path, font_size: int) -> pygame.font.Font:
        """Return a cached pygame.font.Font for the given path and size."""
        key = (font_path, font_size)
        cached = self._font_cache.get(key)
        if cached is not None:
            return cached
        font = pygame.font.Font(font_path, font_size)
        self._font_cache[key] = font
        return font

    def _get_text_surface(self, font_path, font_size: int, text: str, color) -> pygame.Surface:
        """Return a cached rendered font surface to avoid per-frame rasterization."""
        color_key = (int(color[0]), int(color[1]), int(color[2]))
        text_str = str(text)
        key = (font_path, int(font_size), text_str, color_key)
        cached = self._text_surface_cache.get(key)
        if cached is not None:
            self._text_surface_cache.move_to_end(key)
            return cached
        font = self._get_font(font_path, int(font_size))
        surf = font.render(text_str, True, color_key)
        self._text_surface_cache[key] = surf
        if len(self._text_surface_cache) > self._text_surface_cache_max:
            self._text_surface_cache.popitem(last=False)
        return surf

    def _get_scaled_surface(self, src: pygame.Surface, width: int, height: int) -> pygame.Surface:
        """Return an LRU-cached scaled copy of *src*."""
        # Key by weakref rather than id(): a recycled id() must never alias a
        # different surface's scaled copy.
        key = (weakref.ref(src), int(width), int(height))
        cached = self._sprite_scale_cache.get(key)
        if cached is not None:
            self._sprite_scale_cache.move_to_end(key)
            return cached
        scaled = pygame.transform.scale(src, (int(width), int(height)))
        self._sprite_scale_cache[key] = scaled
        if len(self._sprite_scale_cache) > self._sprite_scale_cache_max:
            self._sprite_scale_cache.popitem(last=False)
        return scaled

    def _get_flipped_surface(self, src: pygame.Surface, flip_x: bool, flip_y: bool) -> pygame.Surface:
        """LRU-cached horizontal/vertical flip (unlike rotate, flags repeat)."""
        key = (weakref.ref(src), bool(flip_x), bool(flip_y))
        cached = self._flip_cache.get(key)
        if cached is not None:
            self._flip_cache.move_to_end(key)
            return cached
        flipped = pygame.transform.flip(src, flip_x, flip_y)
        self._flip_cache[key] = flipped
        if len(self._flip_cache) > self._flip_cache_max:
            self._flip_cache.popitem(last=False)
        return flipped

    def invalidate_sort_cache(self):
        """Invalidate cached layer-sorted entities (called when layers or entity layers change)."""
        self._sorted_entities_cache = None
        self._sort_entity_count = -1
        self._sort_layer_snapshot = None
        self._sort_layer_version = -1

    def _get_sorted_entities(self, entities: list[Entity]) -> list[Entity]:
        """Return entities sorted by layer order, cached until entity list or layers change."""
        current_count = len(entities)
        current_layers = getattr(self.world, "layers", None) if self.world else None
        current_layer_version = getattr(self.world, "_layer_version", 0) if self.world else 0
        current_entity_version = getattr(self.world, "_entity_version", 0) if self.world else 0
        if (
            self._sorted_entities_cache is not None
            and current_count == self._sort_entity_count
            and current_entity_version == self._sort_entity_version
            and current_layer_version == self._sort_layer_version
            and current_layers == self._sort_layer_snapshot
        ):
            return self._sorted_entities_cache
        if current_layers:
            layer_indices = {name: i for i, name in enumerate(current_layers)}
            self._sorted_entities_cache = sorted(entities, key=lambda e: layer_indices.get(e.layer, 0))
        else:
            self._sorted_entities_cache = list(entities)
        self._sort_entity_count = current_count
        self._sort_entity_version = current_entity_version
        self._sort_layer_snapshot = list(current_layers) if current_layers is not None else None
        self._sort_layer_version = current_layer_version
        return self._sorted_entities_cache

    def update(self, dt: float, entities: list[Entity]):
        self.interpolation_alpha = max(0.0, min(1.0, float(self.interpolation_alpha)))
        self.overlay_dirty = False
        self._cached_surface_size = self._surface_size()
        for camera_view in self.get_camera_views(entities, dt):
            self._render_camera_view(camera_view, entities)
        
        if not self.skip_ui_render and self.ui_overlay_system is None:
            self.render_ui(entities)

    # UI component types for targeted iteration
    _UI_TYPES = (
        ImageRenderer, ButtonComponent, TextInputComponent,
        SliderComponent, ProgressBarComponent, CheckBoxComponent, TextRenderer,
    )

    def _get_ui_entities(self, entities: list[Entity]) -> list[Entity]:
        if self.world:
            current_count = len(entities)
            current_entity_version = getattr(self.world, "_entity_version", 0)
            current_component_version = getattr(self.world, "_physics_cache_version", 0)
            if (
                self._ui_entity_cache is not None
                and current_count == self._ui_cache_entity_count
                and current_entity_version == self._ui_cache_entity_version
                and current_component_version == self._ui_cache_component_version
            ):
                ui_entity_set = self._ui_entity_cache
            else:
                ui_entity_set = set()
                _cache = self.world._component_cache
                for ui_type in self._UI_TYPES:
                    cached = _cache.get(ui_type)
                    if cached:
                        ui_entity_set.update(cached)
                self._ui_entity_cache = ui_entity_set
                self._ui_cache_entity_count = current_count
                self._ui_cache_entity_version = current_entity_version
                self._ui_cache_component_version = current_component_version
            if not ui_entity_set:
                return []
            sorted_all = self._get_sorted_entities(entities)
            return [e for e in sorted_all if e in ui_entity_set]
        return self._get_sorted_entities(entities)

    def _get_ui_screen_transform(self, entity: Entity):
        """Return (x, y, rotation, scale_x, scale_y) for screen-space UI.

        Supports the 2D ``Transform`` and ``Transform3D`` (x/y pixels, roll
        rotation). Entities whose resolved UI mode is ``"world"`` are skipped
        only when they have a ``Transform3D`` (they render as world quads);
        world-mode entities without one fall back to screen rendering so they
        never silently disappear.
        """
        if (resolve_ui_mode(entity) == UICanvasComponent.MODE_WORLD
                and entity.get_component(Transform3D) is not None):
            return None
        transform = entity.get_component(Transform)
        if transform is not None:
            return self._get_entity_transform_values(entity, transform)
        t3d = entity.get_component(Transform3D)
        if t3d is None:
            return None
        euler = t3d.euler_angles
        return (
            float(t3d.x),
            float(t3d.y),
            float(euler.z),
            float(t3d.scale_x),
            float(t3d.scale_y),
        )

    @staticmethod
    def _rects_overlap(x: float, y: float, w: float, h: float, rect: pygame.Rect) -> bool:
        return x < rect.right and x + w > rect.left and y < rect.bottom and y + h > rect.top

    def _ui_entity_screen_bounds(self, entity: Entity, transform_values, sx: float, sy: float, ox: float, oy: float):
        """Conservative screen-space bounds for a UI entity's widgets.

        Returns ``(x, y, w, h)`` in the same coordinate space the widgets are
        drawn, or ``None`` when the entity has no measurable UI size.
        """
        try:
            from core.ui_raster import measure_ui_entity
            mw, mh = measure_ui_entity(entity)
        except Exception:
            return None
        if mw <= 0 or mh <= 0:
            return None
        scale_x = abs(float(transform_values[3]))
        scale_y = abs(float(transform_values[4]))
        w = mw * scale_x * sx
        h = mh * scale_y * sy
        if w <= 0 or h <= 0:
            return None
        x = ox + float(transform_values[0]) * sx
        y = oy + float(transform_values[1]) * sy
        pad = 16.0 * max(sx, sy, 1.0)
        if float(transform_values[2]) != 0.0:
            cx = x + w * 0.5
            cy = y + h * 0.5
            r = 0.5 * math.hypot(w, h) + pad
            return (cx - r, cy - r, r * 2.0, r * 2.0)
        return (x - pad, y - pad, w + pad * 2.0, h + pad * 2.0)

    def _particle_emitter_screen_bounds(self, state: dict, transform_values, emitter: ParticleEmitterComponent, camera_view: dict):
        """Conservative screen bounds for an emitter.

        Returns ``(screen_x, screen_y, radius_px, world_x, world_y, world_radius)``
        or ``None`` when the emitter has no live particles.
        """
        try:
            alive = int(state.get("alive", 0))
            if alive <= 0:
                return None
            s_x = state["x"]
            s_y = state["y"]
            tx = float(transform_values[0]) if emitter.local_space else 0.0
            ty = float(transform_values[1]) if emitter.local_space else 0.0
            xs = s_x[:alive] + tx
            ys = s_y[:alive] + ty
            min_x = float(xs.min()); max_x = float(xs.max())
            min_y = float(ys.min()); max_y = float(ys.max())
            size0 = state["size0"][:alive]
            size1 = state["size1"][:alive]
            max_size = max(float(size0.max()), float(size1.max()))
        except Exception:
            return None
        cx = (min_x + max_x) * 0.5
        cy = (min_y + max_y) * 0.5
        world_r = 0.5 * math.hypot(max_x - min_x, max_y - min_y) + max(0.0, max_size)

        cam_x = float(camera_view["x"])
        cam_y = float(camera_view["y"])
        zoom = max(0.01, float(camera_view["zoom"]))
        viewport = camera_view["viewport"]
        vp_cx = viewport.x + viewport.width * 0.5
        vp_cy = viewport.y + viewport.height * 0.5
        theta = math.radians(float(camera_view["rotation"]))
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        dx = cx - cam_x
        dy = cy - cam_y
        sx = vp_cx + (dx * cos_t + dy * sin_t) * zoom
        sy = vp_cy + (-dx * sin_t + dy * cos_t) * zoom
        return sx, sy, world_r * zoom + 2.0, cx, cy, world_r

    def render_ui(self, entities: list[Entity], viewport_rect=None):
        # Render UI components in screen space (overlay)
        # Using Transform as screen coordinates (pixels)
        # When viewport_rect is provided, UI is mapped into that rect (editor WYSIWYG)
        # Returns True when UI entities were drawn (callers use this to know the
        # surface changed after any GPU readback).
        if not pygame.font.get_init():
            pygame.font.init()

        sorted_entities = self._get_ui_entities(entities)
        if not sorted_entities:
            return False

        # Compute mapping factors
        design_w, design_h = self._get_design_size()
        if viewport_rect:
            sx = viewport_rect.width / max(1, design_w)
            sy = viewport_rect.height / max(1, design_h)
            ox, oy = viewport_rect.x, viewport_rect.y
            clip_backup = self.surface.get_clip()
            self.surface.set_clip(viewport_rect)
        else:
            ox, oy = 0, 0
            if self.ui_map_design_to_surface:
                surf_w, surf_h = self.surface.get_size()
                if surf_w > 0 and surf_h > 0 and (surf_w, surf_h) != (design_w, design_h):
                    sx = surf_w / max(1, design_w)
                    sy = surf_h / max(1, design_h)
                else:
                    sx = sy = 1.0
            else:
                sx = sy = 1.0

        if viewport_rect:
            cull_rect = viewport_rect
        else:
            cull_rect = pygame.Rect(0, 0, *self.surface.get_size())

        for entity in sorted_entities:
            if not entity.is_visible():
                continue
            comps = entity.components
            transform_values = self._get_ui_screen_transform(entity)
            if transform_values is None:
                continue
            x = ox + transform_values[0] * sx
            y = oy + transform_values[1] * sy
            anchor_x, anchor_y = x, y  # screen position of the pivot
            rotation = transform_values[2]
            scale_x = transform_values[3]
            scale_y = transform_values[4]
            transform = entity.get_component(Transform) or entity.get_component(Transform3D)
            pivot = transform.pivot if transform is not None else Vector2(0.5, 0.5)
            from core.ui_raster import measure_ui_entity
            mw, mh = measure_ui_entity(entity)
            content_w = mw * scale_x * sx
            content_h = mh * scale_y * sy
            x = x - pivot.x * content_w
            y = y - pivot.y * content_h
            bounds = self._ui_entity_screen_bounds(entity, transform_values, sx, sy, ox, oy)
            if bounds is not None and not self._rects_overlap(
                bounds[0], bounds[1], bounds[2], bounds[3], cull_rect
            ):
                continue
            self.overlay_dirty = True

            # Rotated entities are rasterized to a temp surface first so all
            # widgets rotate together about the entity's pivot.
            entity_rotation = rotation
            temp_ui = None
            if entity_rotation != 0:
                mw, mh = measure_ui_entity(entity)
                tw = max(2, int(mw * scale_x * sx) + 16)
                th = max(2, int(mh * scale_y * sy) + 16)
                temp_ui = pygame.Surface((tw, th), pygame.SRCALPHA)
                _main_surface = self.surface
                self.surface = temp_ui
                content_w = mw * scale_x * sx
                content_h = mh * scale_y * sy
                x = tw * 0.5 - pivot.x * content_w
                y = th * 0.5 - pivot.y * content_h
                rotation = 0.0  # per-widget rotation handled at entity level

            # 1. ImageRenderer (UI)
            ui_image = comps.get(ImageRenderer)
            if ui_image and ui_image.image:
                w = int(ui_image.width * scale_x * sx)
                h = int(ui_image.height * scale_y * sy)
                if w > 0 and h > 0:
                    scaled_img = self._get_scaled_surface(ui_image.image, w, h)
                    if rotation != 0:
                        scaled_img = pygame.transform.rotate(scaled_img, -rotation)
                    self.surface.blit(scaled_img, (x, y))

            # 2. ButtonComponent
            btn = comps.get(ButtonComponent)
            if btn:
                w = btn.width * scale_x * sx
                h = btn.height * scale_y * sy
                rect = pygame.Rect(x, y, w, h)
                color = btn.normal_color
                if btn.is_pressed: color = btn.pressed_color
                elif btn.is_hovered: color = btn.hover_color
                
                pygame.draw.rect(self.surface, color, rect)
                
                if btn.text:
                    font_size = max(8, int(24 * min(sx, sy)))
                    text_surf = self._get_text_surface(None, font_size, btn.text, btn.text_color)
                    text_rect = text_surf.get_rect(center=rect.center)
                    self.surface.blit(text_surf, text_rect)

            # 3. TextInputComponent
            inp = comps.get(TextInputComponent)
            if inp:
                w = inp.width * scale_x * sx
                h = inp.height * scale_y * sy
                rect = pygame.Rect(x, y, w, h)
                pygame.draw.rect(self.surface, inp.bg_color, rect)
                pygame.draw.rect(self.surface, (0, 0, 0), rect, 1)
                
                text_str = inp.text
                color = inp.text_color
                if not text_str and inp.placeholder:
                    text_str = inp.placeholder
                    color = (150, 150, 150)
                
                font_size = max(8, int(24 * min(sx, sy)))
                surf = self._get_text_surface(None, font_size, text_str, color)
                self.surface.blit(surf, (x + 5 * sx, y + (h - surf.get_height()) // 2))

            # 4. SliderComponent
            slider = comps.get(SliderComponent)
            if slider:
                w = slider.width * scale_x * sx
                h = slider.height * scale_y * sy
                rect = pygame.Rect(x, y, w, h)
                pygame.draw.rect(self.surface, slider.track_color, rect)
                
                val_range = slider.max_value - slider.min_value
                if val_range == 0: val_range = 1
                pct = (slider.value - slider.min_value) / val_range
                pct = max(0.0, min(1.0, pct))
                
                handle_w = 10 * sx
                handle_x = x + (pct * w) - (handle_w / 2)
                handle_rect = pygame.Rect(handle_x, y - 5 * sy, handle_w, h + 10 * sy)
                pygame.draw.rect(self.surface, slider.handle_color, handle_rect)

            # 5. ProgressBarComponent
            pbar = comps.get(ProgressBarComponent)
            if pbar:
                w = pbar.width * scale_x * sx
                h = pbar.height * scale_y * sy
                rect = pygame.Rect(x, y, w, h)
                pygame.draw.rect(self.surface, pbar.bg_color, rect)
                
                val_range = pbar.max_value - pbar.min_value
                if val_range == 0: val_range = 1
                pct = (pbar.value - pbar.min_value) / val_range
                pct = max(0.0, min(1.0, pct))
                
                fill_rect = pygame.Rect(x, y, w * pct, h)
                pygame.draw.rect(self.surface, pbar.fill_color, fill_rect)

            # 6. CheckBoxComponent
            chk = comps.get(CheckBoxComponent)
            if chk:
                size = chk.size * scale_x * min(sx, sy)
                rect = pygame.Rect(x, y, size, size)
                color = chk.checked_color if chk.checked else chk.unchecked_color
                pygame.draw.rect(self.surface, color, rect)
                pygame.draw.rect(self.surface, (0, 0, 0), rect, 1)
                
                if chk.checked:
                    inner_rect = rect.inflate(-4, -4)
                    pygame.draw.rect(self.surface, (255, 255, 255), inner_rect)

            # 7. TextRenderer
            txt = comps.get(TextRenderer)
            if txt:
                font_size = max(8, int(txt.font_size * min(sx, sy)))
                surf = self._get_text_surface(txt.font_path, font_size, txt.text, txt.color)
                
                if scale_x != 1.0 or scale_y != 1.0:
                    w = surf.get_width() * scale_x
                    h = surf.get_height() * scale_y
                    surf = self._get_scaled_surface(surf, max(1, int(w)), max(1, int(h)))
                
                if rotation != 0:
                    surf = pygame.transform.rotate(surf, -rotation)
                
                self.surface.blit(surf, (x, y))

            if temp_ui is not None:
                self.surface = _main_surface
                rotated_ui = pygame.transform.rotate(temp_ui, -entity_rotation)
                self.surface.blit(rotated_ui, rotated_ui.get_rect(center=(int(anchor_x), int(anchor_y))))

        if viewport_rect:
            self.surface.set_clip(clip_backup)
        return True

    def _get_design_size(self):
        if self.design_size:
            return self.design_size
        return self._cached_surface_size

    def get_camera_views(self, entities: list[Entity], dt: float = 0.0):
        surface_w, surface_h = self._cached_surface_size
        camera_entities = []
        if self.use_camera_components:
            if self.world:
                cam_entities = self.world.get_entities_with(CameraComponent)
            else:
                cam_entities = entities
            for entity in cam_entities:
                camera = entity.get_component(CameraComponent)
                if not camera or not camera.active or camera.viewport_width <= 0 or camera.viewport_height <= 0:
                    continue
                transform = entity.get_component(Transform)
                if not transform:
                    continue
                camera_entities.append((entity, camera))

        if not camera_entities:
            viewport = pygame.Rect(0, 0, surface_w, surface_h)
            return [{
                "entity": None,
                "transform": None,
                "camera": None,
                "x": self.camera_x,
                "y": self.camera_y,
                "zoom": max(0.01, self.camera_zoom),
                "rotation": self.camera_rotation,
                "max_render_distance": 0.0,
                "viewport": viewport
            }]

        # Build transforms only for camera entities and their follow targets
        transforms_by_id = {}
        needed_ids = set()
        for entity, camera in camera_entities:
            needed_ids.add(entity.id)
            target_id = getattr(camera, "follow_target_id", "")
            if target_id:
                needed_ids.add(target_id)
        for entity in entities:
            if entity.id in needed_ids:
                transform = entity.get_component(Transform)
                if transform:
                    transforms_by_id[entity.id] = self._get_entity_transform_values(entity, transform)

        camera_entities.sort(key=lambda item: item[1].priority)
        views = []
        for entity, camera in camera_entities:
            camera_state = self._resolve_followed_camera_state(entity, camera, transforms_by_id)
            if camera_state is None:
                continue
            viewport = self._resolve_camera_viewport(camera, surface_w, surface_h)
            if viewport.width <= 0 or viewport.height <= 0:
                continue
            # P11-1: Update camera shake and apply offset
            cam_x = camera_state[0]
            cam_y = camera_state[1]
            if dt > 0.0:
                camera.update_shake(dt)
            shake_ox, shake_oy = camera.shake_offset
            views.append({
                "entity": entity,
                "transform": camera_state,
                "camera": camera,
                "x": cam_x + shake_ox,
                "y": cam_y + shake_oy,
                "zoom": max(0.01, camera.zoom),
                "rotation": camera_state[2] + camera.rotation,
                "max_render_distance": max(0.0, float(getattr(camera, "max_render_distance", 0.0) or 0.0)),
                "viewport": viewport
            })
        return views

    def get_primary_camera_view(self, entities: list[Entity]):
        views = self.get_camera_views(entities)
        if not views:
            surface_w, surface_h = self._surface_size()
            viewport = pygame.Rect(0, 0, surface_w, surface_h)
            return {
                "entity": None,
                "transform": None,
                "camera": None,
                "x": self.camera_x,
                "y": self.camera_y,
                "zoom": max(0.01, self.camera_zoom),
                "rotation": self.camera_rotation,
                "max_render_distance": 0.0,
                "viewport": viewport
            }
        return views[0]

    def world_to_screen(self, world_x: float, world_y: float, entities: list[Entity] = None, camera_view: dict = None):
        view = camera_view or self.get_primary_camera_view(entities or [])
        dx = world_x - view["x"]
        dy = world_y - view["y"]
        theta = math.radians(view["rotation"])
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        cam_x = (dx * cos_t) + (dy * sin_t)
        cam_y = (-dx * sin_t) + (dy * cos_t)
        viewport = view["viewport"]
        center_x = viewport.x + (viewport.width * 0.5)
        center_y = viewport.y + (viewport.height * 0.5)
        return (
            center_x + (cam_x * view["zoom"]),
            center_y + (cam_y * view["zoom"])
        )

    def screen_to_world(self, screen_x: float, screen_y: float, entities: list[Entity] = None, camera_view: dict = None):
        view = camera_view or self.get_primary_camera_view(entities or [])
        viewport = view["viewport"]
        center_x = viewport.x + (viewport.width * 0.5)
        center_y = viewport.y + (viewport.height * 0.5)
        cam_x = (screen_x - center_x) / view["zoom"]
        cam_y = (screen_y - center_y) / view["zoom"]
        theta = math.radians(view["rotation"])
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        world_dx = (cam_x * cos_t) - (cam_y * sin_t)
        world_dy = (cam_x * sin_t) + (cam_y * cos_t)
        return (
            view["x"] + world_dx,
            view["y"] + world_dy
        )

    def _resolve_camera_viewport(self, camera: CameraComponent, surface_w: int, surface_h: int):
        x = int(max(0.0, min(1.0, camera.viewport_x)) * surface_w)
        y = int(max(0.0, min(1.0, camera.viewport_y)) * surface_h)
        w = int(max(0.0, min(1.0, camera.viewport_width)) * surface_w)
        h = int(max(0.0, min(1.0, camera.viewport_height)) * surface_h)
        if x + w > surface_w:
            w = max(0, surface_w - x)
        if y + h > surface_h:
            h = max(0, surface_h - y)
        return pygame.Rect(x, y, w, h)

    def _surface_size(self):
        if self.surface is None:
            return (800, 600)
        if hasattr(self.surface, "get_size"):
            size = self.surface.get_size()
            if isinstance(size, (tuple, list)) and len(size) == 2:
                return int(size[0]), int(size[1])
        width = 800
        height = 600
        if hasattr(self.surface, "get_width"):
            width = int(self.surface.get_width())
        if hasattr(self.surface, "get_height"):
            height = int(self.surface.get_height())
        return width, height

    def _resolve_followed_camera_state(self, entity: Entity, camera: CameraComponent, transforms_by_id: dict):
        camera_state = transforms_by_id.get(entity.id)
        if camera_state is None:
            return None
        camera_transform = entity.get_component(Transform)
        target_id = getattr(camera, "follow_target_id", "")
        if not target_id or target_id == entity.id:
            if camera_transform:
                camera_transform.x = camera_state[0]
                camera_transform.y = camera_state[1]
                camera_transform.rotation = camera_state[2]
            return camera_state
        target_state = transforms_by_id.get(target_id)
        if target_state is None:
            if camera_transform:
                camera_transform.x = camera_state[0]
                camera_transform.y = camera_state[1]
                camera_transform.rotation = camera_state[2]
            return camera_state
        target_rotation = target_state[2] if getattr(camera, "follow_rotation", True) else camera_state[2]
        if camera_transform:
            camera_transform.x = target_state[0]
            camera_transform.y = target_state[1]
            camera_transform.rotation = target_rotation
        return (target_state[0], target_state[1], target_rotation, camera_state[3], camera_state[4])

    def _get_entity_transform_values(self, entity: Entity, transform: Transform = None):
        if transform is None:
            transform = entity.get_component(Transform)
        if not transform:
            return None
        if (
            self.interpolation_alpha < 0.999
            and self.world
            and hasattr(self.world, "get_interpolated_transform")
        ):
            interpolated = self.world.get_interpolated_transform(entity, self.interpolation_alpha)
            if interpolated is not None:
                return interpolated
        return (
            float(transform.x),
            float(transform.y),
            float(transform.rotation),
            float(transform.scale_x),
            float(transform.scale_y)
        )

    def _render_camera_view(self, camera_view: dict, entities: list[Entity]):
        viewport = camera_view["viewport"]
        if viewport.width <= 0 or viewport.height <= 0:
            return
        clip_backup = self.surface.get_clip()
        self.surface.set_clip(viewport)
        self._render_particles_layer(camera_view, entities, ParticleEmitterComponent.LAYER_BEHIND)
        
        sorted_entities = self._get_sorted_entities(entities)

        # Pre-compute camera transform constants for frustum culling
        cam_zoom = camera_view["zoom"]
        vp_cx = viewport.x + viewport.width * 0.5
        vp_cy = viewport.y + viewport.height * 0.5
        cam_rotation = camera_view["rotation"]
        theta = math.radians(cam_rotation)
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        cam_x = camera_view["x"]
        cam_y = camera_view["y"]
        max_render_distance = float(camera_view.get("max_render_distance", 0.0) or 0.0)
        # Frustum half-extents with generous margin
        half_w = viewport.width * 0.5 + 200
        half_h = viewport.height * 0.5 + 200

        # P11-5: Collect blit pairs for batching via surface.blits()
        _blit_sequence: list[tuple] = []

        for entity in sorted_entities:
            if not entity.is_visible():
                continue
            comps = entity.components
            transform = comps.get(Transform)
            if not transform:
                continue

            tilemap = comps.get(TilemapComponent)
            if tilemap:
                self._render_tilemap_entity(entity, transform, tilemap, camera_view, blit_sequence=_blit_sequence)
                continue
                
            sprite = comps.get(SpriteRenderer)
            animator = comps.get(AnimatorComponent)
            if not sprite and not animator:
                continue
                
            transform_values = self._get_entity_transform_values(entity, transform)
            if transform_values is None:
                continue

            if max_render_distance > 0.0:
                ex = transform_values[0] - cam_x
                ey = transform_values[1] - cam_y
                if ex * ex + ey * ey > max_render_distance * max_render_distance:
                    continue

            lod_level = None
            lod = comps.get(LODGroupComponent)
            if lod is not None:
                try:
                    if getattr(lod, "mode", "distance") == "screen_size" and sprite is not None:
                        metric = max(float(sprite.width), float(sprite.height)) * cam_zoom
                    else:
                        metric = math.hypot(transform_values[0] - cam_x, transform_values[1] - cam_y)
                    lod_level = lod.select(metric)
                except Exception:
                    lod_level = None
                if lod_level is not None and lod_level.visible is False:
                    continue

            # Inline world_to_screen for frustum culling
            dx = transform_values[0] - cam_x
            dy = transform_values[1] - cam_y
            scr_x = vp_cx + ((dx * cos_t) + (dy * sin_t)) * cam_zoom
            scr_y = vp_cy + ((-dx * sin_t) + (dy * cos_t)) * cam_zoom

            image_to_draw, width, height = self._resolve_drawable_sprite(comps, transform_values, lod_level)
            if image_to_draw is None:
                continue

            scaled_w = int(width * cam_zoom)
            scaled_h = int(height * cam_zoom)
            if scaled_w <= 0 or scaled_h <= 0:
                continue

            # RO-8: Frustum culling — skip if fully off-screen
            half_sprite = max(scaled_w, scaled_h) * 0.75
            if (scr_x + half_sprite < viewport.x or scr_x - half_sprite > viewport.x + viewport.width or
                scr_y + half_sprite < viewport.y or scr_y - half_sprite > viewport.y + viewport.height):
                continue

            # RO-3: Cached sprite scaling (P9-6: LRU eviction instead of per-frame flush)
            image = self._get_scaled_surface(image_to_draw, scaled_w, scaled_h)

            flip_x = transform_values[3] < 0
            flip_y = transform_values[4] < 0
            if flip_x or flip_y:
                image = self._get_flipped_surface(image, flip_x, flip_y)

            pivot = transform.pivot
            pivot_px = pivot.x * image.get_width()
            pivot_py = pivot.y * image.get_height()
            relative_rotation = transform_values[2] - cam_rotation
            if relative_rotation != 0:
                # Rotate about the pivot: place the image so its pivot sits at the
                # surface center, rotate about that center (= pivot), then re-center
                # the result on the pivot's screen position.
                sw, sh = image.get_size()
                surf = pygame.Surface((sw, sh), pygame.SRCALPHA)
                surf.blit(image, (sw * 0.5 - pivot_px, sh * 0.5 - pivot_py))
                image = pygame.transform.rotate(surf, -relative_rotation)
                rect = image.get_rect(center=(int(scr_x), int(scr_y)))
            else:
                rect = image.get_rect(topleft=(int(scr_x - pivot_px), int(scr_y - pivot_py)))
            _blit_sequence.append((image, rect))

        # P11-5: Batch all sprite blits in a single call
        if _blit_sequence:
            self.surface.blits(_blit_sequence, doreturn=False)
            self.overlay_dirty = True
        self._render_particles_layer(camera_view, entities, ParticleEmitterComponent.LAYER_FRONT)
        self.surface.set_clip(clip_backup)

    @staticmethod
    def _resolve_drawable_sprite(comps: dict, transform_values: tuple, lod_level=None):
        sprite = comps.get(SpriteRenderer)
        animator = comps.get(AnimatorComponent)
        if not sprite and not animator:
            return None, 0.0, 0.0
        image_to_draw = None
        width = 0.0
        height = 0.0
        animate = lod_level is None or lod_level.animation_enabled is not False
        if animator and animate:
            frame = animator.get_current_frame()
            if frame is not None:
                image_to_draw = frame
                width = frame.get_width() * abs(transform_values[3])
                height = frame.get_height() * abs(transform_values[4])
        if image_to_draw is None and sprite:
            image_to_draw = sprite.image
            width = sprite.width
            height = sprite.height
        # LOD override: alternate image and explicit local size.
        if lod_level is not None and getattr(lod_level, "image_path", None):
            try:
                from core.resources import ResourceManager
                lod_img = ResourceManager.load_image(str(lod_level.image_path))
            except Exception:
                lod_img = None
            if lod_img is not None:
                image_to_draw = lod_img
                width = (float(lod_level.width) if lod_level.width is not None
                         else float(lod_img.get_width())) * abs(transform_values[3])
                height = (float(lod_level.height) if lod_level.height is not None
                          else float(lod_img.get_height())) * abs(transform_values[4])
        return image_to_draw, width, height

    def _draw_sprite_entity_gpu(
        self,
        entity: Entity,
        comps: dict,
        transform: Transform,
        gpu,
        viewport: pygame.Rect,
        vp_cx: float,
        vp_cy: float,
        cam_x: float,
        cam_y: float,
        cam_zoom: float,
        cam_rotation: float,
        cos_t: float,
        sin_t: float,
        pres_sx: float = 1.0,
        pres_sy: float = 1.0,
        off_x: float = 0.0,
        off_y: float = 0.0,
        max_render_distance: float = 0.0,
    ) -> bool:
        transform_values = self._get_entity_transform_values(entity, transform)
        if transform_values is None:
            return False
        if max_render_distance > 0.0:
            ex = transform_values[0] - cam_x
            ey = transform_values[1] - cam_y
            if ex * ex + ey * ey > max_render_distance * max_render_distance:
                return False

        lod_level = None
        lod = comps.get(LODGroupComponent)
        if lod is not None:
            try:
                sprite = comps.get(SpriteRenderer)
                if getattr(lod, "mode", "distance") == "screen_size" and sprite is not None:
                    metric = max(float(sprite.width), float(sprite.height)) * cam_zoom
                else:
                    metric = math.hypot(transform_values[0] - cam_x, transform_values[1] - cam_y)
                lod_level = lod.select(metric)
            except Exception:
                lod_level = None
            if lod_level is not None and lod_level.visible is False:
                return False

        image_to_draw, width, height = self._resolve_drawable_sprite(comps, transform_values, lod_level)
        if image_to_draw is None:
            return False

        design_w = width * cam_zoom
        design_h = height * cam_zoom
        if design_w <= 0 or design_h <= 0:
            return False

        dx = transform_values[0] - cam_x
        dy = transform_values[1] - cam_y
        design_scr_x = vp_cx + ((dx * cos_t) + (dy * sin_t)) * cam_zoom
        design_scr_y = vp_cy + ((-dx * sin_t) + (dy * cos_t)) * cam_zoom

        half_sprite = max(design_w, design_h) * 0.75
        if (
            design_scr_x + half_sprite < viewport.x
            or design_scr_x - half_sprite > viewport.x + viewport.width
            or design_scr_y + half_sprite < viewport.y
            or design_scr_y - half_sprite > viewport.y + viewport.height
        ):
            return False

        win_scr_x = off_x + (design_scr_x * pres_sx)
        win_scr_y = off_y + (design_scr_y * pres_sy)
        win_w = max(1, int(round(design_w * pres_sx)))
        win_h = max(1, int(round(design_h * pres_sy)))
        dest_rect = pygame.Rect(
            int(round(win_scr_x - win_w * 0.5)),
            int(round(win_scr_y - win_h * 0.5)),
            win_w,
            win_h,
        )
        flip_x = transform_values[3] < 0
        flip_y = transform_values[4] < 0
        relative_rotation = transform_values[2] - cam_rotation
        return gpu.draw_sprite(
            image_to_draw,
            dest_rect,
            angle=relative_rotation,
            flip_x=flip_x,
            flip_y=flip_y,
        )

    def _render_tilemap_gpu(
        self,
        transform: Transform,
        tilemap: TilemapComponent,
        camera_view: dict,
        gpu,
        pres_sx: float = 1.0,
        pres_sy: float = 1.0,
        off_x: float = 0.0,
        off_y: float = 0.0,
    ):
        frames = tilemap.get_tileset_frames()
        if not frames:
            return
        tilemap.ensure_layer_sizes()

        cell_w = max(1, int(getattr(tilemap, "cell_width", tilemap.tileset.tile_width)))
        cell_h = max(1, int(getattr(tilemap, "cell_height", tilemap.tileset.tile_height)))
        origin_x = float(transform.x)
        origin_y = float(transform.y)

        viewport = camera_view["viewport"]
        corners = (
            self.screen_to_world(float(viewport.left), float(viewport.top), camera_view=camera_view),
            self.screen_to_world(float(viewport.right), float(viewport.top), camera_view=camera_view),
            self.screen_to_world(float(viewport.right), float(viewport.bottom), camera_view=camera_view),
            self.screen_to_world(float(viewport.left), float(viewport.bottom), camera_view=camera_view),
        )
        start_tx = int((min(c[0] for c in corners) - origin_x) // cell_w) - 1
        end_tx = int((max(c[0] for c in corners) - origin_x) // cell_w) + 1
        start_ty = int((min(c[1] for c in corners) - origin_y) // cell_h) - 1
        end_ty = int((max(c[1] for c in corners) - origin_y) // cell_h) + 1

        cam_vx = float(camera_view["x"])
        cam_vy = float(camera_view["y"])
        cam_rotation = float(camera_view["rotation"])
        cam_rot_rad = math.radians(cam_rotation)
        cos_t = math.cos(cam_rot_rad)
        sin_t = math.sin(cam_rot_rad)
        cam_zoom = max(0.01, float(camera_view["zoom"]))
        vp_cx = viewport.x + viewport.width * 0.5
        vp_cy = viewport.y + viewport.height * 0.5
        half_win_w = cell_w * 0.5 * cam_zoom * pres_sx
        half_win_h = cell_h * 0.5 * cam_zoom * pres_sy

        frame_textures = None
        if hasattr(gpu, "get_texture"):
            frame_textures = [gpu.get_texture(f) for f in frames]
            for tex in frame_textures:
                if tex is not None:
                    tex.alpha = 255
                    tex.color = (255, 255, 255)
                    tex.blend_mode = pygame.BLENDMODE_BLEND

        for layer in tilemap.layers:
            if not getattr(layer, "visible", True):
                continue
            layer_min_zoom = float(getattr(layer, "min_zoom", 0.0) or 0.0)
            layer_max_zoom = getattr(layer, "max_zoom", math.inf)
            if cam_zoom < layer_min_zoom or (layer_max_zoom is not None and cam_zoom > float(layer_max_zoom)):
                continue
            for ty in range(start_ty, end_ty + 1):
                world_y = origin_y + (ty * cell_h) + (cell_h * 0.5)
                dy = world_y - cam_vy
                for tx in range(start_tx, end_tx + 1):
                    tile_id = layer.get_world(tx, ty)
                    if not tile_id:
                        continue
                    frame_index = int(tile_id) - 1
                    if frame_index < 0 or frame_index >= len(frames):
                        continue
                    world_x = origin_x + (tx * cell_w) + (cell_w * 0.5)
                    dx = world_x - cam_vx
                    sx = vp_cx + (dx * cos_t + dy * sin_t) * cam_zoom
                    sy = vp_cy + (-dx * sin_t + dy * cos_t) * cam_zoom
                    win_cx = off_x + (sx * pres_sx)
                    win_cy = off_y + (sy * pres_sy)
                    x0 = int(math.floor(win_cx - half_win_w))
                    y0 = int(math.floor(win_cy - half_win_h))
                    x1 = int(math.ceil(win_cx + half_win_w))
                    y1 = int(math.ceil(win_cy + half_win_h))
                    dest_rect = (x0, y0, max(1, x1 - x0), max(1, y1 - y0))
                    tex = frame_textures[frame_index] if frame_textures is not None else None
                    if tex is not None:
                        tex.draw(dstrect=dest_rect, angle=-cam_rotation)
                    else:
                        gpu.draw_sprite(frames[frame_index], pygame.Rect(*dest_rect), angle=-cam_rotation)

    def _render_particles_gpu(
        self,
        camera_view: dict,
        entities: list[Entity],
        layer: str,
        gpu,
        pres_sx: float = 1.0,
        pres_sy: float = 1.0,
        off_x: float = 0.0,
        off_y: float = 0.0,
    ):
        if self.world:
            particle_entities = self.world.get_entities_with(Transform, ParticleEmitterComponent)
        else:
            particle_entities = entities
        if not particle_entities:
            return

        cam_x = camera_view["x"]
        cam_y = camera_view["y"]
        cam_zoom = max(0.01, camera_view["zoom"])
        max_render_distance = float(camera_view.get("max_render_distance", 0.0) or 0.0)
        viewport = camera_view["viewport"]
        vp_cx = viewport.x + viewport.width * 0.5
        vp_cy = viewport.y + viewport.height * 0.5
        theta = math.radians(camera_view["rotation"])
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        SCALE_PRES = max(0.01, (pres_sx + pres_sy) * 0.5)

        for entity in particle_entities:
            if not entity.is_visible():
                continue
            comps = entity.components
            transform = comps.get(Transform)
            emitter = comps.get(ParticleEmitterComponent)
            if not transform or not emitter or emitter.render_layer != layer:
                continue
            transform_values = self._get_entity_transform_values(entity, transform)
            if transform_values is None:
                continue
            state = emitter._particle_state
            if not state or state["alive"] <= 0:
                continue
            bounds = self._particle_emitter_screen_bounds(state, transform_values, emitter, camera_view)
            if bounds is not None:
                bx, by, br, wx, wy, wr = bounds
                if max_render_distance > 0.0:
                    ddx = wx - cam_x
                    ddy = wy - cam_y
                    reach = max_render_distance + wr
                    if ddx * ddx + ddy * ddy > reach * reach:
                        continue
                if (bx + br < viewport.left or bx - br > viewport.right or
                        by + br < viewport.top or by - br > viewport.bottom):
                    continue

            alive = state["alive"]
            s_x = state["x"]; s_y = state["y"]
            s_age = state["age"]; s_life = state["life"]
            s_size0 = state["size0"]; s_size1 = state["size1"]
            s_r0 = state["r0"]; s_g0 = state["g0"]; s_b0 = state["b0"]; s_a0 = state["a0"]
            s_r1 = state["r1"]; s_g1 = state["g1"]; s_b1 = state["b1"]; s_a1 = state["a1"]
            tx_0 = transform_values[0] if emitter.local_space else 0.0
            ty_0 = transform_values[1] if emitter.local_space else 0.0
            shape = emitter.shape
            blend_mode = pygame.BLENDMODE_ADD if emitter.blend_additive else pygame.BLENDMODE_BLEND
            SHAPE_PIXEL = ParticleEmitterComponent.SHAPE_PIXEL
            SHAPE_SQUARE = ParticleEmitterComponent.SHAPE_SQUARE

            for i in range(alive):
                life = s_life[i]
                if life <= 0:
                    continue
                t = min(1.0, s_age[i] / life)
                a = int(s_a0[i] + ((s_a1[i] - s_a0[i]) * t))
                if a <= 0:
                    continue
                r = int(s_r0[i] + ((s_r1[i] - s_r0[i]) * t))
                g = int(s_g0[i] + ((s_g1[i] - s_g0[i]) * t))
                b = int(s_b0[i] + ((s_b1[i] - s_b0[i]) * t))
                px = s_x[i] + tx_0 - cam_x
                py = s_y[i] + ty_0 - cam_y
                sx = vp_cx + (px * cos_t + py * sin_t) * cam_zoom
                sy = vp_cy + (-px * sin_t + py * cos_t) * cam_zoom

                size = s_size0[i] + ((s_size1[i] - s_size0[i]) * t)
                if shape == SHAPE_PIXEL:
                    if (sx < viewport.left - 1 or sx > viewport.right + 1 or
                            sy < viewport.top - 1 or sy > viewport.bottom + 1):
                        continue
                else:
                    design_radius = max(1.0, size * cam_zoom * 0.5)
                    if (sx + design_radius < viewport.left or sx - design_radius > viewport.right or
                            sy + design_radius < viewport.top or sy - design_radius > viewport.bottom):
                        continue

                wx = off_x + sx * pres_sx
                wy = off_y + sy * pres_sy

                if shape == SHAPE_PIXEL:
                    pw = max(1, int(round(pres_sx)))
                    ph = max(1, int(round(pres_sy)))
                    gpu.fill_rect(pygame.Rect(int(wx), int(wy), pw, ph), (r, g, b, a))
                    continue

                size = s_size0[i] + ((s_size1[i] - s_size0[i]) * t)
                radius = max(1, int(size * cam_zoom * 0.5 * SCALE_PRES))
                if shape == SHAPE_SQUARE:
                    side = max(1, radius * 2)
                    gpu.fill_rect(pygame.Rect(int(wx - radius), int(wy - radius), side, side), (r, g, b, a))
                    continue

                base_surface = getattr(self, "_gpu_particle_base_surface", None)
                if base_surface is None:
                    base_surface = pygame.Surface((64, 64), pygame.SRCALPHA)
                    pygame.draw.circle(base_surface, (255, 255, 255, 255), (32, 32), 31)
                    self._gpu_particle_base_surface = base_surface
                side = max(1, radius * 2)
                gpu.draw_sprite(
                    base_surface,
                    pygame.Rect(int(wx - radius), int(wy - radius), side, side),
                    alpha=a,
                    color=(r, g, b),
                    blend_mode=blend_mode,
                )

    def render_ui_gpu(self, entities: list[Entity], presentation_rect: pygame.Rect | None = None, gpu_renderer=None):
        """Render UI components directly via SDL2 GPURenderer."""
        gpu = gpu_renderer if gpu_renderer is not None else self.gpu_renderer
        if gpu is None or gpu.renderer is None:
            return
        if not pygame.font.get_init():
            pygame.font.init()

        sorted_entities = self._get_ui_entities(entities)
        if not sorted_entities:
            return

        design_w, design_h = self._get_design_size()
        pres_rect = presentation_rect if presentation_rect is not None else pygame.Rect(0, 0, design_w, design_h)
        if pres_rect.width <= 0 or pres_rect.height <= 0:
            return
        sx = pres_rect.width / max(1, design_w)
        sy = pres_rect.height / max(1, design_h)

        win_w, win_h = gpu.window_size
        clipped = pres_rect.clip(pygame.Rect(0, 0, max(1, win_w), max(1, win_h)))
        if clipped.width <= 0 or clipped.height <= 0:
            return
        use_clip = clipped != pygame.Rect(0, 0, win_w, win_h)
        if use_clip:
            gpu.renderer.set_viewport(clipped)
            ox = float(pres_rect.x - clipped.x)
            oy = float(pres_rect.y - clipped.y)
        else:
            ox = float(pres_rect.x)
            oy = float(pres_rect.y)

        min_scale = min(sx, sy)
        try:
            for entity in sorted_entities:
                if not entity.is_visible():
                    continue
                comps = entity.components
                tv = self._get_ui_screen_transform(entity)
                if tv is None:
                    continue
                x = ox + tv[0] * sx
                y = oy + tv[1] * sy
                rotation = tv[2]
                scale_x = tv[3]
                scale_y = tv[4]
                bounds = self._ui_entity_screen_bounds(entity, tv, sx, sy, ox, oy)
                if bounds is not None and not self._rects_overlap(
                    bounds[0], bounds[1], bounds[2], bounds[3], clipped
                ):
                    continue

                ui_image = comps.get(ImageRenderer)
                if ui_image and ui_image.image:
                    w = int(round(ui_image.width * scale_x * sx))
                    h = int(round(ui_image.height * scale_y * sy))
                    if w > 0 and h > 0:
                        gpu.draw_sprite(ui_image.image, pygame.Rect(int(round(x)), int(round(y)), w, h), angle=rotation)

                btn = comps.get(ButtonComponent)
                if btn:
                    w = max(1, int(round(btn.width * scale_x * sx)))
                    h = max(1, int(round(btn.height * scale_y * sy)))
                    rect = pygame.Rect(int(round(x)), int(round(y)), w, h)
                    color = btn.pressed_color if btn.is_pressed else (btn.hover_color if btn.is_hovered else btn.normal_color)
                    gpu.fill_rect(rect, color)
                    if btn.text:
                        font_size = max(8, int(24 * min_scale))
                        text_surf = self._get_text_surface(None, font_size, btn.text, btn.text_color)
                        text_rect = text_surf.get_rect(center=rect.center)
                        gpu.draw_sprite(text_surf, text_rect)

                inp = comps.get(TextInputComponent)
                if inp:
                    w = max(1, int(round(inp.width * scale_x * sx)))
                    h = max(1, int(round(inp.height * scale_y * sy)))
                    rect = pygame.Rect(int(round(x)), int(round(y)), w, h)
                    gpu.fill_rect(rect, inp.bg_color)
                    gpu.draw_rect(rect, (0, 0, 0))
                    text_str = inp.text
                    color = inp.text_color
                    if not text_str and inp.placeholder:
                        text_str = inp.placeholder
                        color = (150, 150, 150)
                    font_size = max(8, int(24 * min_scale))
                    text_surf = self._get_text_surface(None, font_size, text_str, color)
                    text_x = int(round(x + 5 * sx))
                    text_y = int(round(y + (h - text_surf.get_height()) * 0.5))
                    gpu.draw_sprite(
                        text_surf,
                        pygame.Rect(text_x, text_y, text_surf.get_width(), text_surf.get_height()),
                    )
                    if inp.is_focused and inp.cursor_visible:
                        caret_x = text_x + text_surf.get_width() + max(1, int(round(sx)))
                        caret_w = max(1, int(round(2 * min_scale)))
                        gpu.fill_rect(
                            pygame.Rect(caret_x, int(round(y + 4 * sy)), caret_w, max(1, int(round(h - 8 * sy)))),
                            inp.text_color,
                        )

                slider = comps.get(SliderComponent)
                if slider:
                    w = max(1, int(round(slider.width * scale_x * sx)))
                    h = max(1, int(round(slider.height * scale_y * sy)))
                    gpu.fill_rect(pygame.Rect(int(round(x)), int(round(y)), w, h), slider.track_color)
                    val_range = (slider.max_value - slider.min_value) or 1
                    pct = max(0.0, min(1.0, (slider.value - slider.min_value) / val_range))
                    handle_w = max(1, int(round(10 * sx)))
                    handle_x = int(round(x + (pct * w) - (handle_w * 0.5)))
                    handle_rect = pygame.Rect(handle_x, int(round(y - 5 * sy)), handle_w, max(1, int(round(h + 10 * sy))))
                    gpu.fill_rect(handle_rect, slider.handle_color)

                pbar = comps.get(ProgressBarComponent)
                if pbar:
                    w = max(1, int(round(pbar.width * scale_x * sx)))
                    h = max(1, int(round(pbar.height * scale_y * sy)))
                    gpu.fill_rect(pygame.Rect(int(round(x)), int(round(y)), w, h), pbar.bg_color)
                    val_range = (pbar.max_value - pbar.min_value) or 1
                    pct = max(0.0, min(1.0, (pbar.value - pbar.min_value) / val_range))
                    fill_w = int(round(w * pct))
                    if fill_w > 0:
                        gpu.fill_rect(pygame.Rect(int(round(x)), int(round(y)), fill_w, h), pbar.fill_color)

                chk = comps.get(CheckBoxComponent)
                if chk:
                    size = max(1, int(round(chk.size * scale_x * min_scale)))
                    rect = pygame.Rect(int(round(x)), int(round(y)), size, size)
                    gpu.fill_rect(rect, chk.checked_color if chk.checked else chk.unchecked_color)
                    gpu.draw_rect(rect, (0, 0, 0))
                    if chk.checked and size > 4:
                        gpu.fill_rect(rect.inflate(-4, -4), (255, 255, 255))

                txt = comps.get(TextRenderer)
                if txt:
                    font_size = max(8, int(txt.font_size * min_scale))
                    surf = self._get_text_surface(txt.font_path, font_size, txt.text, txt.color)
                    tw = max(1, int(round(surf.get_width() * abs(scale_x))))
                    th = max(1, int(round(surf.get_height() * abs(scale_y))))
                    gpu.draw_sprite(
                        surf,
                        pygame.Rect(int(round(x)), int(round(y)), tw, th),
                        angle=rotation,
                        flip_x=scale_x < 0,
                        flip_y=scale_y < 0,
                    )
        finally:
            if use_clip:
                gpu.renderer.set_viewport(None)

    def render_frame_gpu(
        self,
        entities: list[Entity],
        dt: float = 0.0,
        presentation_rect: pygame.Rect | None = None,
        interpolation_alpha: float = 1.0,
        skip_ui: bool | None = None,
        gpu_renderer=None,
    ) -> None:
        """Render the full scene (cameras, tilemaps, sprites, particles, UI) on GPURenderer."""
        gpu = gpu_renderer if gpu_renderer is not None else self.gpu_renderer
        if gpu is None or gpu.renderer is None:
            return
        self.interpolation_alpha = max(0.0, min(1.0, float(interpolation_alpha)))
        self._cached_surface_size = self._surface_size()

        design_w, design_h = self._get_design_size()
        pres_rect = presentation_rect if presentation_rect is not None else pygame.Rect(0, 0, design_w, design_h)
        if pres_rect.width <= 0 or pres_rect.height <= 0:
            return
        pres_sx = pres_rect.width / max(1, design_w)
        pres_sy = pres_rect.height / max(1, design_h)
        pres_ox = float(pres_rect.x)
        pres_oy = float(pres_rect.y)

        win_w, win_h = gpu.window_size
        win_bounds = pygame.Rect(0, 0, max(1, win_w), max(1, win_h))
        sorted_entities = self._get_sorted_entities(entities)

        for camera_view in self.get_camera_views(entities, dt):
            viewport = camera_view["viewport"]
            if viewport.width <= 0 or viewport.height <= 0:
                continue
            vx = int(math.floor(pres_ox + viewport.x * pres_sx))
            vy = int(math.floor(pres_oy + viewport.y * pres_sy))
            vr = int(math.ceil(pres_ox + viewport.right * pres_sx))
            vb = int(math.ceil(pres_oy + viewport.bottom * pres_sy))
            clipped = pygame.Rect(vx, vy, max(0, vr - vx), max(0, vb - vy)).clip(win_bounds)
            if clipped.width <= 0 or clipped.height <= 0:
                continue

            use_clip = clipped != win_bounds
            if use_clip:
                gpu.renderer.set_viewport(clipped)
                off_x = pres_ox - clipped.x
                off_y = pres_oy - clipped.y
            else:
                off_x = pres_ox
                off_y = pres_oy

            cam_zoom = camera_view["zoom"]
            vp_cx = viewport.x + viewport.width * 0.5
            vp_cy = viewport.y + viewport.height * 0.5
            cam_rotation = camera_view["rotation"]
            theta = math.radians(cam_rotation)
            cos_t = math.cos(theta)
            sin_t = math.sin(theta)
            cam_x = camera_view["x"]
            cam_y = camera_view["y"]

            try:
                self._render_particles_gpu(
                    camera_view, entities, ParticleEmitterComponent.LAYER_BEHIND,
                    gpu, pres_sx=pres_sx, pres_sy=pres_sy, off_x=off_x, off_y=off_y,
                )
                for entity in sorted_entities:
                    if not entity.is_visible():
                        continue
                    comps = entity.components
                    transform = comps.get(Transform)
                    if not transform:
                        continue
                    tilemap = comps.get(TilemapComponent)
                    if tilemap:
                        self._render_tilemap_gpu(
                            transform, tilemap, camera_view, gpu,
                            pres_sx=pres_sx, pres_sy=pres_sy, off_x=off_x, off_y=off_y,
                        )
                        continue
                    if SpriteRenderer in comps or AnimatorComponent in comps:
                        self._draw_sprite_entity_gpu(
                            entity, comps, transform, gpu, viewport,
                            vp_cx, vp_cy, cam_x, cam_y, cam_zoom, cam_rotation, cos_t, sin_t,
                            pres_sx=pres_sx, pres_sy=pres_sy, off_x=off_x, off_y=off_y,
                            max_render_distance=float(camera_view.get("max_render_distance", 0.0) or 0.0),
                        )
                self._render_particles_gpu(
                    camera_view, entities, ParticleEmitterComponent.LAYER_FRONT,
                    gpu, pres_sx=pres_sx, pres_sy=pres_sy, off_x=off_x, off_y=off_y,
                )
            finally:
                if use_clip:
                    gpu.renderer.set_viewport(None)

        should_skip_ui = self.skip_ui_render if skip_ui is None else bool(skip_ui)
        if not should_skip_ui:
            self.render_ui_gpu(entities, presentation_rect=pres_rect, gpu_renderer=gpu)

    def render_sprites_gpu(self, camera_view: dict, entities: list[Entity], gpu_renderer=None) -> int:
        """Draw frustum-culled sprites for *camera_view* directly on the SDL2 GPU backend."""
        gpu = gpu_renderer if gpu_renderer is not None else self.gpu_renderer
        if gpu is None:
            return 0
        viewport = camera_view["viewport"]
        if viewport.width <= 0 or viewport.height <= 0:
            return 0

        sorted_entities = self._get_sorted_entities(entities)
        cam_zoom = camera_view["zoom"]
        vp_cx = viewport.x + viewport.width * 0.5
        vp_cy = viewport.y + viewport.height * 0.5
        cam_rotation = camera_view["rotation"]
        theta = math.radians(cam_rotation)
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        cam_x = camera_view["x"]
        cam_y = camera_view["y"]

        drawn = 0
        for entity in sorted_entities:
            if not entity.is_visible():
                continue
            comps = entity.components
            transform = comps.get(Transform)
            if not transform or (SpriteRenderer not in comps and AnimatorComponent not in comps):
                continue
            if self._draw_sprite_entity_gpu(
                entity, comps, transform, gpu, viewport,
                vp_cx, vp_cy, cam_x, cam_y, cam_zoom, cam_rotation, cos_t, sin_t,
                max_render_distance=float(camera_view.get("max_render_distance", 0.0) or 0.0),
            ):
                drawn += 1
        return drawn

    def _render_tilemap_entity(self, entity: Entity, transform: Transform, tilemap: TilemapComponent, camera_view: dict, blit_sequence: list | None = None):
        frames = tilemap.get_tileset_frames()
        if not frames:
            return
        tilemap.ensure_layer_sizes()

        cell_w = max(1, int(getattr(tilemap, "cell_width", tilemap.tileset.tile_width)))
        cell_h = max(1, int(getattr(tilemap, "cell_height", tilemap.tileset.tile_height)))

        # Treat tilemap transform as top-left anchor in world space.
        origin_x = float(transform.x)
        origin_y = float(transform.y)

        # Culling: compute visible tile bounds from all 4 viewport corners (supports rotation).
        viewport = camera_view["viewport"]
        corners = (
            self.screen_to_world(float(viewport.left), float(viewport.top), camera_view=camera_view),
            self.screen_to_world(float(viewport.right), float(viewport.top), camera_view=camera_view),
            self.screen_to_world(float(viewport.right), float(viewport.bottom), camera_view=camera_view),
            self.screen_to_world(float(viewport.left), float(viewport.bottom), camera_view=camera_view),
        )
        min_x = min(c[0] for c in corners)
        max_x = max(c[0] for c in corners)
        min_y = min(c[1] for c in corners)
        max_y = max(c[1] for c in corners)

        # For infinite tilemap, no bounds checking
        start_tx = int((min_x - origin_x) // cell_w) - 1
        end_tx = int((max_x - origin_x) // cell_w) + 1
        start_ty = int((min_y - origin_y) // cell_h) - 1
        end_ty = int((max_y - origin_y) // cell_h) + 1

        zoom = max(0.01, float(camera_view["zoom"]))
        scaled_cell_w = max(1, int(cell_w * zoom))
        scaled_cell_h = max(1, int(cell_h * zoom))

        # Cache scaled frames per zoom bucket to reduce repeated scaling.
        if not hasattr(tilemap, "_scaled_frame_cache"):
            tilemap._scaled_frame_cache = {}
        scale_key = (scaled_cell_w, scaled_cell_h)
        scaled_frames = tilemap._scaled_frame_cache.get(scale_key)
        if scaled_frames is None:
            scaled_frames = []
            for frame in frames:
                try:
                    scaled_frames.append(pygame.transform.scale(frame, (scaled_cell_w, scaled_cell_h)))
                except Exception:
                    scaled_frames.append(frame)
            # Keep cache bounded
            if len(tilemap._scaled_frame_cache) > 12:
                tilemap._scaled_frame_cache.clear()
            tilemap._scaled_frame_cache[scale_key] = scaled_frames

        # P9-4: Precompute affine transform constants once instead of
        # calling world_to_screen() per tile (avoids per-tile trig + dict lookups).
        cam_vx = float(camera_view["x"])
        cam_vy = float(camera_view["y"])
        cam_rot = math.radians(camera_view["rotation"])
        cos_t = math.cos(cam_rot)
        sin_t = math.sin(cam_rot)
        cam_zoom = float(camera_view["zoom"])
        vp = camera_view["viewport"]
        vp_cx = vp.x + vp.width * 0.5
        vp_cy = vp.y + vp.height * 0.5
        blit = self.surface.blit

        for layer in tilemap.layers:
            if not getattr(layer, "visible", True):
                continue
            layer_min_zoom = float(getattr(layer, "min_zoom", 0.0) or 0.0)
            layer_max_zoom = getattr(layer, "max_zoom", math.inf)
            if cam_zoom < layer_min_zoom or (layer_max_zoom is not None and cam_zoom > float(layer_max_zoom)):
                continue
            for ty in range(start_ty, end_ty + 1):
                world_y = origin_y + (ty * cell_h) + (cell_h * 0.5)
                dy = world_y - cam_vy
                for tx in range(start_tx, end_tx + 1):
                    tile_id = layer.get_world(tx, ty)
                    if not tile_id:
                        continue
                    frame_index = int(tile_id) - 1
                    if frame_index < 0 or frame_index >= len(scaled_frames):
                        continue
                    world_x = origin_x + (tx * cell_w) + (cell_w * 0.5)
                    dx = world_x - cam_vx
                    sx = vp_cx + (dx * cos_t + dy * sin_t) * cam_zoom
                    sy = vp_cy + (-dx * sin_t + dy * cos_t) * cam_zoom
                    img = scaled_frames[frame_index]
                    rect = img.get_rect(center=(sx, sy))
                    if blit_sequence is not None:
                        blit_sequence.append((img, rect))
                    else:
                        blit(img, rect)

    def _render_particles_layer(self, camera_view: dict, entities: list[Entity], layer: str):
        if self.world:
            particle_entities = self.world.get_entities_with(Transform, ParticleEmitterComponent)
        else:
            particle_entities = entities

        # Pre-compute camera constants once for all particles
        cam_x = camera_view["x"]
        cam_y = camera_view["y"]
        cam_zoom = max(0.01, camera_view["zoom"])
        max_render_distance = float(camera_view.get("max_render_distance", 0.0) or 0.0)
        viewport = camera_view["viewport"]
        vp_cx = viewport.x + viewport.width * 0.5
        vp_cy = viewport.y + viewport.height * 0.5
        theta = math.radians(camera_view["rotation"])
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        surf_w = self._cached_surface_size[0]
        surf_h = self._cached_surface_size[1]
        surface = self.surface
        blit = surface.blit

        for entity in particle_entities:
            if not entity.is_visible():
                continue
            comps = entity.components
            transform = comps.get(Transform)
            emitter = comps.get(ParticleEmitterComponent)
            if not transform or not emitter or emitter.render_layer != layer:
                continue
            transform_values = self._get_entity_transform_values(entity, transform)
            if transform_values is None:
                continue
            state = emitter._particle_state
            if not state:
                continue
            alive = state["alive"]
            if alive <= 0:
                continue
            bounds = self._particle_emitter_screen_bounds(state, transform_values, emitter, camera_view)
            if bounds is not None:
                bx, by, br, wx, wy, wr = bounds
                if max_render_distance > 0.0:
                    ddx = wx - cam_x
                    ddy = wy - cam_y
                    reach = max_render_distance + wr
                    if ddx * ddx + ddy * ddy > reach * reach:
                        continue
                if (bx + br < viewport.left or bx - br > viewport.right or
                        by + br < viewport.top or by - br > viewport.bottom):
                    continue
            self.overlay_dirty = True

            # Local refs for hot loop
            s_x = state["x"]; s_y = state["y"]
            s_age = state["age"]; s_life = state["life"]
            s_size0 = state["size0"]; s_size1 = state["size1"]
            s_r0 = state["r0"]; s_g0 = state["g0"]; s_b0 = state["b0"]; s_a0 = state["a0"]
            s_r1 = state["r1"]; s_g1 = state["g1"]; s_b1 = state["b1"]; s_a1 = state["a1"]
            local_space = emitter.local_space
            tx_0 = transform_values[0] if local_space else 0.0
            ty_0 = transform_values[1] if local_space else 0.0
            shape = emitter.shape
            blend_add = emitter.blend_additive
            SHAPE_PIXEL = ParticleEmitterComponent.SHAPE_PIXEL
            SHAPE_SQUARE = ParticleEmitterComponent.SHAPE_SQUARE

            for i in range(alive):
                life = s_life[i]
                if life <= 0:
                    continue
                t = s_age[i] / life
                if t > 1.0: t = 1.0
                size = s_size0[i] + ((s_size1[i] - s_size0[i]) * t)
                radius = int(size * cam_zoom * 0.5)
                if radius < 1:
                    radius = 1
                a = int(s_a0[i] + ((s_a1[i] - s_a0[i]) * t))
                if a <= 0:
                    continue
                # Inline world_to_screen
                px = s_x[i] + tx_0 - cam_x
                py = s_y[i] + ty_0 - cam_y
                ix = int(vp_cx + (px * cos_t + py * sin_t) * cam_zoom)
                iy = int(vp_cy + (-px * sin_t + py * cos_t) * cam_zoom)

                if shape == SHAPE_PIXEL:
                    if ix < viewport.left or ix >= viewport.right or iy < viewport.top or iy >= viewport.bottom:
                        continue
                elif (ix + radius + 1 < viewport.left or ix - radius - 1 > viewport.right or
                      iy + radius + 1 < viewport.top or iy - radius - 1 > viewport.bottom):
                    continue

                if shape == SHAPE_PIXEL:
                    if 0 <= ix < surf_w and 0 <= iy < surf_h:
                        surface.set_at((ix, iy), (
                            int(s_r0[i] + ((s_r1[i] - s_r0[i]) * t)),
                            int(s_g0[i] + ((s_g1[i] - s_g0[i]) * t)),
                            int(s_b0[i] + ((s_b1[i] - s_b0[i]) * t)),
                            a))
                    continue

                r = int(s_r0[i] + ((s_r1[i] - s_r0[i]) * t))
                g = int(s_g0[i] + ((s_g1[i] - s_g0[i]) * t))
                b = int(s_b0[i] + ((s_b1[i] - s_b0[i]) * t))

                if shape == SHAPE_SQUARE:
                    w = max(1, radius * 2)
                    pygame.draw.rect(surface, (r, g, b, a), (ix - radius, iy - radius, w, w))
                    continue

                particle_surface = self._get_particle_surface(radius, r, g, b, a)
                pos = (ix - radius, iy - radius)
                if blend_add:
                    blit(particle_surface, pos, special_flags=pygame.BLEND_RGBA_ADD)
                else:
                    blit(particle_surface, pos)

    def _get_particle_surface(self, radius: int, r: int, g: int, b: int, a: int):
        key = (
            int(max(1, min(96, radius))),
            int(max(0, min(255, (r // 8) * 8))),
            int(max(0, min(255, (g // 8) * 8))),
            int(max(0, min(255, (b // 8) * 8))),
            int(max(0, min(255, (a // 8) * 8)))
        )
        cached = self._particle_surface_cache.get(key)
        if cached is not None:
            self._particle_surface_cache.move_to_end(key)
            return cached

        radius = key[0]
        diameter = radius * 2
        surface = pygame.Surface((diameter, diameter), pygame.SRCALPHA)
        center = radius
        steps = max(2, radius)
        for step in range(steps, 0, -1):
            t = step / steps
            alpha = int(key[4] * (t * t))
            if alpha <= 0:
                continue
            pygame.draw.circle(surface, (key[1], key[2], key[3], alpha), (center, center), max(1, int(radius * t)))
        self._particle_surface_cache[key] = surface
        while len(self._particle_surface_cache) > self._particle_cache_max:
            self._particle_surface_cache.popitem(last=False)
        return surface
