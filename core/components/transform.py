from __future__ import annotations
import math
from core.ecs import Component
from core.vector import Vector2


def _coerce_pivot2(value) -> Vector2:
    if isinstance(value, Vector2):
        return Vector2(value.x, value.y)
    if hasattr(value, "__len__") and len(value) == 2:
        return Vector2(float(value[0]), float(value[1]))
    raise ValueError(f"Expected Vector2 or 2-tuple for pivot, got {value!r}")


class Transform(Component):
    """2D world-space transform with lazy affine child propagation."""

    _pending_count: int = 0

    def __init__(self, x=0.0, y=0.0, rotation=0.0, scale_x=1.0, scale_y=1.0, pivot=None):
        self._position = Vector2(x, y)
        self._scale = Vector2(scale_x, scale_y)
        self._rotation = rotation
        self.entity = None
        self._pending_prop = False
        self._pa = 1.0
        self._pb = 0.0
        self._ptx = 0.0
        self._pc = 0.0
        self._pd = 1.0
        self._pty = 0.0
        self._p_drot = 0.0
        self._p_srx = 1.0
        self._p_sry = 1.0
        self._pivot = Vector2(0.5, 0.5) if pivot is None else _coerce_pivot2(pivot)

    def _sync_from_ancestors(self) -> None:
        if Transform._pending_count == 0:
            return
        ent = self.entity
        if ent is None or ent.parent is None:
            return
        dirty_top = None
        cur = ent.parent
        depth = 0
        while cur is not None:
            tr = cur.get_component(Transform)
            if tr is None:
                break
            if tr._pending_prop:
                dirty_top = depth
            cur = cur.parent
            depth += 1
        if dirty_top is None:
            return
        chain = []
        cur = ent.parent
        for _ in range(dirty_top + 1):
            chain.append(cur.get_component(Transform))
            cur = cur.parent
        for tr in reversed(chain):
            tr._flush_children()

    def _merge_pending(
        self,
        sa: float,
        sb: float,
        stx: float,
        sc: float,
        sd: float,
        sty: float,
        d_rot: float,
        srx: float,
        sry: float,
    ) -> None:
        if not self._pending_prop:
            self._pending_prop = True
            Transform._pending_count += 1
            self._pa = sa
            self._pb = sb
            self._ptx = stx
            self._pc = sc
            self._pd = sd
            self._pty = sty
            self._p_drot = d_rot
            self._p_srx = srx
            self._p_sry = sry
        else:
            pa, pb, ptx = self._pa, self._pb, self._ptx
            pc, pd, pty = self._pc, self._pd, self._pty
            self._pa = sa * pa + sb * pc
            self._pb = sa * pb + sb * pd
            self._ptx = sa * ptx + sb * pty + stx
            self._pc = sc * pa + sd * pc
            self._pd = sc * pb + sd * pd
            self._pty = sc * ptx + sd * pty + sty
            self._p_drot += d_rot
            self._p_srx *= srx
            self._p_sry *= sry

    def _flush_children(self) -> None:
        if not self._pending_prop:
            return
        pa, pb, ptx = self._pa, self._pb, self._ptx
        pc, pd, pty = self._pc, self._pd, self._pty
        p_drot = self._p_drot
        p_srx = self._p_srx
        p_sry = self._p_sry

        self._pending_prop = False
        Transform._pending_count = max(0, Transform._pending_count - 1)
        self._pa = 1.0
        self._pb = 0.0
        self._ptx = 0.0
        self._pc = 0.0
        self._pd = 1.0
        self._pty = 0.0
        self._p_drot = 0.0
        self._p_srx = 1.0
        self._p_sry = 1.0

        ent = self.entity
        if ent is None or not getattr(ent, "children", None):
            return
        for child in ent.children:
            ct = child.get_component(Transform)
            if ct is None:
                continue
            ox = ct._position.x
            oy = ct._position.y
            ct._position.x = pa * ox + pb * oy + ptx
            ct._position.y = pc * ox + pd * oy + pty
            if p_drot != 0:
                ct._rotation = (ct._rotation + p_drot) % 360
            if p_srx != 1.0:
                ct._scale.x *= p_srx
            if p_sry != 1.0:
                ct._scale.y *= p_sry
            if ct.entity is not None and getattr(ct.entity, "children", None):
                ct._merge_pending(
                    pa, pb, ptx, pc, pd, pty, p_drot, p_srx, p_sry
                )

    def flush(self, recursive: bool = True) -> None:
        """Apply any pending ancestor and child transform updates immediately."""
        self._sync_from_ancestors()
        if self._pending_prop:
            self._flush_children()
        if recursive and self.entity and getattr(self.entity, "children", None):
            for child in self.entity.children:
                ct = child.get_component(Transform)
                if ct is not None:
                    ct.flush(recursive=True)

    def on_destroy(self) -> None:
        self.flush(recursive=False)

    @property
    def x(self):
        if Transform._pending_count:
            self._sync_from_ancestors()
        return self._position.x

    @x.setter
    def x(self, value):
        if Transform._pending_count:
            self._sync_from_ancestors()
        dx = value - self._position.x
        old_x = self._position.x
        self._position.x = value
        self._propagate(dx, 0, 0, 1.0, 1.0, old_x, self._position.y)

    @property
    def y(self):
        if Transform._pending_count:
            self._sync_from_ancestors()
        return self._position.y

    @y.setter
    def y(self, value):
        if Transform._pending_count:
            self._sync_from_ancestors()
        dy = value - self._position.y
        old_y = self._position.y
        self._position.y = value
        self._propagate(0, dy, 0, 1.0, 1.0, self._position.x, old_y)

    @property
    def rotation(self):
        if Transform._pending_count:
            self._sync_from_ancestors()
        return self._rotation

    @rotation.setter
    def rotation(self, value):
        if Transform._pending_count:
            self._sync_from_ancestors()
        d_rot = value - self._rotation
        self._rotation = value % 360
        self._propagate(0, 0, d_rot, 1.0, 1.0, self._position.x, self._position.y)

    @property
    def scale_x(self):
        if Transform._pending_count:
            self._sync_from_ancestors()
        return self._scale.x

    @scale_x.setter
    def scale_x(self, value):
        if Transform._pending_count:
            self._sync_from_ancestors()
        old_scale = self._scale.x
        self._scale.x = value
        ratio = value / old_scale if old_scale != 0 else 1.0
        self._propagate(0, 0, 0, ratio, 1.0, self._position.x, self._position.y)

    @property
    def scale_y(self):
        if Transform._pending_count:
            self._sync_from_ancestors()
        return self._scale.y

    @scale_y.setter
    def scale_y(self, value):
        if Transform._pending_count:
            self._sync_from_ancestors()
        old_scale = self._scale.y
        self._scale.y = value
        ratio = value / old_scale if old_scale != 0 else 1.0
        self._propagate(0, 0, 0, 1.0, ratio, self._position.x, self._position.y)

    @property
    def position(self):
        if Transform._pending_count:
            self._sync_from_ancestors()
        return self._position

    @position.setter
    def position(self, value):
        if Transform._pending_count:
            self._sync_from_ancestors()
        if isinstance(value, Vector2):
            new_x, new_y = value.x, value.y
        else:
            new_x, new_y = value[0], value[1]
        dx = new_x - self._position.x
        dy = new_y - self._position.y
        old_x, old_y = self._position.x, self._position.y
        self._position.x = new_x
        self._position.y = new_y
        self._propagate(dx, dy, 0, 1.0, 1.0, old_x, old_y)

    @property
    def scale_vec(self):
        if Transform._pending_count:
            self._sync_from_ancestors()
        return self._scale

    @scale_vec.setter
    def scale_vec(self, value):
        if Transform._pending_count:
            self._sync_from_ancestors()
        if isinstance(value, Vector2):
            new_sx, new_sy = value.x, value.y
        else:
            new_sx, new_sy = value[0], value[1]
        old_sx, old_sy = self._scale.x, self._scale.y
        self._scale.x = new_sx
        self._scale.y = new_sy
        ratio_x = new_sx / old_sx if old_sx != 0 else 1.0
        ratio_y = new_sy / old_sy if old_sy != 0 else 1.0
        self._propagate(0, 0, 0, ratio_x, ratio_y, self._position.x, self._position.y)

    # -- Pivot ----------------------------------------------------------------
    # The pivot is the point of the entity's local bounds that is placed at
    # ``position``. Rotations, scales and translations are centered on the
    # pivot, i.e. on ``position`` itself. Default (0.5, 0.5) is the center.

    @property
    def pivot(self) -> Vector2:
        return self._pivot.copy()

    @pivot.setter
    def pivot(self, value) -> None:
        self._pivot = _coerce_pivot2(value)

    def translate(self, dx: float, dy: float):
        if Transform._pending_count:
            self._sync_from_ancestors()
        old_x, old_y = self._position.x, self._position.y
        self._position.x += dx
        self._position.y += dy
        self._propagate(dx, dy, 0, 1.0, 1.0, old_x, old_y)

    def translate_vec(self, vec: Vector2):
        if Transform._pending_count:
            self._sync_from_ancestors()
        old_x, old_y = self._position.x, self._position.y
        self._position.x += vec.x
        self._position.y += vec.y
        self._propagate(vec.x, vec.y, 0, 1.0, 1.0, old_x, old_y)

    def rotate(self, d_rot: float):
        self.rotation += d_rot

    def scale(self, ds_x: float, ds_y: float):
        if Transform._pending_count:
            self._sync_from_ancestors()
        old_sx, old_sy = self._scale.x, self._scale.y
        self._scale.x += ds_x
        self._scale.y += ds_y
        ratio_x = self._scale.x / old_sx if old_sx != 0 else 1.0
        ratio_y = self._scale.y / old_sy if old_sy != 0 else 1.0
        self._propagate(0, 0, 0, ratio_x, ratio_y, self._position.x, self._position.y)

    def scale_by_vec(self, vec: Vector2):
        if Transform._pending_count:
            self._sync_from_ancestors()
        old_sx, old_sy = self._scale.x, self._scale.y
        self._scale.x *= vec.x
        self._scale.y *= vec.y
        ratio_x = self._scale.x / old_sx if old_sx != 0 else 1.0
        ratio_y = self._scale.y / old_sy if old_sy != 0 else 1.0
        self._propagate(0, 0, 0, ratio_x, ratio_y, self._position.x, self._position.y)

    def __repr__(self):
        return (f"<Transform pos=({self.x:.1f}, {self.y:.1f}) "
                f"rot={self.rotation:.1f} scale=({self.scale_x:.2f}, {self.scale_y:.2f})>")

    def _propagate(self, dx, dy, d_rot, scale_ratio_x, scale_ratio_y, parent_x, parent_y):
        if not self.entity or not getattr(self.entity, "children", None):
            return
        if (
            dx == 0
            and dy == 0
            and d_rot == 0
            and scale_ratio_x == 1.0
            and scale_ratio_y == 1.0
        ):
            return
        if d_rot != 0:
            rad = math.radians(d_rot)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
        else:
            cos_a = 1.0
            sin_a = 0.0
        sa = cos_a * scale_ratio_x
        sb = -sin_a * scale_ratio_y
        sc = sin_a * scale_ratio_x
        sd = cos_a * scale_ratio_y
        stx = parent_x + dx - sa * parent_x - sb * parent_y
        sty = parent_y + dy - sc * parent_x - sd * parent_y
        self._merge_pending(
            sa, sb, stx, sc, sd, sty, d_rot, scale_ratio_x, scale_ratio_y
        )
