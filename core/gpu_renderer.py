"""SDL2 hardware-accelerated GPU renderer and presentation backend via pygame-ce."""
from __future__ import annotations

from collections import OrderedDict
import os
import weakref
import pygame

try:
    from pygame._sdl2 import video as _sdl2_video
except Exception:  # pragma: no cover - optional in non-CE builds
    _sdl2_video = None

from core.logger import get_logger

_gpu_logger = get_logger("gpu_renderer")


class GPURenderer:
    """Wraps pygame-ce SDL2 Window, Renderer, and LRU GPU Texture cache."""

    def __init__(
        self,
        window,
        renderer,
        smooth: bool = True,
        max_textures: int = 512,
    ):
        self.window = window
        self.renderer = renderer
        self.smooth = bool(smooth)
        self.max_textures = max(1, int(max_textures))
        self._frame_texture = None
        self._frame_size: tuple[int, int] = (0, 0)
        self._frame_smooth: bool | None = None
        self._texture_cache: OrderedDict[tuple, object] = OrderedDict()
        self._texture_keys_by_ref: dict = {}
        self._tracked_surf_refs: set = set()

    @staticmethod
    def is_available() -> bool:
        """Return True if pygame._sdl2.video hardware Window/Renderer/Texture APIs exist."""
        return (
            _sdl2_video is not None
            and hasattr(_sdl2_video, "Window")
            and hasattr(_sdl2_video, "Renderer")
            and hasattr(_sdl2_video, "Texture")
        )

    @classmethod
    def _apply_scale_quality_hint(cls, smooth: bool) -> None:
        os.environ["SDL_RENDER_SCALE_QUALITY"] = "1" if smooth else "0"

    @classmethod
    def create(
        cls,
        width: int,
        height: int,
        title: str = "AxisPy Engine - Player",
        resizable: bool = True,
        fullscreen: bool = False,
        smooth: bool = True,
        icon_surface: pygame.Surface | None = None,
        hidden: bool = False,
    ) -> "GPURenderer":
        if not cls.is_available():
            raise RuntimeError("pygame._sdl2.video is not available")
        pygame.init()
        cls._apply_scale_quality_hint(smooth)

        window = _sdl2_video.Window(
            title=str(title),
            size=(max(1, int(width)), max(1, int(height))),
            resizable=bool(resizable),
            fullscreen_desktop=bool(fullscreen),
            hidden=bool(hidden),
        )
        if icon_surface is not None:
            try:
                window.set_icon(icon_surface)
            except Exception as e:
                _gpu_logger.warning("Failed to set SDL2 window icon", error=str(e))
        renderer = _sdl2_video.Renderer(window)
        return cls(window=window, renderer=renderer, smooth=smooth)

    @property
    def window_size(self) -> tuple[int, int]:
        if self.window is None:
            return (0, 0)
        size = self.window.size
        return (max(1, int(size[0])), max(1, int(size[1])))

    def set_scale_quality(self, smooth: bool) -> None:
        smooth = bool(smooth)
        if smooth != self.smooth:
            self.smooth = smooth
            self._apply_scale_quality_hint(smooth)
            self._frame_texture = None
            self._frame_smooth = None
            self.clear_textures()

    def _evict_surface_ref(self, surf_ref) -> None:
        self._tracked_surf_refs.discard(surf_ref)
        keys = self._texture_keys_by_ref.pop(surf_ref, None)
        if keys:
            for key in keys:
                self._texture_cache.pop(key, None)

    def get_texture(self, surface: pygame.Surface):
        """Return a cached GPU Texture for *surface*, uploading it once if missing."""
        if self.renderer is None or surface is None:
            return None
        w, h = surface.get_size()
        if w <= 0 or h <= 0:
            return None
        # Key by weakref (not id()): a recycled id() must never alias a live
        # surface's cached texture.
        surf_ref = weakref.ref(surface)
        key = (surf_ref, w, h)
        tex = self._texture_cache.get(key)
        if tex is not None:
            self._texture_cache.move_to_end(key)
            return tex

        self._apply_scale_quality_hint(self.smooth)
        tex = _sdl2_video.Texture.from_surface(self.renderer, surface)
        self._texture_cache[key] = tex
        self._texture_keys_by_ref.setdefault(surf_ref, set()).add(key)

        if surf_ref not in self._tracked_surf_refs:
            self._tracked_surf_refs.add(surf_ref)
            try:
                weakref.finalize(surface, self._evict_surface_ref, surf_ref)
            except TypeError:
                pass

        while len(self._texture_cache) > self.max_textures:
            old_key, _ = self._texture_cache.popitem(last=False)
            old_ref = old_key[0]
            key_set = self._texture_keys_by_ref.get(old_ref)
            if key_set is not None:
                key_set.discard(old_key)
                if not key_set:
                    del self._texture_keys_by_ref[old_ref]
        return tex

    def begin_frame(self, clear_color: tuple[int, int, int, int] = (0, 0, 0, 255)) -> None:
        if self.renderer is None:
            return
        if len(clear_color) == 3:
            clear_color = (clear_color[0], clear_color[1], clear_color[2], 255)
        self.renderer.draw_color = clear_color
        self.renderer.clear()

    def end_frame(self) -> None:
        if self.renderer is not None:
            self.renderer.present()

    def _set_draw_color_and_blend(self, color: tuple[int, ...]) -> None:
        r = int(color[0])
        g = int(color[1])
        b = int(color[2])
        a = int(color[3]) if len(color) >= 4 else 255
        if a < 255:
            self.renderer.draw_blend_mode = pygame.BLENDMODE_BLEND
        else:
            self.renderer.draw_blend_mode = pygame.BLENDMODE_NONE
        self.renderer.draw_color = (r, g, b, a)

    def fill_rect(self, rect: pygame.Rect | tuple[float, float, float, float], color: tuple[int, ...]) -> None:
        if self.renderer is None:
            return
        self._set_draw_color_and_blend(color)
        self.renderer.fill_rect(rect)

    def draw_rect(self, rect: pygame.Rect | tuple[float, float, float, float], color: tuple[int, ...]) -> None:
        if self.renderer is None:
            return
        self._set_draw_color_and_blend(color)
        self.renderer.draw_rect(rect)

    def draw_sprite(
        self,
        surface: pygame.Surface,
        dest_rect: pygame.Rect | tuple[float, float, float, float],
        srcrect: pygame.Rect | tuple[int, int, int, int] | None = None,
        angle: float = 0.0,
        origin: tuple[float, float] | None = None,
        flip_x: bool = False,
        flip_y: bool = False,
        alpha: int = 255,
        color: tuple[int, int, int] | None = None,
        blend_mode: int | None = None,
    ) -> bool:
        """Render *surface* as a hardware-accelerated textured quad."""
        tex = self.get_texture(surface)
        if tex is None:
            return False
        tex.alpha = max(0, min(255, int(alpha)))
        if color is not None and len(color) >= 3:
            tex.color = (int(color[0]), int(color[1]), int(color[2]))
        else:
            tex.color = (255, 255, 255)
        prev_blend = None
        if blend_mode is not None:
            prev_blend = tex.blend_mode
            tex.blend_mode = blend_mode
        tex.draw(
            srcrect=srcrect,
            dstrect=dest_rect,
            angle=float(angle),
            origin=origin,
            flip_x=bool(flip_x),
            flip_y=bool(flip_y),
        )
        if prev_blend is not None and prev_blend != blend_mode:
            tex.blend_mode = prev_blend
        return True

    def present_surface(
        self,
        surface: pygame.Surface,
        dst_rect: pygame.Rect,
        clear_color: tuple[int, int, int, int] = (0, 0, 0, 255),
        smooth: bool | None = None,
    ) -> None:
        """Upload *surface* to a streaming GPU Texture and present scaled to *dst_rect*."""
        if self.renderer is None or surface is None:
            return
        if smooth is not None and bool(smooth) != self.smooth:
            self.set_scale_quality(bool(smooth))

        surf_size = surface.get_size()
        if surf_size[0] <= 0 or surf_size[1] <= 0:
            return
        if dst_rect.width <= 0 or dst_rect.height <= 0:
            return

        if (
            self._frame_texture is None
            or self._frame_size != surf_size
            or self._frame_smooth != self.smooth
        ):
            self._apply_scale_quality_hint(self.smooth)
            self._frame_texture = _sdl2_video.Texture(
                self.renderer, surf_size, streaming=True
            )
            self._frame_size = surf_size
            self._frame_smooth = self.smooth

        self._frame_texture.update(surface)
        self.begin_frame(clear_color)
        self._frame_texture.draw(dstrect=dst_rect)
        self.end_frame()

    def clear_textures(self) -> None:
        self._texture_cache.clear()
        self._texture_keys_by_ref.clear()
        self._tracked_surf_refs.clear()

    def close(self) -> None:
        self.clear_textures()
        self._frame_texture = None
        self._frame_size = (0, 0)
        self.renderer = None
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                pass
            self.window = None
