"""Rasterize UI widget entities into pygame Surfaces.

Used by Render3DSystem to draw world-space UI as textured quads, and by
UISystem for world-space picking bounds. Screen-space UI keeps using
RenderSystem.render_ui directly.
"""
from __future__ import annotations

import pygame

from core.components.transform3d import Transform3D
from core.components.ui import (
    ButtonComponent, TextInputComponent, SliderComponent,
    CheckBoxComponent, ImageRenderer, ProgressBarComponent, TextRenderer,
    UICanvasComponent, resolve_pixels_per_unit,
)
from core.math3d import Matrix4

_font_cache: dict[tuple, pygame.font.Font] = {}
_surface_cache: dict[tuple, pygame.Surface] = {}
_SURFACE_CACHE_MAX = 512


def _get_font(font_path, font_size: int) -> pygame.font.Font:
    key = (font_path, int(font_size))
    font = _font_cache.get(key)
    if font is None:
        font = pygame.font.Font(font_path, int(font_size))
        _font_cache[key] = font
    return font


def _get_text_surface(font_path, font_size: int, text: str, color) -> pygame.Surface:
    color_key = (int(color[0]), int(color[1]), int(color[2]))
    key = (font_path, int(font_size), str(text), color_key)
    cached = _surface_cache.get(key)
    if cached is not None:
        return cached
    if not pygame.font.get_init():
        pygame.font.init()
    font = _get_font(font_path, int(font_size))
    surf = font.render(str(text), True, color_key)
    _surface_cache[key] = surf
    if len(_surface_cache) > _SURFACE_CACHE_MAX:
        _surface_cache.pop(next(iter(_surface_cache)))
    return surf


def measure_ui_entity(entity) -> tuple[float, float]:
    """Return the pixel (width, height) a UI entity's widgets occupy."""
    comps = entity.components
    width = 0.0
    height = 0.0

    img = comps.get(ImageRenderer)
    if img is not None:
        width = max(width, float(img.width))
        height = max(height, float(img.height))
    btn = comps.get(ButtonComponent)
    if btn is not None:
        width = max(width, float(btn.width))
        height = max(height, float(btn.height))
    inp = comps.get(TextInputComponent)
    if inp is not None:
        width = max(width, float(inp.width))
        height = max(height, float(inp.height))
    slider = comps.get(SliderComponent)
    if slider is not None:
        width = max(width, float(slider.width))
        height = max(height, float(slider.height))
    pbar = comps.get(ProgressBarComponent)
    if pbar is not None:
        width = max(width, float(pbar.width))
        height = max(height, float(pbar.height))
    chk = comps.get(CheckBoxComponent)
    if chk is not None:
        width = max(width, float(chk.size))
        height = max(height, float(chk.size))
    txt = comps.get(TextRenderer)
    if txt is not None:
        try:
            surf = _get_text_surface(txt.font_path, txt.font_size, txt.text, txt.color)
            width = max(width, float(surf.get_width()))
            height = max(height, float(surf.get_height()))
        except Exception:
            width = max(width, len(str(txt.text)) * (txt.font_size * 0.6))
            height = max(height, float(txt.font_size))
    return width, height


