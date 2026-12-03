"""World-space direction gizmos for 3D helper entities.

Draws editor-only wireframe figures so cameras and lights show where they
point and how wide their influence is:

- ``Camera3D``: perspective frustum pyramid (or ortho box) built from
  ``fov``/``ortho_size``, ``near``/``far`` and the viewport aspect.
- ``DirectionalLight3D``: arrow along ``Transform3D.forward``.
- ``PointLight3D``: three orthogonal rings marking the ``range`` sphere.
- ``SpotLight3D``: cone along ``forward`` with ``range`` depth and
  ``outer_angle`` half-angle, plus an inner ring at ``inner_angle``.

All geometry is generated in world space, projected with
``Matrix4.project_to_screen`` and drawn with ``pygame.draw.line`` — the same
approach used by ``Gizmo3D``.
"""
from __future__ import annotations

import math

import pygame

from core.components.camera3d import Camera3D
from core.components.light3d import (
    DirectionalLight3D,
    PointLight3D,
    SpotLight3D,
)
from core.components.transform3d import Transform3D
from core.math3d import Matrix4, Vector3

# Gizmo figures stay small: extents scale mildly with distance to the
# editor camera and are hard-capped so they never dominate the view.
_CAM_FAR_GIZMO_CAP = 12.0
_LIGHT_GIZMO_CAP = 15.0
_RING_SEGMENTS = 24
_CONE_SEGMENTS = 20

_COL_CAMERA = (120, 205, 255)
_COL_DIRECTIONAL = (255, 205, 80)
_COL_POINT = (255, 225, 120)
_COL_SPOT = (255, 160, 70)
_COL_INACTIVE = 0.45


