"""3D viewport manipulation gizmo (Translate, Rotate, Scale) for Transform3D targets."""
from __future__ import annotations

import math
import pygame

from core.components.transform3d import Transform3D
from core.math3d import Matrix4, Vector3


def _dist_point_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    seg_len_sq = vx * vx + vy * vy
    if seg_len_sq <= 1e-6:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / seg_len_sq))
    cx = ax + t * vx
    cy = ay + t * vy
    return math.hypot(px - cx, py - cy)


class Gizmo3D:
    """Interactive 3D axis gizmo projected over the viewport surface."""

    MODE_TRANSLATE = 0
    MODE_ROTATE = 1
    MODE_SCALE = 2

    AXIS_NONE = 0
    AXIS_X = 1
    AXIS_Y = 2
    AXIS_Z = 3
    AXIS_ALL = 4

    def __init__(self):
        self.mode = self.MODE_TRANSLATE
        self.active_axis = self.AXIS_NONE
        self.hover_axis = self.AXIS_NONE
        self.targets: list[Transform3D] = []
        self.last_mouse_pos: tuple[float, float] | None = None

        self.col_x = (225, 65, 65)
        self.col_y = (65, 215, 75)
        self.col_z = (70, 130, 245)
        self.col_hover = (255, 235, 60)
        self.col_active = (255, 255, 255)

        self._drag_origin: Vector3 | None = None
        self._drag_axis_vec: Vector3 | None = None
        self._drag_start_t: float = 0.0
        self._drag_start_hit: Vector3 | None = None
        self._drag_start_positions: list[Vector3] = []
        self._drag_cam_forward: Vector3 = Vector3.forward()

    def set_targets(self, entities) -> None:
        self.targets = []
        if not entities:
            return
        if not isinstance(entities, list):
            entities = [entities]
        for ent in entities:
            tr = ent.get_component(Transform3D) if ent is not None else None
            if tr is not None:
                self.targets.append(tr)

    def set_mode(self, mode: int) -> None:
        self.mode = int(mode)

    def get_center(self) -> Vector3:
        if not self.targets:
            return Vector3.zero()
        acc = Vector3.zero()
        for t in self.targets:
            acc += t.world_position
        return acc / float(len(self.targets))

    @staticmethod
    def _world_scale(center: Vector3, camera_pos: Vector3) -> float:
        dist = (center - camera_pos).magnitude()
        return max(0.35, dist * 0.18)

    @staticmethod
    def _axis_vector(axis: int) -> Vector3:
        if axis == Gizmo3D.AXIS_X:
            return Vector3.right()
        if axis == Gizmo3D.AXIS_Y:
            return Vector3.up()
        if axis == Gizmo3D.AXIS_Z:
            return Vector3.back()
        return Vector3.zero()

    def _axis_color(self, axis: int) -> tuple[int, int, int]:
        if self.active_axis == axis:
            return self.col_active
        if self.hover_axis == axis:
            return self.col_hover
        if axis == self.AXIS_X:
            return self.col_x
        if axis == self.AXIS_Y:
            return self.col_y
        if axis == self.AXIS_Z:
            return self.col_z
        return (210, 210, 210)

    def _ring_points_screen(
        self,
        center: Vector3,
        radius: float,
        axis: int,
        view: Matrix4,
        proj: Matrix4,
        width: int,
        height: int,
        segments: int = 28,
    ) -> list[tuple[float, float]]:
        pts: list[tuple[float, float]] = []
        for i in range(segments + 1):
            ang = (2.0 * math.pi * i) / segments
            ca, sa = math.cos(ang) * radius, math.sin(ang) * radius
            if axis == self.AXIS_X:
                wp = Vector3(center.x, center.y + ca, center.z + sa)
            elif axis == self.AXIS_Y:
                wp = Vector3(center.x + ca, center.y, center.z + sa)
            else:
                wp = Vector3(center.x + ca, center.y + sa, center.z)
            sp = Matrix4.project_to_screen(wp, view, proj, width, height)
            if sp is not None:
                pts.append((sp[0], sp[1]))
        return pts

    def render(
        self,
        surface: pygame.Surface,
        view: Matrix4,
        proj: Matrix4,
        width: int,
        height: int,
        camera_pos: Vector3,
    ) -> None:
        if not self.targets:
            return
        center = self.get_center()
        c_proj = Matrix4.project_to_screen(center, view, proj, width, height)
        if c_proj is None:
            return
        cx, cy, _ = c_proj
        world_len = self._world_scale(center, camera_pos)

        if self.mode == self.MODE_ROTATE:
            for axis in (self.AXIS_X, self.AXIS_Y, self.AXIS_Z):
                pts = self._ring_points_screen(
                    center, world_len * 0.9, axis, view, proj, width, height
                )
                if len(pts) >= 2:
                    pygame.draw.lines(
                        surface,
                        self._axis_color(axis),
                        False,
                        [(int(x), int(y)) for x, y in pts],
                        3,
                    )
            return

        for axis in (self.AXIS_X, self.AXIS_Y, self.AXIS_Z):
            vec = self._axis_vector(axis)
            tip_world = center + vec * world_len
            tip_proj = Matrix4.project_to_screen(tip_world, view, proj, width, height)
            if tip_proj is None:
                continue
            tx, ty, _ = tip_proj
            col = self._axis_color(axis)
            pygame.draw.line(surface, col, (int(cx), int(cy)), (int(tx), int(ty)), 3)

            if self.mode == self.MODE_TRANSLATE:
                dx, dy = tx - cx, ty - cy
                seg_len = math.hypot(dx, dy)
                if seg_len > 1e-3:
                    ux, uy = dx / seg_len, dy / seg_len
                    px, py = -uy, ux
                    arrow_len = 11.0
                    arrow_w = 5.0
                    p_tip = (int(tx + ux * 4.0), int(ty + uy * 4.0))
                    p_left = (int(tx - ux * arrow_len + px * arrow_w), int(ty - uy * arrow_len + py * arrow_w))
                    p_right = (int(tx - ux * arrow_len - px * arrow_w), int(ty - uy * arrow_len - py * arrow_w))
                    pygame.draw.polygon(surface, col, [p_tip, p_left, p_right])
            elif self.mode == self.MODE_SCALE:
                pygame.draw.rect(surface, col, pygame.Rect(int(tx - 5), int(ty - 5), 10, 10))

        c_col = self._axis_color(self.AXIS_ALL)
        pygame.draw.rect(surface, c_col, pygame.Rect(int(cx - 5), int(cy - 5), 10, 10))

    def update_hover(
        self,
        mouse_pos: tuple[float, float],
        view: Matrix4,
        proj: Matrix4,
        width: int,
        height: int,
        camera_pos: Vector3,
    ) -> int:
        if not self.targets or self.active_axis != self.AXIS_NONE:
            return self.hover_axis

        self.hover_axis = self.AXIS_NONE
        mx, my = mouse_pos
        center = self.get_center()
        c_proj = Matrix4.project_to_screen(center, view, proj, width, height)
        if c_proj is None:
            return self.AXIS_NONE
        cx, cy, _ = c_proj
        world_len = self._world_scale(center, camera_pos)

        if self.mode == self.MODE_ROTATE:
            best_axis = self.AXIS_NONE
            best_dist = 11.0
            for axis in (self.AXIS_X, self.AXIS_Y, self.AXIS_Z):
                pts = self._ring_points_screen(
                    center, world_len * 0.9, axis, view, proj, width, height
                )
                for i in range(len(pts) - 1):
                    d = _dist_point_to_segment(
                        mx, my, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]
                    )
                    if d < best_dist:
                        best_dist = d
                        best_axis = axis
            self.hover_axis = best_axis
            return self.hover_axis

        if math.hypot(mx - cx, my - cy) <= 9.0:
            self.hover_axis = self.AXIS_ALL
            return self.hover_axis

        best_axis = self.AXIS_NONE
        best_dist = 11.0
        for axis in (self.AXIS_X, self.AXIS_Y, self.AXIS_Z):
            tip = center + self._axis_vector(axis) * world_len
            tip_proj = Matrix4.project_to_screen(tip, view, proj, width, height)
            if tip_proj is None:
                continue
            d = _dist_point_to_segment(mx, my, cx, cy, tip_proj[0], tip_proj[1])
            if d < best_dist:
                best_dist = d
                best_axis = axis
        self.hover_axis = best_axis
        return self.hover_axis

    def handle_event(
        self,
        event_type: str,
        mouse_pos: tuple[float, float],
        view: Matrix4,
        proj: Matrix4,
        width: int,
        height: int,
        camera_pos: Vector3,
    ) -> bool:
        if not self.targets:
            return False

        if event_type == "MOUSEBUTTONDOWN":
            self.update_hover(mouse_pos, view, proj, width, height, camera_pos)
            if self.hover_axis == self.AXIS_NONE:
                return False
            self.active_axis = self.hover_axis
            self.last_mouse_pos = mouse_pos
            center = self.get_center()
            self._drag_origin = center
            self._drag_start_positions = [t.position for t in self.targets]
            cam_fwd = (center - camera_pos).normalize()
            self._drag_cam_forward = cam_fwd if cam_fwd.sqr_magnitude() > 0 else Vector3.forward()
            ray = Matrix4.screen_to_ray(mouse_pos[0], mouse_pos[1], width, height, view, proj)

            if self.active_axis == self.AXIS_ALL:
                t_hit = ray.intersect_plane(center, self._drag_cam_forward)
                self._drag_start_hit = ray.point_at(t_hit) if t_hit is not None else center.copy()
                self._drag_axis_vec = None
            else:
                axis_vec = self._axis_vector(self.active_axis)
                self._drag_axis_vec = axis_vec
                res = ray.closest_point_on_line(center, axis_vec)
                self._drag_start_t = res[1] if res is not None else 0.0
            return True

        if event_type == "MOUSEBUTTONUP":
            if self.active_axis != self.AXIS_NONE:
                self.active_axis = self.AXIS_NONE
                self.last_mouse_pos = None
                self._drag_origin = None
                self._drag_start_positions = []
                return True
            return False

        if event_type == "MOUSEMOTION":
            if self.active_axis == self.AXIS_NONE:
                self.update_hover(mouse_pos, view, proj, width, height, camera_pos)
                return False

            if self.last_mouse_pos is None:
                self.last_mouse_pos = mouse_pos
                return True

            mx, my = mouse_pos
            lx, ly = self.last_mouse_pos
            dx_px = mx - lx
            dy_px = my - ly

            if self.mode == self.MODE_TRANSLATE and self._drag_origin is not None:
                ray = Matrix4.screen_to_ray(mx, my, width, height, view, proj)
                if self.active_axis == self.AXIS_ALL and self._drag_start_hit is not None:
                    t_hit = ray.intersect_plane(self._drag_origin, self._drag_cam_forward)
                    if t_hit is not None:
                        delta = ray.point_at(t_hit) - self._drag_start_hit
                        for t, start_p in zip(self.targets, self._drag_start_positions):
                            t.position = start_p + delta
                elif self._drag_axis_vec is not None:
                    res = ray.closest_point_on_line(self._drag_origin, self._drag_axis_vec)
                    if res is not None:
                        delta = self._drag_axis_vec * (res[1] - self._drag_start_t)
                        for t, start_p in zip(self.targets, self._drag_start_positions):
                            t.position = start_p + delta

            elif self.mode == self.MODE_ROTATE:
                angle_delta = (dx_px - dy_px) * 0.65
                if angle_delta != 0.0:
                    for t in self.targets:
                        if self.active_axis == self.AXIS_X:
                            t.rotate(pitch_deg=angle_delta, space="world")
                        elif self.active_axis == self.AXIS_Y:
                            t.rotate(yaw_deg=angle_delta, space="world")
                        elif self.active_axis == self.AXIS_Z:
                            t.rotate(roll_deg=angle_delta, space="world")

            elif self.mode == self.MODE_SCALE:
                center = self.get_center()
                if self.active_axis == self.AXIS_ALL:
                    ds = (dx_px - dy_px) * 0.01
                    for t in self.targets:
                        t.scale_x = max(0.01, t.scale_x + ds)
                        t.scale_y = max(0.01, t.scale_y + ds)
                        t.scale_z = max(0.01, t.scale_z + ds)
                else:
                    axis_vec = self._axis_vector(self.active_axis)
                    c_proj = Matrix4.project_to_screen(center, view, proj, width, height)
                    tip_proj = Matrix4.project_to_screen(center + axis_vec, view, proj, width, height)
                    if c_proj is not None and tip_proj is not None:
                        ax_x = tip_proj[0] - c_proj[0]
                        ax_y = tip_proj[1] - c_proj[1]
                        norm = math.hypot(ax_x, ax_y)
                        if norm > 1e-4:
                            ds = ((dx_px * ax_x + dy_px * ax_y) / norm) * 0.01
                        else:
                            ds = dx_px * 0.01
                    else:
                        ds = dx_px * 0.01
                    for t in self.targets:
                        if self.active_axis == self.AXIS_X:
                            t.scale_x = max(0.01, t.scale_x + ds)
                        elif self.active_axis == self.AXIS_Y:
                            t.scale_y = max(0.01, t.scale_y + ds)
                        elif self.active_axis == self.AXIS_Z:
                            t.scale_z = max(0.01, t.scale_z + ds)

            self.last_mouse_pos = mouse_pos
            return True

        return False