def render_ui_entity_surface(entity) -> pygame.Surface | None:
    """Rasterize all UI widgets on *entity* into a transparent surface.

    The surface is cached on the entity (``_ui_raster``) and redrawn in place
    so its identity — and therefore GPU texture uploads — stays stable.
    Returns None when the entity has no measurable UI widgets.
    """
    w_px, h_px = measure_ui_entity(entity)
    if w_px <= 0 or h_px <= 0:
        return None
    w = max(1, int(w_px))
    h = max(1, int(h_px))

    cached = getattr(entity, "_ui_raster", None)
    if cached is not None and cached[1] == w and cached[2] == h:
        surf = cached[0]
        surf.fill((0, 0, 0, 0))
    else:
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        entity._ui_raster = (surf, w, h)

    comps = entity.components

    img = comps.get(ImageRenderer)
    if img is not None and img.image is not None:
        iw = max(1, int(img.width))
        ih = max(1, int(img.height))
        if (iw, ih) != img.image.get_size():
            scaled = pygame.transform.scale(img.image, (iw, ih))
        else:
            scaled = img.image
        surf.blit(scaled, (0, 0))

    btn = comps.get(ButtonComponent)
    if btn is not None:
        rect = pygame.Rect(0, 0, int(btn.width), int(btn.height))
        color = btn.normal_color
        if btn.is_pressed:
            color = btn.pressed_color
        elif btn.is_hovered:
            color = btn.hover_color
        pygame.draw.rect(surf, color, rect)
        if btn.text:
            font_size = 24
            text_surf = _get_text_surface(None, font_size, btn.text, btn.text_color)
            text_rect = text_surf.get_rect(center=rect.center)
            surf.blit(text_surf, text_rect)

    inp = comps.get(TextInputComponent)
    if inp is not None:
        rect = pygame.Rect(0, 0, int(inp.width), int(inp.height))
        pygame.draw.rect(surf, inp.bg_color, rect)
        pygame.draw.rect(surf, (0, 0, 0), rect, 1)
        text_str = inp.text
        color = inp.text_color
        if not text_str and inp.placeholder:
            text_str = inp.placeholder
            color = (150, 150, 150)
        text_surf = _get_text_surface(None, 24, text_str, color)
        surf.blit(text_surf, (5, (rect.height - text_surf.get_height()) // 2))
        if inp.is_focused and inp.cursor_visible:
            cx = 5 + text_surf.get_width() + 1
            pygame.draw.line(surf, inp.text_color, (cx, 4), (cx, rect.height - 4), 1)

    slider = comps.get(SliderComponent)
    if slider is not None:
        w = int(slider.width)
        h = int(slider.height)
        rect = pygame.Rect(0, 0, w, h)
        pygame.draw.rect(surf, slider.track_color, rect)
        val_range = slider.max_value - slider.min_value or 1.0
        pct = max(0.0, min(1.0, (slider.value - slider.min_value) / val_range))
        handle_w = 10
        handle_x = (pct * w) - (handle_w / 2)
        handle_rect = pygame.Rect(handle_x, -5, handle_w, h + 10)
        pygame.draw.rect(surf, slider.handle_color, handle_rect)

    pbar = comps.get(ProgressBarComponent)
    if pbar is not None:
        w = int(pbar.width)
        h = int(pbar.height)
        pygame.draw.rect(surf, pbar.bg_color, pygame.Rect(0, 0, w, h))
        val_range = pbar.max_value - pbar.min_value or 1.0
        pct = max(0.0, min(1.0, (pbar.value - pbar.min_value) / val_range))
        pygame.draw.rect(surf, pbar.fill_color, pygame.Rect(0, 0, int(w * pct), h))

    chk = comps.get(CheckBoxComponent)
    if chk is not None:
        size = int(chk.size)
        rect = pygame.Rect(0, 0, size, size)
        color = chk.checked_color if chk.checked else chk.unchecked_color
        pygame.draw.rect(surf, color, rect)
        pygame.draw.rect(surf, (0, 0, 0), rect, 1)
        if chk.checked:
            pygame.draw.rect(surf, (255, 255, 255), rect.inflate(-4, -4))

    txt = comps.get(TextRenderer)
    if txt is not None:
        text_surf = _get_text_surface(txt.font_path, txt.font_size, txt.text, txt.color)
        surf.blit(text_surf, (0, 0))

    return surf


def build_world_ui_quad(entity) -> tuple[Matrix4, float, float] | None:
    """Build the model matrix for a world-space UI quad.

    Returns ``(model_matrix, width_local, height_local)`` where the quad's
    local footprint spans ``[0, width_local] x [0, height_local]`` with the
    entity's Transform3D position as the top-left corner. Returns None when
    the entity is not world-space UI or has no measurable size.
    """
    tr = entity.get_component(Transform3D)
    if tr is None:
        return None
    w_px, h_px = measure_ui_entity(entity)
    if w_px <= 0 or h_px <= 0:
        return None
    ppu = resolve_pixels_per_unit(entity)
    # Model-space extents (entity-local units, before transform scale).
    wu = w_px / ppu
    hu = h_px / ppu
    inner = Matrix4.scaling(wu, hu, 1.0) * Matrix4.translation(0.5, 0.5, 0.0)
    return tr.world_matrix * inner, wu, hu
