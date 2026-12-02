
import pygame
from core.ecs import Component
from core.resources import ResourceManager
from core.vector import Vector2

class UIComponent(Component):
    """Base class for all UI components"""
    pass

class TextRenderer(UIComponent):
    def __init__(self, text="Text", font_size=24, color=(255, 255, 255), font_path=None):
        self.entity = None
        self.text = text
        self.font_size = font_size
        self.color = color
        self.font_path = font_path

class ButtonComponent(UIComponent):
    def __init__(self, text="Button", width=100.0, height=40.0, 
                 normal_color=(100, 100, 100), hover_color=(150, 150, 150), 
                 pressed_color=(50, 50, 50), text_color=(255, 255, 255)):
        self.entity = None
        self.text = text
        self.width = width
        self.height = height
        self.normal_color = normal_color
        self.hover_color = hover_color
        self.pressed_color = pressed_color
        self.text_color = text_color
        self.is_hovered = False
        self.is_pressed = False

class TextInputComponent(UIComponent):
    def __init__(self, text="", placeholder="Enter text...", width=200.0, height=30.0,
                 bg_color=(255, 255, 255), text_color=(0, 0, 0)):
        self.entity = None
        self.text = text
        self.placeholder = placeholder
        self.width = width
        self.height = height
        self.bg_color = bg_color
        self.text_color = text_color
        self.is_focused = False
        self.cursor_visible = False
        self.cursor_timer = 0.0

class SliderComponent(UIComponent):
    def __init__(self, value=0.0, min_value=0.0, max_value=1.0, width=200.0, height=20.0,
                 track_color=(100, 100, 100), handle_color=(200, 200, 200)):
        self.entity = None
        self.value = value
        self.min_value = min_value
        self.max_value = max_value
        self.width = width
        self.height = height
        self.track_color = track_color
        self.handle_color = handle_color
        self.is_dragging = False

class ProgressBarComponent(UIComponent):
    def __init__(self, value=0.5, min_value=0.0, max_value=1.0, width=200.0, height=20.0,
                 bg_color=(100, 100, 100), fill_color=(0, 200, 0)):
        self.entity = None
        self.value = value
        self.min_value = min_value
        self.max_value = max_value
        self.width = width
        self.height = height
        self.bg_color = bg_color
        self.fill_color = fill_color

class CheckBoxComponent(UIComponent):
    def __init__(self, checked=False, size=20.0, 
                 checked_color=(0, 200, 0), unchecked_color=(200, 200, 200)):
        self.entity = None
        self.checked = checked
        self.size = size
        self.checked_color = checked_color
        self.unchecked_color = unchecked_color

class ImageRenderer(UIComponent):
    def __init__(self, image_path=None, color=(255, 255, 255), width=50.0, height=50.0):
        self.entity = None
        self.image_path = image_path
        self.color = color
        self.width = width
        self.height = height
        self.image = None
        
        if self.image_path:
            self.load_image(self.image_path)
        elif not ResourceManager._headless:
            self._create_default_surface()

    def load_image(self, path):
        img = ResourceManager.load_image(path)
        if img:
            self.image = img
            self.width = float(img.get_width())
            self.height = float(img.get_height())
            self.image_path = path
        elif not ResourceManager._headless:
            self._create_default_surface()

    def _create_default_surface(self):
        if ResourceManager._headless:
            return
        self.image = pygame.Surface((int(self.width), int(self.height)), pygame.SRCALPHA)
        self.image.fill(self.color)

class HBoxContainerComponent(UIComponent):
    def __init__(self, spacing=5.0):
        self.entity = None
        self.spacing = spacing
        self.width = 0.0
        self.height = 0.0

class VBoxContainerComponent(UIComponent):
    def __init__(self, spacing=5.0):
        self.entity = None
        self.spacing = spacing
        self.width = 0.0
        self.height = 0.0

class GridBoxContainerComponent(UIComponent):
    def __init__(self, columns=2, spacing_x=5.0, spacing_y=5.0):
        self.entity = None
        self.columns = columns
        self.spacing_x = spacing_x
        self.spacing_y = spacing_y
        self.width = 0.0
        self.height = 0.0


class UICanvasComponent(Component):
    """Controls how a UI entity (and its descendants) is rendered and picked.

    Put a single canvas at the root of a UI subtree — every descendant
    inherits the mode automatically (``resolve_ui_mode`` walks ancestors).
    Canvases must not be nested: an entity with a canvas cannot live under
    another canvas (see ``canvas_would_conflict``).

    ``mode``:
      - ``"screen"``: screen-space overlay (HUD). Works with both the 2D
        ``Transform`` and ``Transform3D`` (x/y are pixel coordinates).
      - ``"world"``: rendered as an unlit textured quad in the 3D world at the
        entity's ``Transform3D`` position/orientation (requires ``Transform3D``;
        entities without one fall back to screen-space rendering so they never
        silently disappear).

    ``pixels_per_unit`` scales world-space UI: a 100px widget at the default
    100 px/unit covers 1 world unit. ``sort_order`` is reserved for draw-order
    sorting of world-space quads.
    """

    MODE_SCREEN = "screen"
    MODE_WORLD = "world"

    def __init__(self, mode: str = "screen", pixels_per_unit: float = 100.0,
                 sort_order: int = 0):
        self.entity = None
        m = str(mode or "screen").lower()
        self.mode = m if m in (self.MODE_SCREEN, self.MODE_WORLD) else self.MODE_SCREEN
        self.pixels_per_unit = max(1.0, float(pixels_per_unit))
        self.sort_order = int(sort_order)


def find_ui_canvas(entity) -> "UICanvasComponent | None":
    """Return the nearest UICanvasComponent on the entity or its ancestors."""
    cur = entity
    while cur is not None:
        canvas = cur.components.get(UICanvasComponent) if hasattr(cur, "components") else None
        if canvas is not None:
            return canvas
        cur = getattr(cur, "parent", None)
    return None


def has_canvas_ancestor(entity) -> bool:
    """True if any strict ancestor of ``entity`` carries a UICanvasComponent."""
    cur = getattr(entity, "parent", None)
    while cur is not None:
        if getattr(cur, "components", {}).get(UICanvasComponent) is not None:
            return True
        cur = getattr(cur, "parent", None)
    return False


def subtree_has_canvas(entity) -> bool:
    """True if ``entity`` or any descendant carries a UICanvasComponent."""
    if getattr(entity, "components", {}).get(UICanvasComponent) is not None:
        return True
    stack = list(getattr(entity, "children", ()))
    while stack:
        node = stack.pop()
        if getattr(node, "components", {}).get(UICanvasComponent) is not None:
            return True
        stack.extend(getattr(node, "children", ()))
    return False


def canvas_would_conflict(entity) -> bool:
    """True if adding a UICanvasComponent to ``entity`` would nest canvases.

    Canvases must form a forest: no canvas entity may sit under another
    canvas, and no entity above a canvas may itself become a canvas.
    """
    return has_canvas_ancestor(entity) or subtree_has_canvas(entity)


def resolve_ui_mode(entity) -> str:
    """Resolve the effective UI mode for an entity (default: screen)."""
    canvas = find_ui_canvas(entity)
    return canvas.mode if canvas is not None else UICanvasComponent.MODE_SCREEN


def resolve_pixels_per_unit(entity, default: float = 100.0) -> float:
    canvas = find_ui_canvas(entity)
    return canvas.pixels_per_unit if canvas is not None else default