def _dim(color: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return (
        int(color[0] * factor),
        int(color[1] * factor),
        int(color[2] * factor),
    )


class DirectionGizmos3D:
    """Draws camera frusta and light direction figures over the 3D viewport."""

    def __init__(self):
        # segments: (a: Vector3, b: Vector3, color)
        self._segments: list[tuple[Vector3, Vector3, tuple[int, int, int]]] = []

    # -- segment helpers ----------------------------------------------------

    def _seg(self, a: Vector3, b: Vector3, color: tuple[int, int, int]) -> None:
        self._segments.append((a, b, color))

    def _polyline(self, points: list[Vector3], color: tuple[int, int, int], closed: bool = True) -> None:
        count = len(points) if closed else len(points) - 1
        for i in range(count):
            self._seg(points[i], points[(i + 1) % len(points)], color)

    def _ring(
        self,
        center: Vector3,
        axis: Vector3,
        radius: float,
        color: tuple[int, int, int],
        segments: int = _RING_SEGMENTS,
    ) -> None:
        """Circle of *radius* around *axis* through *center*."""
        if radius <= 1e-4:
            return
        ref = Vector3.up() if abs(axis.y) < 0.95 else Vector3.right()
        u = axis.cross(ref).normalize()
        if u.sqr_magnitude() == 0.0:
            return
        v = axis.cross(u).normalize()
        pts = []
        for i in range(segments):
            ang = (2.0 * math.pi * i) / segments
            ca, sa = math.cos(ang) * radius, math.sin(ang) * radius
            pts.append(center + u * ca + v * sa)
        self._polyline(pts, color)

    @staticmethod
    def _extent(origin: Vector3, eye: Vector3, near: float = 2.0, far: float = 12.0) -> float:
        """World-space gizmo size: grows gently with distance, hard-capped."""
        dist = (origin - eye).magnitude()
        return max(near, min(far, dist * 0.22))

    # -- per-component geometry ----------------------------------------------

    def _camera_segments(self, cam: Camera3D, tr: Transform3D, aspect: float, eye: Vector3) -> None:
        color = _COL_CAMERA if cam.active else _dim(_COL_CAMERA, _COL_INACTIVE)
        origin = tr.world_position
        fwd = tr.forward
        up = tr.up
        right = tr.right
        if fwd.sqr_magnitude() == 0.0:
            fwd = Vector3.forward()
        if right.sqr_magnitude() == 0.0:
            right = Vector3.right()
        if up.sqr_magnitude() == 0.0:
            up = Vector3.up()

        self._seg(origin, origin + fwd * max(cam.near, 0.5), color)

        gizmo_far = min(cam.far, self._extent(origin, eye, 2.0, _CAM_FAR_GIZMO_CAP))

        if cam.projection == Camera3D.PROJECTION_ORTHOGRAPHIC:
            far_d = gizmo_far
            if far_d <= cam.near + 1e-3:
                far_d = cam.near + 0.5
            hw = cam.ortho_size * aspect
            hh = cam.ortho_size
            near_c = origin + fwd * cam.near
            far_c = origin + fwd * far_d
            near_pts = self._rect(near_c, right, up, hw, hh)
            far_pts = self._rect(far_c, right, up, hw, hh)
        else:
            far_d = gizmo_far
            if far_d <= cam.near * 2.0:
                far_d = cam.near * 2.0 + 0.25
            tan_half = math.tan(math.radians(min(179.0, max(1.0, cam.fov)) * 0.5))
            near_hh = cam.near * tan_half
            far_hh = far_d * tan_half
            near_c = origin + fwd * cam.near
            far_c = origin + fwd * far_d
            near_pts = self._rect(near_c, right, up, near_hh * aspect, near_hh)
            far_pts = self._rect(far_c, right, up, far_hh * aspect, far_hh)
            self._seg(origin + fwd * max(cam.near, 0.5), far_c, color)

        self._polyline(near_pts, color)
        self._polyline(far_pts, color)
        for a, b in zip(near_pts, far_pts):
            self._seg(a, b, color)

    @staticmethod
    def _rect(center: Vector3, right: Vector3, up: Vector3, half_w: float, half_h: float) -> list[Vector3]:
        return [
            center - right * half_w - up * half_h,
            center + right * half_w - up * half_h,
            center + right * half_w + up * half_h,
            center - right * half_w + up * half_h,
        ]

    def _directional_segments(self, light: DirectionalLight3D, tr: Transform3D, eye: Vector3) -> None:
        color = _COL_DIRECTIONAL if light.active else _dim(_COL_DIRECTIONAL, _COL_INACTIVE)
        origin = tr.world_position
        fwd = tr.forward
        if fwd.sqr_magnitude() == 0.0:
            fwd = Vector3.forward()
        fwd = fwd.normalize()

        dist = (origin - eye).magnitude()
        length = max(0.8, min(4.0, dist * 0.12))
        head = min(0.4 * length, 0.8)

        up_ref = Vector3.up() if abs(fwd.y) < 0.95 else Vector3.right()
        side = fwd.cross(up_ref).normalize()
        if side.sqr_magnitude() == 0.0:
            side = Vector3.right()

        tip = origin + fwd * length
        self._seg(origin, tip - fwd * head, color)
        # Arrowhead wings angled back from the tip.
        wing_dir = (fwd * math.cos(math.radians(28.0)) + side * math.sin(math.radians(28.0)))
        self._seg(tip, tip - wing_dir * head, color)
        wing_dir2 = (fwd * math.cos(math.radians(28.0)) - side * math.sin(math.radians(28.0)))
        self._seg(tip, tip - wing_dir2 * head, color)

    def _point_segments(self, light: PointLight3D, tr: Transform3D, eye: Vector3) -> None:
        color = _COL_POINT if light.active else _dim(_COL_POINT, _COL_INACTIVE)
        center = tr.world_position
        radius = min(light.range, self._extent(center, eye, 1.5, _LIGHT_GIZMO_CAP))
        # Three orthogonal rings read as a sphere from any angle.
        axes = (tr.right, tr.up, tr.forward)
        fallback = (Vector3.right(), Vector3.up(), Vector3.forward())
        for i, axis in enumerate(axes):
            if axis.sqr_magnitude() == 0.0:
                axis = fallback[i]
            self._ring(center, axis.normalize(), radius, color)

    def _spot_segments(self, light: SpotLight3D, tr: Transform3D, eye: Vector3) -> None:
        color = _COL_SPOT if light.active else _dim(_COL_SPOT, _COL_INACTIVE)
        origin = tr.world_position
        fwd = tr.forward
        if fwd.sqr_magnitude() == 0.0:
            fwd = Vector3.forward()
        fwd = fwd.normalize()
        length = min(light.range, self._extent(origin, eye, 2.5, _LIGHT_GIZMO_CAP))
        end_center = origin + fwd * length

        outer = min(89.5, max(0.5, float(light.outer_angle)))
        inner = min(outer - 0.1, max(0.2, float(light.inner_angle)))
        r_outer = math.tan(math.radians(outer)) * length
        r_inner = math.tan(math.radians(inner)) * length

        # Cone surface: apex -> outer ring, plus the outer rim.
        ref = Vector3.up() if abs(fwd.y) < 0.95 else Vector3.right()
        u = fwd.cross(ref).normalize()
        if u.sqr_magnitude() == 0.0:
            u = Vector3.right()
        v = fwd.cross(u).normalize()

        outer_pts = []
        for i in range(_CONE_SEGMENTS):
            ang = (2.0 * math.pi * i) / _CONE_SEGMENTS
            outer_pts.append(end_center + u * (math.cos(ang) * r_outer) + v * (math.sin(ang) * r_outer))
        for p in outer_pts:
            self._seg(origin, p, color)
        self._polyline(outer_pts, color)

        # Inner falloff boundary: a smaller ring at the same depth.
        inner_pts = []
        for i in range(_RING_SEGMENTS):
            ang = (2.0 * math.pi * i) / _RING_SEGMENTS
            inner_pts.append(end_center + u * (math.cos(ang) * r_inner) + v * (math.sin(ang) * r_inner))
        self._polyline(inner_pts, color)

    # -- public API -----------------------------------------------------------

    def collect(self, entities, eye: Vector3, aspect: float) -> None:
        """Build all gizmo segments for the given entity list."""
        self._segments.clear()
        for entity in entities:
            if entity is None or not entity.is_visible():
                continue
            tr = entity.get_component(Transform3D)
            if tr is None:
                continue
            cam = entity.get_component(Camera3D)
            if cam is not None:
                self._camera_segments(cam, tr, aspect, eye)
                continue
            dl = entity.get_component(DirectionalLight3D)
            if dl is not None:
                self._directional_segments(dl, tr, eye)
                continue
            pl = entity.get_component(PointLight3D)
            if pl is not None:
                self._point_segments(pl, tr, eye)
                continue
            sl = entity.get_component(SpotLight3D)
            if sl is not None:
                self._spot_segments(sl, tr, eye)

    def render(
        self,
        surface: pygame.Surface,
        entities,
        view: Matrix4,
        proj: Matrix4,
        width: int,
        height: int,
        eye: Vector3,
    ) -> None:
        aspect = width / max(1, height)
        self.collect(entities, eye, aspect)
        if not self._segments:
            return
        width = max(1, int(width))
        height = max(1, int(height))
        drawn = False
        for a, b, color in self._segments:
            pa = Matrix4.project_to_screen(a, view, proj, width, height)
            pb = Matrix4.project_to_screen(b, view, proj, width, height)
            if pa is None or pb is None:
                continue
            pygame.draw.line(
                surface, color,
                (int(pa[0]), int(pa[1])), (int(pb[0]), int(pb[1])), 1,
            )
            drawn = True
        return drawn
