import pygame
from core.ecs import System, Entity
from core.components import Transform, Transform3D
from core.components.ui import (
    ButtonComponent, TextInputComponent, SliderComponent,
    CheckBoxComponent, UIComponent, HBoxContainerComponent,
    VBoxContainerComponent, GridBoxContainerComponent,
    ImageRenderer, ProgressBarComponent, TextRenderer,
    UICanvasComponent, resolve_ui_mode, resolve_pixels_per_unit,
)
from core.input import Input
from core.components.script import ScriptComponent
from core.logger import get_logger

_ui_logger = get_logger("ui_system")

class UISystem(System):
    required_components = (ButtonComponent, TextInputComponent, SliderComponent,
                           CheckBoxComponent, UIComponent, HBoxContainerComponent,
                           VBoxContainerComponent, GridBoxContainerComponent,
                           ImageRenderer, ProgressBarComponent, TextRenderer)

    def __init__(self):
        super().__init__()
        self.focused_entity = None
        self.dragging_entity = None
        self.last_mouse_pressed = False
        # Pixel size of the coordinate space Input.get_game_mouse_position()
        # reports in (design resolution or window size). Used for world-space
        # UI ray picking.
        self.viewport_size = (1280, 720)
        # Design resolution + design->surface mapping flag, mirroring
        # RenderSystem so hit rects match rendered widget positions.
        self.design_size = None
        self.ui_map_design_to_surface = False

        # Initialize font for size calculations if needed
        if not pygame.font.get_init():
            pygame.font.init()
        self.font_cache = {}

    # -- UI transform resolution --------------------------------------------

    @staticmethod
    def _get_ui_transform(entity: Entity):
        """Return the transform used for screen-space UI interaction.

        Returns a ``Transform`` or a screen-mode ``Transform3D``; returns
        None for world-space UI entities and entities without a transform.
        Mirrors ``RenderSystem._get_ui_screen_transform``: world-mode entities
        are only treated as world UI when they have a ``Transform3D``.
        """
        t3d = entity.get_component(Transform3D)
        if (resolve_ui_mode(entity) == UICanvasComponent.MODE_WORLD
                and t3d is not None):
            return None
        transform = entity.get_component(Transform)
        if transform is not None:
            return transform
        return t3d

    @staticmethod
    def _is_world_ui(entity: Entity) -> bool:
        """True when the entity is a UI widget rendered in world space."""
        return (
            resolve_ui_mode(entity) == UICanvasComponent.MODE_WORLD
            and entity.get_component(Transform3D) is not None
        )

    def update(self, dt: float, entities: list[Entity]):
        # 1. Update Layouts
        self._update_layouts(entities)
        
        # 2. Handle Input
        mouse_pos = Input.get_game_mouse_position()
        mouse_pressed = Input.get_mouse_button(0) # Left click
        events = Input.get_events()
        
        # Filter UI entities (screen-space Transform or screen-mode Transform3D,
        # plus world-space UI entities handled via ray picking below)
        if self.world:
            cached_ui = set(self.world.get_entities_with(UIComponent))
            ui_entities = [
                entity for entity in entities
                if entity in cached_ui and entity.is_visible()
            ]
        else:
            ui_entities = []
            for e in entities:
                if e.is_visible() and any(
                    isinstance(c, UIComponent) for c in e.components.values()
                ):
                    ui_entities.append(e)

        # World-space UI ray picking (3D scenes, mode="world")
        world_picks = self._pick_world_ui(ui_entities, mouse_pos) if self.world else {}
        world_nearest = world_picks.get("__nearest__")

        # Reverse for input priority (top-most first)
        # Assuming entities list order is draw order (Painter's algorithm)
        ui_entities.reverse()

        handled_click = False

        for entity in ui_entities:
            world_ui = self._is_world_ui(entity)
            transform = None if world_ui else self._get_ui_transform(entity)
            if not world_ui and transform is None:
                continue
            is_hovered_world = world_ui and entity is world_nearest
            hit = world_picks.get(entity) if is_hovered_world else None
            hover_arg = is_hovered_world if world_ui else None

            # Button
            btn = entity.get_component(ButtonComponent)
            if btn:
                if self._handle_button(entity, btn, transform, mouse_pos, mouse_pressed, handled_click,
                                       hovered_override=hover_arg):
                    handled_click = True

            # CheckBox
            chk = entity.get_component(CheckBoxComponent)
            if chk:
                if self._handle_checkbox(entity, chk, transform, mouse_pos, mouse_pressed, handled_click,
                                         hovered_override=hover_arg):
                    handled_click = True

            # Slider
            slider = entity.get_component(SliderComponent)
            if slider:
                 if self._handle_slider(entity, slider, transform, mouse_pos, mouse_pressed, handled_click,
                                        hovered_override=hover_arg,
                                        hit_local=hit):
                     handled_click = True

            # TextInput
            txt_input = entity.get_component(TextInputComponent)
            if txt_input:
                if self._handle_text_input(
                    entity, txt_input, transform, mouse_pos, mouse_pressed, events, handled_click, dt,
                    hovered_override=hover_arg,
                ):
                    handled_click = True
                    
        # Handle dragging outside
        if self.dragging_entity:
            # Continue dragging logic even if mouse moved away
            slider = self.dragging_entity.get_component(SliderComponent)
            transform = self.dragging_entity.get_component(Transform)
            if self._is_world_ui(self.dragging_entity):
                transform = None
            if slider and (transform is not None or self._is_world_ui(self.dragging_entity)):
                if not mouse_pressed:
                    self.dragging_entity = None
                    slider.is_dragging = False
                else:
                    if transform is not None:
                        self._update_slider_value(self.dragging_entity, slider, transform, mouse_pos)
                    else:
                        pick = self._pick_world_ui([self.dragging_entity], mouse_pos)
                        hit = pick.get(self.dragging_entity)
                        if hit is not None:
                            self._update_slider_value_world(slider, hit)

        self.last_mouse_pressed = mouse_pressed

    @staticmethod
    def _get_layout_transform(entity: Entity):
        """Transform used for UI layout: 2D Transform or any Transform3D."""
        transform = entity.get_component(Transform)
        if transform is not None:
            return transform
        return entity.get_component(Transform3D)

    def _update_layouts(self, entities: list[Entity]):
        if self.world:
            cached_containers = set(self.world.get_entities_with(HBoxContainerComponent))
            cached_containers.update(self.world.get_entities_with(VBoxContainerComponent))
            cached_containers.update(self.world.get_entities_with(GridBoxContainerComponent))
            container_entities = [entity for entity in entities if entity in cached_containers]
        else:
            container_entities = entities

        for entity in container_entities:
            hbox = entity.get_component(HBoxContainerComponent)
            vbox = entity.get_component(VBoxContainerComponent)
            grid = entity.get_component(GridBoxContainerComponent)

            if not (hbox or vbox or grid):
                continue

            transform = self._get_layout_transform(entity)
            if transform is None:
                continue

            children = entity.get_children()
            if not children:
                continue

            start_x = transform.x
            start_y = transform.y

            current_x = start_x
            current_y = start_y

            # Dimensions tracking
            max_row_h = 0
            max_row_w = 0 # For VBox/Grid
            grid_width = 0.0 # For Grid

            valid_children_count = 0

            for i, child in enumerate(children):
                child_transform = self._get_layout_transform(child)
                if child_transform is None:
                    continue
                
                valid_children_count += 1
                
                w, h = self._get_ui_size(child)
                # Apply scale
                w *= child_transform.scale_x
                h *= child_transform.scale_y
                
                if hbox:
                    # Only update if changed to avoid jitter/float drift if possible, 
                    # but Transform setter handles propagation logic so we just set world pos.
                    child_transform.x = current_x
                    child_transform.y = start_y 
                    current_x += w + hbox.spacing
                    max_row_h = max(max_row_h, h)
                    
                elif vbox:
                    child_transform.x = start_x
                    child_transform.y = current_y
                    current_y += h + vbox.spacing
                    max_row_w = max(max_row_w, w)
                    
                elif grid:
                    cols = max(1, int(grid.columns or 1))
                    col = i % cols
                    row = i // cols
                    
                    if col == 0 and i > 0:
                        current_x = start_x
                        current_y += max_row_h + grid.spacing_y
                        max_row_h = 0
                    
                    child_transform.x = current_x
                    child_transform.y = current_y
                    
                    current_x += w + grid.spacing_x
                    max_row_h = max(max_row_h, h)
                    grid_width = max(grid_width, current_x - start_x - grid.spacing_x)

            # Update container dimensions
            if hbox:
                hbox.width = max(0, current_x - start_x - hbox.spacing) if valid_children_count > 0 else 0.0
                hbox.height = max_row_h
            elif vbox:
                vbox.width = max_row_w
                vbox.height = max(0, current_y - start_y - vbox.spacing) if valid_children_count > 0 else 0.0
            elif grid:
                grid.width = grid_width
                grid.height = current_y + max_row_h - start_y

    def _get_ui_size(self, entity):
        width = 0
        height = 0
        
        # Button
        btn = entity.get_component(ButtonComponent)
        if btn:
            width = max(width, btn.width)
            height = max(height, btn.height)
            
        # Image
        img = entity.get_component(ImageRenderer)
        if img:
            width = max(width, img.width)
            height = max(height, img.height)
            
        # TextInput
        txt = entity.get_component(TextInputComponent)
        if txt:
            width = max(width, txt.width)
            height = max(height, txt.height)
            
        # Slider
        slider = entity.get_component(SliderComponent)
        if slider:
            width = max(width, slider.width)
            height = max(height, slider.height)
            
        # ProgressBar
        bar = entity.get_component(ProgressBarComponent)
        if bar:
            width = max(width, bar.width)
            height = max(height, bar.height)
            
        # CheckBox
        chk = entity.get_component(CheckBoxComponent)
        if chk:
            width = max(width, chk.size)
            height = max(height, chk.size)

        # TextRenderer
        text = entity.get_component(TextRenderer)
        if text:
            # Estimate text size
            font_size = text.font_size
            # Basic estimation if font not loaded: width ~ 0.6 * size * chars, height ~ size
            # Or try to use pygame font
            try:
                key = (text.font_path, text.font_size)
                if key not in self.font_cache:
                    self.font_cache[key] = pygame.font.Font(text.font_path, text.font_size)
                font = self.font_cache[key]
                size = font.size(text.text)
                width = max(width, size[0])
                height = max(height, size[1])
            except:
                # Fallback estimation
                width = max(width, len(text.text) * (font_size * 0.6))
                height = max(height, font_size)

        return width, height

    # -- World-space UI picking ----------------------------------------------

    _INTERACTIVE_UI_TYPES = (ButtonComponent, CheckBoxComponent, SliderComponent, TextInputComponent)

    def _get_primary_3d_view(self):
        """Return the primary 3D camera view dict used for rendering.

        Delegates to the world's ``Render3DSystem.get_camera_views`` so picking
        uses the exact same camera (including the no-camera fallback view and
        ``use_camera_components`` handling) as the renderer.
        """
        if not self.world:
            return None
        rs = None
        for system in getattr(self.world, "systems", []):
            if type(system).__name__ == "Render3DSystem":
                rs = system
                break
        if rs is None:
            return None
        vw, vh = self.viewport_size
        if vw <= 0 or vh <= 0:
            return None
        try:
            views = rs.get_camera_views(list(self.world.entities), vw, vh)
        except Exception:
            return None
        return views[0] if views else None

    def _mouse_ray_world(self, view, mouse_pos):
        """Unproject the mouse position to a world-space ray (origin, dir).

        *view* is a dict from ``Render3DSystem.get_camera_views`` containing
        ``view``, ``proj`` matrices and a ``viewport`` pixel rect; the mouse is
        mapped into that rect before unprojection.
        """
        from core.math3d import Vector3
        try:
            vx, vy, vw, vh = view["viewport"]
            mx, my = float(mouse_pos[0]), float(mouse_pos[1])
            if vw <= 0 or vh <= 0:
                return None
            if not (vx <= mx < vx + vw and vy <= my < vy + vh):
                return None
            ndc_x = ((mx - vx) / vw) * 2.0 - 1.0
            ndc_y = 1.0 - ((my - vy) / vh) * 2.0
            view_mat = view["view"]
            proj_mat = view["proj"]
            inv = (proj_mat * view_mat).inverse()
            near = inv.transform_point(Vector3(ndc_x, ndc_y, -1.0))
            far = inv.transform_point(Vector3(ndc_x, ndc_y, 1.0))
            direction = far - near
            if direction.sqr_magnitude() < 1e-12:
                return None
            return near, direction.normalize()
        except Exception:
            return None

    def _ray_hit_ui_quad(self, entity, origin, direction):
        """Intersect a world-space UI quad; return local hit info or None."""
        from core.math3d import Vector3
        from core.ui_raster import build_world_ui_quad
        quad = build_world_ui_quad(entity)
        if quad is None:
            return None
        model, wu, hu = quad
        try:
            inv = model.inverse()
        except Exception:
            return None
        o = inv.transform_point(origin)
        d = inv.transform_direction(direction)
        if abs(d.z) < 1e-8:
            return None
        t = -o.z / d.z
        if t <= 0.0:
            return None
        hit = o + d * t
        # model maps unit-quad space [0, 1] x [0, 1] to world; the pivot point
        # sits at the transform position.
        if 0.0 <= hit.x <= 1.0 and 0.0 <= hit.y <= 1.0:
            lx = hit.x * wu
            ly = hit.y * hu
            world_hit = model.transform_point(Vector3(hit.x, hit.y, 0.0))
            dist = (origin - world_hit).magnitude()
            return (lx, ly, wu, hu, dist)
        return None

    def _pick_world_ui(self, ui_entities, mouse_pos):
        """Return {entity: hit} for world-space UI under the mouse, plus the
        nearest hit entity (stored under the ``"__nearest__"`` key)."""
        candidates = [
            e for e in ui_entities
            if e.is_visible()
            and self._is_world_ui(e)
            and any(e.get_component(t) is not None for t in self._INTERACTIVE_UI_TYPES)
        ]
        if not candidates:
            return {}
        view = self._get_primary_3d_view()
        if view is None:
            return {}
        ray = self._mouse_ray_world(view, mouse_pos)
        if ray is None:
            return {}
        origin, direction = ray
        hits = {}
        nearest = None
        nearest_dist = float("inf")
        for e in candidates:
            hit = self._ray_hit_ui_quad(e, origin, direction)
            if hit is None:
                continue
            hits[e] = hit
            if hit[4] < nearest_dist:
                nearest_dist = hit[4]
                nearest = e
        if nearest is not None:
            hits["__nearest__"] = nearest
        return hits

    # -- Widget handlers ------------------------------------------------------

    def _get_rect(self, entity, transform, width, height):
        if transform is None:
            return None
        # Match RenderSystem.render_ui: the entity pivot (default center) is
        # placed at the transform position and the widget is drawn at the
        # resulting top-left of the entity's measured bounds.
        sx = sy = 1.0
        if self.ui_map_design_to_surface and self.design_size:
            dw, dh = self.design_size
            vw, vh = self.viewport_size
            if dw > 0 and dh > 0 and (vw, vh) != (dw, dh):
                sx = vw / dw
                sy = vh / dh
        scale_x = transform.scale_x
        scale_y = transform.scale_y
        try:
            from core.ui_raster import measure_ui_entity
            mw, mh = measure_ui_entity(entity)
        except Exception:
            mw, mh = width, height
        pivot = getattr(transform, "pivot", None)
        px = float(pivot.x) if pivot is not None else 0.5
        py = float(pivot.y) if pivot is not None else 0.5
        content_w = mw * scale_x * sx
        content_h = mh * scale_y * sy
        x = transform.x * sx - px * content_w
        y = transform.y * sy - py * content_h
        w = width * scale_x * sx
        h = height * scale_y * sy
        return pygame.Rect(int(x), int(y), max(1, int(w)), max(1, int(h)))

    def _handle_button(self, entity, btn, transform, mouse_pos, mouse_pressed, handled_click,
                       hovered_override=None):
        rect = self._get_rect(entity, transform, btn.width, btn.height)
        if hovered_override is not None:
            hovered = hovered_override
        else:
            hovered = rect is not None and rect.collidepoint(mouse_pos)
        
        if handled_click:
            btn.is_hovered = False
            btn.is_pressed = False
            return False

        btn.is_hovered = hovered
        
        if hovered:
            if mouse_pressed:
                btn.is_pressed = True
                return True # Consume click
            else:
                if btn.is_pressed: # Release inside
                    # Clicked!
                    self._trigger_event(entity, "on_click")
                    btn.is_pressed = False
                return False
        else:
            btn.is_pressed = False
            return False

    def _handle_checkbox(self, entity, chk, transform, mouse_pos, mouse_pressed, handled_click,
                         hovered_override=None):
        rect = self._get_rect(entity, transform, chk.size, chk.size)
        if hovered_override is not None:
            hovered = hovered_override
        else:
            hovered = rect is not None and rect.collidepoint(mouse_pos)
        
        if handled_click: return False
        
        if hovered and mouse_pressed and not self.last_mouse_pressed:
            chk.checked = not chk.checked
            self._trigger_event(entity, "on_toggle", chk.checked)
            return True
        return False

    def _handle_slider(self, entity, slider, transform, mouse_pos, mouse_pressed, handled_click,
                       hovered_override=None, hit_local=None):
        rect = self._get_rect(entity, transform, slider.width, slider.height)
        if hovered_override is not None:
            hovered = hovered_override
        else:
            hovered = rect is not None and rect.collidepoint(mouse_pos)

        if self.dragging_entity == entity:
            return True # Already handling

        if handled_click: return False

        if hovered and mouse_pressed and not self.last_mouse_pressed:
            self.dragging_entity = entity
            slider.is_dragging = True
            if hit_local is not None:
                self._update_slider_value_world(slider, hit_local)
            else:
                self._update_slider_value(entity, slider, transform, mouse_pos)
            return True
        return False

    def _update_slider_value(self, entity, slider, transform, mouse_pos):
        rect = self._get_rect(entity, transform, slider.width, slider.height)
        if rect is None or rect.width <= 0:
            return
        rel_x = mouse_pos[0] - rect.x
        pct = max(0.0, min(1.0, rel_x / rect.width))
        self._set_slider_pct(slider, pct)

    def _update_slider_value_world(self, slider, hit):
        # hit = (lx, ly, wu, hu, dist); lx spans [0, wu]
        _lx, _ly, wu, _hu, _dist = hit
        if wu <= 0:
            return
        self._set_slider_pct(slider, max(0.0, min(1.0, _lx / wu)))

    def _set_slider_pct(self, slider, pct):
        val_range = slider.max_value - slider.min_value
        new_val = slider.min_value + (val_range * pct)
        if new_val != slider.value:
            slider.value = new_val
            self._trigger_event(self.dragging_entity, "on_value_changed", slider.value)

    def _handle_text_input(self, entity, txt_input, transform, mouse_pos, mouse_pressed, events, handled_click, dt: float,
                           hovered_override=None):
        rect = self._get_rect(entity, transform, txt_input.width, txt_input.height)
        if hovered_override is not None:
            hovered = hovered_override
        else:
            hovered = rect is not None and rect.collidepoint(mouse_pos)
        
        # Focus handling
        if mouse_pressed and not self.last_mouse_pressed:
            if hovered and not handled_click:
                self.focused_entity = entity
                txt_input.is_focused = True
                return True
            else:
                if self.focused_entity == entity:
                    self.focused_entity = None
                    txt_input.is_focused = False
        
        if self.focused_entity == entity:
            # Handle text input
            for event in events:
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_BACKSPACE:
                        txt_input.text = txt_input.text[:-1]
                        self._trigger_event(entity, "on_text_changed", txt_input.text)
                    elif event.key == pygame.K_RETURN:
                         self._trigger_event(entity, "on_submit", txt_input.text)
                         self.focused_entity = None
                         txt_input.is_focused = False
                elif event.type == pygame.TEXTINPUT:
                    txt_input.text += event.text
                    self._trigger_event(entity, "on_text_changed", txt_input.text)
            
            # Cursor blink (real frame dt so blink rate is consistent across FPS)
            txt_input.cursor_timer += max(0.0, float(dt))
            if txt_input.cursor_timer >= 0.5:
                txt_input.cursor_timer = 0
                txt_input.cursor_visible = not txt_input.cursor_visible
        else:
            txt_input.is_focused = False
            txt_input.cursor_visible = False
            
        return False

    def _trigger_event(self, entity, method_name, *args):
        # Call method on script if exists
        script = entity.get_component(ScriptComponent)
        if script and script.instance:
            if hasattr(script.instance, method_name):
                try:
                    getattr(script.instance, method_name)(*args)
                except Exception as e:
                    _ui_logger.error("Error calling UI callback", method=method_name, entity=entity.name, error=str(e))
