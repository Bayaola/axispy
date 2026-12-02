"""3D physics system: rigid bodies, primitive colliders, collision events, and queries.

Self-contained pure-Python solver (no external physics dependency). Supports
sphere / box (OBB) / capsule / mesh-approximation colliders, triggers, layer
group masks, sequential-impulse style resolution, and raycast/overlap queries.
"""
from __future__ import annotations

import math
from collections import OrderedDict

from core.ecs import Entity, System
from core.logger import get_logger
from core.math3d import Matrix4, Quaternion, Ray, Vector3
from core.components import (
    Transform3D,
    Rigidbody3D,
    BoxCollider3D,
    SphereCollider3D,
    CapsuleCollider3D,
    MeshCollider3D,
    ScriptComponent,
)

_physics3d_logger = get_logger("physics3d")

_BOX, _SPHERE, _CAPSULE = "box", "sphere", "capsule"


class CollisionInfo3D:
    """Contact data passed to on_collision_enter(other, info)."""

    def __init__(self, normal: Vector3, penetration: float, point: Vector3 | None = None):
        self.normal = normal
        self.penetration = penetration
        self.point = point if point is not None else Vector3.zero()


class _Body3D:
    """Runtime physics body: entity transform + collider shape in world space."""

    __slots__ = (
        "entity", "transform", "rigidbody", "collider",
        "parent_tr", "inv_mass", "is_dynamic", "is_static", "is_kinematic",
        "world_pos", "world_rot", "world_scale",
        "kind", "center", "radius", "half", "axes", "seg_a", "seg_b",
        "aabb_min", "aabb_max", "is_trigger", "dirty",
        "category_mask", "collision_mask",
    )

    def __init__(self):
        self.entity = None
        self.transform = None
        self.rigidbody = None
        self.collider = None
        self.parent_tr = None
        self.inv_mass = 0.0
        self.is_dynamic = False
        self.is_static = True
        self.is_kinematic = False
        self.world_pos = Vector3.zero()
        self.world_rot = Quaternion.identity()
        self.world_scale = Vector3.one()
        self.kind = _BOX
        self.center = Vector3.zero()
        self.radius = 0.0
        self.half = Vector3.zero()
        self.axes = (Vector3.right(), Vector3.up(), Vector3.forward())
        self.seg_a = Vector3.zero()
        self.seg_b = Vector3.zero()
        self.aabb_min = Vector3.zero()
        self.aabb_max = Vector3.zero()
        self.is_trigger = False
        self.dirty = False
        self.category_mask = 1
        self.collision_mask = 0xFFFFFFFF


def _quat_to_axes(rot: Quaternion):
    """Return the three world-space basis axes of a rotation quaternion."""
    m = rot.to_matrix4()._m
    return (
        Vector3(float(m[0, 0]), float(m[1, 0]), float(m[2, 0])),
        Vector3(float(m[0, 1]), float(m[1, 1]), float(m[2, 1])),
        Vector3(float(m[0, 2]), float(m[1, 2]), float(m[2, 2])),
    )


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _closest_point_on_segment(p: Vector3, a: Vector3, b: Vector3) -> tuple[Vector3, float]:
    ab = b - a
    denom = ab.sqr_magnitude()
    if denom < 1e-12:
        return a.copy(), 0.0
    t = _clamp((p - a).dot(ab) / denom, 0.0, 1.0)
    return a + ab * t, t


def _segment_segment_closest(p1: Vector3, q1: Vector3, p2: Vector3, q2: Vector3):
    """Closest points between two segments. Returns (c1, c2, dist)."""
    d1 = q1 - p1
    d2 = q2 - p2
    r = p1 - p2
    a = d1.dot(d1)
    e = d2.dot(d2)
    f = d2.dot(r)
    if a <= 1e-12 and e <= 1e-12:
        return p1.copy(), p2.copy(), (p1 - p2).magnitude()
    if a <= 1e-12:
        s = 0.0
        t = _clamp(f / e, 0.0, 1.0)
    else:
        c = d1.dot(r)
        if e <= 1e-12:
            t = 0.0
            s = _clamp(-c / a, 0.0, 1.0)
        else:
            b = d1.dot(d2)
            denom = a * e - b * b
            s = _clamp((b * f - c * e) / denom, 0.0, 1.0) if abs(denom) > 1e-12 else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = _clamp(-c / a, 0.0, 1.0)
            elif t > 1.0:
                t = 1.0
                s = _clamp((b - c) / a, 0.0, 1.0)
    c1 = p1 + d1 * s
    c2 = p2 + d2 * t
    return c1, c2, (c1 - c2).magnitude()


class Physics3DSystem(System):
    """Simulates Rigidbody3D bodies with 3D colliders each fixed step."""

    COLLIDER_TYPES = (BoxCollider3D, SphereCollider3D, CapsuleCollider3D, MeshCollider3D)
    required_components = (Transform3D,) + COLLIDER_TYPES

    def __init__(self, gravity=None, cell_size: float = 4.0, solver_iterations: int = 4):
        super().__init__()
        self.gravity = gravity if gravity is not None else Vector3(0.0, -9.81, 0.0)
        self.cell_size = max(0.5, float(cell_size))
        self.solver_iterations = max(1, int(solver_iterations))
        self._bodies: list[_Body3D] = []
        self._body_map: dict[Entity, _Body3D] = {}
        self._active_contacts: set = set()
        self._last_world_ref = None
        self._last_physics_version: int = -1
        self._mesh_bounds_cache: OrderedDict[str, Vector3] = OrderedDict()
        self._mesh_bounds_cache_max: int = 128
        self._grid: dict[tuple[int, int, int], list[int]] = {}
        self._large_bodies: list[int] = []
        self._grid_dirty: bool = True
        self._max_cells_per_body: int = 64

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def invalidate_body_cache(self):
        self._bodies = []
        self._body_map = {}
        self._last_physics_version = -1
        self._grid.clear()
        self._large_bodies.clear()
        self._grid_dirty = True

    def reset(self):
        """Clear runtime contact state (call on scene change)."""
        self._active_contacts.clear()
        self.invalidate_body_cache()

    def on_removed_from_world(self):
        self.reset()
        self._mesh_bounds_cache.clear()

    # ------------------------------------------------------------------
    # Body collection & shape sync
    # ------------------------------------------------------------------

    def _needs_rebuild(self) -> bool:
        if self.world is None:
            return not self._bodies
        return (
            self._last_world_ref is not self.world
            or self._last_physics_version != getattr(self.world, "_physics_cache_version", -1)
        )

    def _collect_bodies(self, entities: list[Entity]) -> list[_Body3D]:
        bodies: list[_Body3D] = []
        body_map: dict[Entity, _Body3D] = {}
        if self.world is not None:
            _cache = self.world._component_cache
            candidates: set[Entity] = set()
            for collider_type in self.COLLIDER_TYPES:
                s = _cache.get(collider_type)
                if s:
                    candidates.update(s)
            transform_set = _cache.get(Transform3D)
            candidates &= transform_set if transform_set is not None else set()
        else:
            candidates = set()
            for entity in entities:
                if entity.get_component(Transform3D) is not None and any(
                    entity.get_component(c) is not None for c in self.COLLIDER_TYPES
                ):
                    candidates.add(entity)

        # Iterate the caller's entity list (stable world order) rather than the
        # unordered candidate set so solver/contact order is deterministic.
        for entity in entities:
            if entity not in candidates or not entity.is_physics_processing():
                continue
            transform = entity.get_component(Transform3D)
            collider = (
                entity.get_component(BoxCollider3D)
                or entity.get_component(SphereCollider3D)
                or entity.get_component(CapsuleCollider3D)
                or entity.get_component(MeshCollider3D)
            )
            if transform is None or collider is None:
                continue
            body = _Body3D()
            body.entity = entity
            body.transform = transform
            body.collider = collider
            body.rigidbody = entity.get_component(Rigidbody3D)
            parent = entity.parent
            body.parent_tr = parent.get_component(Transform3D) if parent is not None else None
            body.is_trigger = bool(getattr(collider, "is_trigger", False))
            rb = body.rigidbody
            if rb is not None and rb.is_dynamic:
                body.is_dynamic = True
                body.is_static = False
                body.is_kinematic = False
                body.inv_mass = 1.0 / max(1e-6, rb.mass)
            elif rb is not None and rb.is_kinematic:
                body.is_dynamic = False
                body.is_static = False
                body.is_kinematic = True
                body.inv_mass = 0.0
            else:
                body.is_dynamic = False
                body.is_static = True
                body.is_kinematic = False
                body.inv_mass = 0.0
            bodies.append(body)
            body_map[entity] = body

        self._bodies = bodies
        self._body_map = body_map
        self._last_world_ref = self.world
        self._last_physics_version = getattr(self.world, "_physics_cache_version", -1) if self.world else -1
        self._grid_dirty = True
        return bodies

    def _get_bodies(self, entities: list[Entity]) -> tuple[list[_Body3D], dict[Entity, _Body3D]]:
        if self._needs_rebuild():
            self._collect_bodies(entities)
        return self._bodies, self._body_map

    def _sync_shapes(self, bodies: list[_Body3D], include_static: bool = True):
        """Refresh world-space transform + collider shape for every body."""
        for body in bodies:
            if not include_static and body.is_static:
                continue
            tr = body.transform
            wm = tr.world_matrix
            body.world_pos = Vector3(float(wm._m[0, 3]), float(wm._m[1, 3]), float(wm._m[2, 3]))
            body.world_rot = wm.to_quaternion()
            body.world_scale = wm.to_scale()

            collider = body.collider
            offset = getattr(collider, "offset", None) or Vector3.zero()
            center = wm.transform_point(offset) if offset.sqr_magnitude() > 0.0 else body.world_pos.copy()
            scale = body.world_scale
            max_scale = max(abs(scale.x), abs(scale.y), abs(scale.z), 1e-6)

            if isinstance(collider, SphereCollider3D):
                body.kind = _SPHERE
                body.center = center
                body.radius = max(0.0, collider.radius * max_scale)
                body.half = Vector3.zero()
                r = body.radius
                body.aabb_min = Vector3(center.x - r, center.y - r, center.z - r)
                body.aabb_max = Vector3(center.x + r, center.y + r, center.z + r)

            elif isinstance(collider, CapsuleCollider3D):
                body.kind = _CAPSULE
                axis_vec = {
                    "x": Vector3.right(),
                    "y": Vector3.up(),
                    "z": Vector3.forward(),
                }.get(collider.axis, Vector3.up())
                world_dir = body.world_rot * axis_vec
                half_len = collider.height * 0.5 * max_scale
                body.seg_a = center - world_dir * half_len
                body.seg_b = center + world_dir * half_len
                body.center = center
                body.radius = max(0.0, collider.radius * max_scale)
                self._set_capsule_aabb(body)

            else:
                # BoxCollider3D and MeshCollider3D share the OBB path
                body.kind = _BOX
                body.center = center
                if isinstance(collider, MeshCollider3D):
                    half = self._resolve_mesh_half_extents(collider)
                    body.half = Vector3(
                        abs(half.x) * abs(scale.x),
                        abs(half.y) * abs(scale.y),
                        abs(half.z) * abs(scale.z),
                    )
                else:
                    he = collider.half_extents
                    body.half = Vector3(
                        abs(he.x) * abs(scale.x),
                        abs(he.y) * abs(scale.y),
                        abs(he.z) * abs(scale.z),
                    )
                body.axes = _quat_to_axes(body.world_rot)
                hx, hy, hz = body.half.x, body.half.y, body.half.z
                ax, ay, az = body.axes
                # World-space AABB of the rotated OBB: |R| * half
                ex = abs(ax.x) * hx + abs(ay.x) * hy + abs(az.x) * hz
                ey = abs(ax.y) * hx + abs(ay.y) * hy + abs(az.y) * hz
                ez = abs(ax.z) * hx + abs(ay.z) * hy + abs(az.z) * hz
                body.aabb_min = Vector3(center.x - ex, center.y - ey, center.z - ez)
                body.aabb_max = Vector3(center.x + ex, center.y + ey, center.z + ez)

            body.category_mask = self._effective_category_mask(body)
            body.collision_mask = self._effective_collision_mask(body)

    def _set_capsule_aabb(self, body: _Body3D):
        r = body.radius
        mn = Vector3(
            min(body.seg_a.x, body.seg_b.x) - r,
            min(body.seg_a.y, body.seg_b.y) - r,
            min(body.seg_a.z, body.seg_b.z) - r,
        )
        mx = Vector3(
            max(body.seg_a.x, body.seg_b.x) + r,
            max(body.seg_a.y, body.seg_b.y) + r,
            max(body.seg_a.z, body.seg_b.z) + r,
        )
        body.aabb_min, body.aabb_max = mn, mx

    def _resolve_mesh_half_extents(self, collider: MeshCollider3D) -> Vector3:
        fallback = collider.half_extents
        path = getattr(collider, "mesh_path", None)
        if not getattr(collider, "use_mesh_bounds", True) or not path:
            return fallback
        cached = self._mesh_bounds_cache.get(path)
        if cached is not None:
            self._mesh_bounds_cache.move_to_end(path)
            return cached
        half = fallback
        try:
            from core.gpu_3d_renderer import _load_obj_vertices
            verts = _load_obj_vertices(path)
            if verts is not None and len(verts) > 0:
                pos = verts.reshape(-1, 8)[:, 0:3]
                mn = pos.min(axis=0)
                mx = pos.max(axis=0)
                half = Vector3(
                    max(0.01, float((mx[0] - mn[0]) * 0.5)),
                    max(0.01, float((mx[1] - mn[1]) * 0.5)),
                    max(0.01, float((mx[2] - mn[2]) * 0.5)),
                )
        except Exception as exc:
            _physics3d_logger.warning("MeshCollider3D bounds load failed", path=path, error=str(exc))
            half = fallback
        self._mesh_bounds_cache[path] = half
        if len(self._mesh_bounds_cache) > self._mesh_bounds_cache_max:
            self._mesh_bounds_cache.popitem(last=False)
        return half

    def _effective_category_mask(self, body: _Body3D) -> int:
        collider = body.collider
        default = int(getattr(collider, "category_mask", 1))
        group_order = getattr(self.world, "physics_group_order", None)
        if not group_order:
            return default
        mask = 0
        entity_groups = getattr(body.entity, "groups", set()) or set()
        for index, group_name in enumerate(group_order):
            if group_name in entity_groups:
                mask |= (1 << index)
        return mask if mask else default

    def _effective_collision_mask(self, body: _Body3D) -> int:
        collider = body.collider
        default = int(getattr(collider, "collision_mask", 0xFFFFFFFF))
        group_order = getattr(self.world, "physics_group_order", None)
        collision_matrix = getattr(self.world, "physics_collision_matrix", None)
        if not group_order or not isinstance(collision_matrix, dict):
            return default
        group_to_index = {name: index for index, name in enumerate(group_order)}
        entity_groups = [
            name for name in group_order
            if name in (getattr(body.entity, "groups", set()) or set())
        ]
        if not entity_groups:
            return default
        mask = 0
        for group_name in entity_groups:
            allowed = collision_matrix.get(group_name, group_order)
            if not isinstance(allowed, list):
                continue
            for target_name in allowed:
                idx = group_to_index.get(target_name)
                if idx is not None:
                    mask |= (1 << idx)
        return mask

    # ------------------------------------------------------------------
    # Integration
    # ------------------------------------------------------------------

    def _integrate(self, dt: float, bodies: list[_Body3D]):
        g = self.gravity
        for body in bodies:
            tr = body.transform
            rb = body.rigidbody

            if body.is_static:
                if rb is not None:
                    rb.velocity = Vector3.zero()
                    rb.angular_velocity = Vector3.zero()
                    rb.clear_forces()
                continue

            # Static colliders without rigidbody already skipped; kinematic &
            # dynamic integrate velocity into the transform.
            vel = rb.velocity if rb is not None else Vector3.zero()
            ang = rb.angular_velocity if rb is not None else Vector3.zero()

            if body.is_dynamic and rb is not None:
                accel = Vector3(g.x * rb.gravity_scale, g.y * rb.gravity_scale, g.z * rb.gravity_scale)
                if rb.use_gravity is False:
                    accel = Vector3.zero()
                accel = accel + (rb.force / rb.mass)
                vel = vel + accel * dt
                if rb.linear_damping > 0.0:
                    vel = vel * math.exp(-rb.linear_damping * dt)
                if not rb.freeze_rotation and rb.angular_damping > 0.0:
                    ang = ang * math.exp(-rb.angular_damping * dt)
                if rb.freeze_rotation:
                    ang = Vector3.zero()
                else:
                    # Torque accumulates like force: alpha = torque / mass,
                    # integrated over dt (scalar mass stands in for inertia).
                    trq = rb.torque
                    if trq.sqr_magnitude() > 1e-12:
                        inv_m = 1.0 / rb.mass
                        ang = ang + Vector3(trq.x * inv_m * dt, trq.y * inv_m * dt, trq.z * inv_m * dt)

            # Integrate rotation: q' = q + 0.5 * dt * (w_quat * q)
            new_rot = body.world_rot.copy()
            if ang.sqr_magnitude() > 1e-12 and not (rb is not None and rb.freeze_rotation):
                wq = Quaternion(ang.x, ang.y, ang.z, 0.0)
                dq = (wq * body.world_rot) * (0.5 * dt)
                new_rot = (body.world_rot + Quaternion(dq.x, dq.y, dq.z, dq.w)).normalized()

            new_pos = body.world_pos + vel * dt
            self._write_back(body, new_pos, new_rot)

            if rb is not None:
                rb.velocity = vel
                rb.angular_velocity = ang
                rb.clear_forces()

    def _write_back(self, body: _Body3D, world_pos: Vector3, world_rot: Quaternion):
        tr = body.transform
        parent_tr = body.parent_tr
        if parent_tr is None:
            tr.position = world_pos
            tr.rotation = world_rot
            return
        desired = Matrix4.from_trs(world_pos, world_rot, body.world_scale)
        try:
            local = parent_tr.world_matrix.inverse() * desired
        except Exception:
            tr.position = world_pos
            tr.rotation = world_rot
            return
        m = local._m
        tr.position = Vector3(float(m[0, 3]), float(m[1, 3]), float(m[2, 3]))
        tr.rotation = local.to_quaternion()

    # ------------------------------------------------------------------
    # Broadphase
    # ------------------------------------------------------------------

    def _rebuild_spatial_grid(self, bodies: list[_Body3D]):
        cell = self.cell_size
        grid: dict[tuple[int, int, int], list[int]] = {}
        large: list[int] = []
        max_cells = self._max_cells_per_body
        for i, body in enumerate(bodies):
            mn, mx = body.aabb_min, body.aabb_max
            x0 = int(math.floor(mn.x / cell))
            y0 = int(math.floor(mn.y / cell))
            z0 = int(math.floor(mn.z / cell))
            x1 = int(math.floor(mx.x / cell))
            y1 = int(math.floor(mx.y / cell))
            z1 = int(math.floor(mx.z / cell))
            if (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1) > max_cells:
                large.append(i)
                continue
            for cx in range(x0, x1 + 1):
                for cy in range(y0, y1 + 1):
                    for cz in range(z0, z1 + 1):
                        grid.setdefault((cx, cy, cz), []).append(i)
        self._grid = grid
        self._large_bodies = large
        self._grid_dirty = False

    def _ensure_spatial_grid(self, bodies: list[_Body3D]):
        if self._grid_dirty:
            self._rebuild_spatial_grid(bodies)

    def _broadphase_pairs(self, bodies: list[_Body3D]) -> list[tuple[_Body3D, _Body3D]]:
        self._ensure_spatial_grid(bodies)
        grid = self._grid
        large = self._large_bodies

        seen: set[tuple[int, int]] = set()
        pairs: list[tuple[_Body3D, _Body3D]] = []
        for indices in grid.values():
            n = len(indices)
            for i in range(n):
                ia = indices[i]
                ba = bodies[ia]
                for j in range(i + 1, n):
                    ib = indices[j]
                    key = (ia, ib) if ia < ib else (ib, ia)
                    if key in seen:
                        continue
                    bb = bodies[ib]
                    if ba.is_static and bb.is_static:
                        continue
                    if (ba.aabb_max.x < bb.aabb_min.x or ba.aabb_min.x > bb.aabb_max.x
                            or ba.aabb_max.y < bb.aabb_min.y or ba.aabb_min.y > bb.aabb_max.y
                            or ba.aabb_max.z < bb.aabb_min.z or ba.aabb_min.z > bb.aabb_max.z):
                        continue
                    seen.add(key)
                    pairs.append((ba, bb))

        if large:
            num_bodies = len(bodies)
            for ia in large:
                ba = bodies[ia]
                for ib in range(num_bodies):
                    if ia == ib:
                        continue
                    key = (ia, ib) if ia < ib else (ib, ia)
                    if key in seen:
                        continue
                    bb = bodies[ib]
                    if ba.is_static and bb.is_static:
                        continue
                    if (ba.aabb_max.x < bb.aabb_min.x or ba.aabb_min.x > bb.aabb_max.x
                            or ba.aabb_max.y < bb.aabb_min.y or ba.aabb_min.y > bb.aabb_max.y
                            or ba.aabb_max.z < bb.aabb_min.z or ba.aabb_min.z > bb.aabb_max.z):
                        continue
                    seen.add(key)
                    pairs.append((ba, bb))
        return pairs

    # ------------------------------------------------------------------
    # Narrowphase
    # ------------------------------------------------------------------

    def _generate_contact(self, a: _Body3D, b: _Body3D):
        """Return {'normal','penetration','point'} with normal pointing a -> b, or None."""
        ka, kb = a.kind, b.kind
        # Normalize order so the dispatch table stays small; flip normal at the end.
        # Each primitive helper returns a normal pointing from its first shape
        # argument toward its second.
        flipped = False
        if ka == _SPHERE and kb == _BOX:
            contact = self._sphere_box(a, b)
        elif ka == _BOX and kb == _SPHERE:
            contact = self._sphere_box(b, a)
            flipped = True
        elif ka == _SPHERE and kb == _CAPSULE:
            contact = self._capsule_sphere(b, a)
        elif ka == _CAPSULE and kb == _SPHERE:
            contact = self._sphere_capsule_direct(a, b)
        elif ka == _BOX and kb == _CAPSULE:
            contact = self._capsule_box(b, a)
            flipped = True
        elif ka == _CAPSULE and kb == _BOX:
            contact = self._capsule_box(a, b)
        elif ka == _CAPSULE and kb == _CAPSULE:
            contact = self._capsule_capsule(a, b)
        elif ka == _BOX and kb == _BOX:
            contact = self._box_box(a, b)
        elif ka == _SPHERE and kb == _SPHERE:
            contact = self._sphere_sphere(a, b)
        else:
            contact = None

        if contact is None:
            return None
        if flipped:
            contact = {
                "normal": contact["normal"] * -1.0,
                "penetration": contact["penetration"],
                "point": contact["point"],
            }
        return contact

    # -- primitive contacts (normal points from first arg to second arg) ----

    @staticmethod
    def _sphere_sphere(a: _Body3D, b: _Body3D):
        d = b.center - a.center
        dist = d.magnitude()
        rsum = a.radius + b.radius
        if dist >= rsum:
            return None
        if dist < 1e-9:
            normal = Vector3.right()
            point = a.center.copy()
        else:
            normal = d / dist
            point = a.center + normal * (a.radius - (rsum - dist) * 0.5)
        return {"normal": normal, "penetration": rsum - dist, "point": point}

    def _sphere_box(self, s: _Body3D, box: _Body3D):
        """Sphere s vs OBB box. Normal points sphere -> box."""
        inv_rot = box.world_rot.inverse()
        local = inv_rot * (s.center - box.center)
        hx, hy, hz = box.half.x, box.half.y, box.half.z
        cx = _clamp(local.x, -hx, hx)
        cy = _clamp(local.y, -hy, hy)
        cz = _clamp(local.z, -hz, hz)
        inside = (abs(local.x) <= hx and abs(local.y) <= hy and abs(local.z) <= hz)

        if inside:
            # Sphere centre inside the box: normal points sphere -> box, i.e.
            # inward toward the box centre along the axis of least penetration.
            dx = hx - abs(local.x)
            dy = hy - abs(local.y)
            dz = hz - abs(local.z)
            if dx <= dy and dx <= dz:
                axis = Vector3.left() if local.x >= 0 else Vector3.right()
                pen_local = dx
            elif dy <= dz:
                axis = Vector3.down() if local.y >= 0 else Vector3.up()
                pen_local = dy
            else:
                axis = Vector3.back() if local.z >= 0 else Vector3.forward()
                pen_local = dz
            normal_local = axis
            penetration = s.radius + pen_local
            point_local = Vector3(
                _clamp(local.x, -hx, hx), _clamp(local.y, -hy, hy), _clamp(local.z, -hz, hz)
            )
        else:
            closest_local = Vector3(cx, cy, cz)
            delta = local - closest_local
            dist = delta.magnitude()
            if dist >= s.radius:
                return None
            if dist < 1e-9:
                return None
            # Normal points sphere -> box (opposite of sphere-offset-from-face)
            normal_local = (closest_local - local) / dist
            penetration = s.radius - dist
            point_local = closest_local

        normal_world = box.world_rot * normal_local
        point_world = box.center + (box.world_rot * point_local)
        return {"normal": normal_world.normalize(), "penetration": penetration, "point": point_world}

    def _sphere_capsule_direct(self, cap: _Body3D, s: _Body3D):
        """Capsule cap vs sphere s. Normal points capsule -> sphere."""
        p, _ = _closest_point_on_segment(s.center, cap.seg_a, cap.seg_b)
        d = s.center - p
        dist = d.magnitude()
        rsum = cap.radius + s.radius
        if dist >= rsum:
            return None
        if dist < 1e-9:
            normal = Vector3.up()
            point = p.copy()
        else:
            normal = d / dist
            point = p + normal * cap.radius
        return {"normal": normal, "penetration": rsum - dist, "point": point}

    def _capsule_sphere(self, cap: _Body3D, s: _Body3D):
        """Capsule cap vs sphere s. Normal points sphere -> capsule (flipped caller)."""
        contact = self._sphere_capsule_direct(cap, s)
        if contact is None:
            return None
        return {
            "normal": contact["normal"] * -1.0,
            "penetration": contact["penetration"],
            "point": contact["point"],
        }

    def _capsule_capsule(self, a: _Body3D, b: _Body3D):
        c1, c2, dist = _segment_segment_closest(a.seg_a, a.seg_b, b.seg_a, b.seg_b)
        rsum = a.radius + b.radius
        if dist >= rsum:
            return None
        if dist < 1e-9:
            normal = Vector3.up()
            point = (c1 + c2) * 0.5
        else:
            normal = (c2 - c1) / dist
            point = (c1 + c2) * 0.5
        return {"normal": normal, "penetration": rsum - dist, "point": point}

    def _capsule_box(self, cap: _Body3D, box: _Body3D):
        """Capsule vs OBB via exact closest-point-on-segment search.

        The distance from a linearly-moving point to a convex OBB is convex in
        the segment parameter, so a golden-section search over t in [0, 1]
        finds the true minimum.  All math runs in the box's local frame where
        the OBB is axis-aligned, then a single sphere-box probe produces the
        contact normal/point (including the centre-inside-box case).

        Normal points capsule -> box.
        """
        inv_rot = box.world_rot.inverse()
        half = box.half
        # Segment endpoints in box-local space; box becomes [-half, +half].
        la = inv_rot * (cap.seg_a - box.center)
        lb = inv_rot * (cap.seg_b - box.center)
        ld = lb - la
        hx, hy, hz = half.x, half.y, half.z

        def dist2(t: float) -> float:
            lx = la.x + ld.x * t - _clamp(la.x + ld.x * t, -hx, hx)
            ly = la.y + ld.y * t - _clamp(la.y + ld.y * t, -hy, hy)
            lz = la.z + ld.z * t - _clamp(la.z + ld.z * t, -hz, hz)
            return lx * lx + ly * ly + lz * lz

        # Golden-section search for the minimum distance point on the segment.
        gr = 0.6180339887498949
        t0, t1 = 0.0, 1.0
        x1 = t1 - gr * (t1 - t0)
        x2 = t0 + gr * (t1 - t0)
        f1, f2 = dist2(x1), dist2(x2)
        for _ in range(40):
            if f1 > f2:
                t0 = x1
                x1, f1 = x2, f2
                x2 = t0 + gr * (t1 - t0)
                f2 = dist2(x2)
            else:
                t1 = x2
                x2, f2 = x1, f1
                x1 = t1 - gr * (t1 - t0)
                f1 = dist2(x1)
        t = (t0 + t1) * 0.5
        if dist2(t) >= cap.radius * cap.radius:
            return None

        probe = _Body3D()
        probe.kind = _SPHERE
        probe.center = cap.seg_a + (cap.seg_b - cap.seg_a) * t
        probe.radius = cap.radius
        probe.world_rot = Quaternion.identity()
        return self._sphere_box(probe, box)

    @staticmethod
    def _box_projection_radius(half: Vector3, axes, axis: Vector3) -> float:
        return (
            abs(half.x) * abs(axes[0].dot(axis))
            + abs(half.y) * abs(axes[1].dot(axis))
            + abs(half.z) * abs(axes[2].dot(axis))
        )

    def _box_box(self, a: _Body3D, b: _Body3D):
        """OBB vs OBB via SAT on 15 axes. Normal points a -> b."""
        d = b.center - a.center
        axes_a = a.axes
        axes_b = b.axes
        test_axes = [axes_a[0], axes_a[1], axes_a[2], axes_b[0], axes_b[1], axes_b[2]]
        for i in range(3):
            for j in range(3):
                cross = axes_a[i].cross(axes_b[j])
                if cross.sqr_magnitude() > 1e-10:
                    test_axes.append(cross.normalize())

        best_overlap = float("inf")
        best_axis = None
        for axis in test_axes:
            if axis.sqr_magnitude() < 1e-10:
                continue
            axis = axis.normalize()
            ra = self._box_projection_radius(a.half, axes_a, axis)
            rb = self._box_projection_radius(b.half, axes_b, axis)
            dist = abs(d.dot(axis))
            overlap = ra + rb - dist
            if overlap <= 0.0:
                return None
            if overlap < best_overlap:
                best_overlap = overlap
                # Orient axis from a to b
                best_axis = axis if d.dot(axis) >= 0.0 else axis * -1.0

        if best_axis is None:
            return None

        # Contact point: midpoint of support points along the contact normal
        sup_a = self._support_point(a, best_axis * -1.0)
        sup_b = self._support_point(b, best_axis)
        point = (sup_a + sup_b) * 0.5
        return {"normal": best_axis, "penetration": best_overlap, "point": point}

    @staticmethod
    def _support_point(body: _Body3D, direction: Vector3) -> Vector3:
        """Support point of an OBB body in world space along direction."""
        if body.kind != _BOX:
            return body.center.copy()
        p = body.center.copy()
        for axis, half in zip(body.axes, (body.half.x, body.half.y, body.half.z)):
            sign = 1.0 if axis.dot(direction) >= 0.0 else -1.0
            p = p + axis * (sign * half)
        return p

    # ------------------------------------------------------------------
    # Resolution
    # ------------------------------------------------------------------

    def _translate_shape(self, body: _Body3D, delta: Vector3):
        """Shift a body's cached world-space shape by a pure translation.

        Called after positional correction so subsequent narrowphase tests in
        the same step see the moved geometry instead of the stale pre-move pose.
        """
        body.center = body.center + delta
        if body.kind == _CAPSULE:
            body.seg_a = body.seg_a + delta
            body.seg_b = body.seg_b + delta
            self._set_capsule_aabb(body)
        else:
            body.aabb_min = body.aabb_min + delta
            body.aabb_max = body.aabb_max + delta

    def _resolve_contact(self, a: _Body3D, b: _Body3D, contact: dict):
        normal = contact["normal"]
        penetration = max(0.0, contact["penetration"])
        inv_sum = a.inv_mass + b.inv_mass
        if inv_sum <= 0.0:
            return

        # Positional correction (Baumgarte-style slop)
        slop = 0.01
        percent = 0.8
        corr_mag = (max(penetration - slop, 0.0) / inv_sum) * percent
        corr = normal * corr_mag
        if a.inv_mass > 0.0:
            delta = corr * -a.inv_mass
            a.world_pos = a.world_pos + delta
            self._translate_shape(a, delta)
            a.dirty = True
        if b.inv_mass > 0.0:
            delta = corr * b.inv_mass
            b.world_pos = b.world_pos + delta
            self._translate_shape(b, delta)
            b.dirty = True

        # Velocity impulse
        va = a.rigidbody.velocity if (a.rigidbody is not None and a.is_dynamic) else Vector3.zero()
        vb = b.rigidbody.velocity if (b.rigidbody is not None and b.is_dynamic) else Vector3.zero()
        rel_vel = vb - va
        vn = rel_vel.dot(normal)
        if vn >= 0.0:
            return

        ra = a.rigidbody if a.is_dynamic else None
        rb = b.rigidbody if b.is_dynamic else None
        e = max(
            (getattr(ra, "restitution", 0.0) if ra else 0.0),
            (getattr(rb, "restitution", 0.0) if rb else 0.0),
        )
        j = -(1.0 + e) * vn / inv_sum
        impulse = normal * j
        if ra is not None:
            ra.velocity = ra.velocity - impulse * a.inv_mass
        if rb is not None:
            rb.velocity = rb.velocity + impulse * b.inv_mass

        # Coulomb friction
        mu_a = float(getattr(ra, "friction", 0.0)) if ra else 0.0
        mu_b = float(getattr(rb, "friction", 0.0)) if rb else 0.0
        mu = min(max(0.0, mu_a), max(0.0, mu_b))
        if mu <= 0.0:
            return
        va = a.rigidbody.velocity if ra else Vector3.zero()
        vb = b.rigidbody.velocity if rb else Vector3.zero()
        rel_vel = vb - va
        vt_vec = rel_vel - normal * rel_vel.dot(normal)
        vt = vt_vec.magnitude()
        if vt < 1e-8:
            return
        tangent = vt_vec / vt
        jt_raw = -vt / inv_sum
        jt = max(-mu * abs(j), min(mu * abs(j), jt_raw))
        friction_impulse = tangent * jt
        if ra is not None:
            ra.velocity = ra.velocity - friction_impulse * a.inv_mass
        if rb is not None:
            rb.velocity = rb.velocity + friction_impulse * b.inv_mass

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _notify_collision_enter(self, entity: Entity, other: Entity, info: CollisionInfo3D):
        script_component = entity.get_component(ScriptComponent)
        if script_component and script_component.instance and hasattr(script_component.instance, "on_collision_enter"):
            try:
                script_component.instance.on_collision_enter(other, info)
            except Exception as exc:
                _physics3d_logger.error("Error in on_collision_enter", entity=entity.name, error=str(exc))
        entity.events.emit_immediate("collision_enter", other, info)

    def _notify_collision_exit(self, entity: Entity, other: Entity):
        script_component = entity.get_component(ScriptComponent)
        if script_component and script_component.instance and hasattr(script_component.instance, "on_collision_exit"):
            try:
                script_component.instance.on_collision_exit(other)
            except Exception as exc:
                _physics3d_logger.error("Error in on_collision_exit", entity=entity.name, error=str(exc))
        entity.events.emit_immediate("collision_exit", other)

    # ------------------------------------------------------------------
    # Main update
    # ------------------------------------------------------------------

    def update(self, dt: float, entities: list[Entity]):
        if dt <= 0.0:
            return
        bodies, _body_map = self._get_bodies(entities)
        if not bodies:
            self._active_contacts.clear()
            return

        # Integrate velocities into world transforms, then refresh non-static shapes.
        self._sync_shapes(bodies, include_static=True)
        self._integrate(dt, bodies)
        self._sync_shapes(bodies, include_static=False)
        self._rebuild_spatial_grid(bodies)

        current_contacts: set[tuple[int, int]] = set()
        contact_info: dict[tuple[int, int], dict] = {}
        id_to_entity = {e.id: e for e in entities}

        active_resolve_pairs: list[tuple[_Body3D, _Body3D]] = []
        for a, b in self._broadphase_pairs(bodies):
            # Mask filter (same semantics as 2D physics)
            if not (a.category_mask & b.collision_mask) or not (b.category_mask & a.collision_mask):
                continue
            contact = self._generate_contact(a, b)
            if contact is None:
                continue
            pair = (a.entity.id, b.entity.id) if a.entity.id < b.entity.id else (b.entity.id, a.entity.id)
            current_contacts.add(pair)
            # normal points from the first-listed body toward the second;
            # keep the ordering so event normals can be oriented per entity.
            contact_info[pair] = (contact, a.entity.id, b.entity.id)
            if a.is_trigger or b.is_trigger:
                continue
            self._resolve_contact(a, b, contact)
            active_resolve_pairs.append((a, b))

        if self.solver_iterations > 1 and len(active_resolve_pairs) > 1:
            for _ in range(1, self.solver_iterations):
                for a, b in active_resolve_pairs:
                    c2 = self._generate_contact(a, b)
                    if c2 is not None:
                        self._resolve_contact(a, b, c2)

        # Write corrected world positions back into entity transforms
        for body in bodies:
            if body.dirty:
                body.dirty = False
                self._write_back(body, body.world_pos, body.world_rot)

        entered = current_contacts - self._active_contacts
        for pair in entered:
            ea = id_to_entity.get(pair[0])
            eb = id_to_entity.get(pair[1])
            if not ea or not eb:
                continue
            rec = contact_info.get(pair)
            if rec is None:
                continue
            contact, first_id, second_id = rec
            # Reuse the pre-resolution contact; normal points first_id -> second_id.
            for entity, other in ((ea, eb), (eb, ea)):
                n = contact["normal"]
                if entity.id != first_id:
                    n = n * -1.0
                self._notify_collision_enter(
                    entity, other,
                    CollisionInfo3D(n, contact["penetration"], contact["point"]),
                )

        exited = self._active_contacts - current_contacts
        for pair in exited:
            ea = id_to_entity.get(pair[0])
            eb = id_to_entity.get(pair[1])
            if ea and eb:
                self._notify_collision_exit(ea, eb)
                self._notify_collision_exit(eb, ea)

        self._active_contacts = {
            pair for pair in current_contacts
            if pair[0] in id_to_entity and pair[1] in id_to_entity
        }

    # ------------------------------------------------------------------
    # Query API (mirrors PhysicsSystem conventions, 3D vectors)
    # ------------------------------------------------------------------

    def _query_bodies(self) -> tuple[list[_Body3D], dict[Entity, _Body3D]]:
        entities = list(self.world.entities) if self.world is not None else []
        bodies, body_map = self._get_bodies(entities)
        self._sync_shapes(bodies)
        return bodies, body_map

    def raycast(self, origin, direction, max_distance: float = float("inf"),
                category_mask: int = 0xFFFFFFFF) -> list[dict]:
        """Cast a ray, returning all hits sorted by distance.

        Each hit dict contains: entity, point (Vector3), normal (Vector3), distance.
        """
        org = origin if isinstance(origin, Vector3) else Vector3(*origin)
        d = direction if isinstance(direction, Vector3) else Vector3(*direction)
        mag = d.magnitude()
        if mag < 1e-12:
            return []
        d = d / mag
        end = org + d * max_distance
        ray = Ray(org, d)

        bodies, _ = self._query_bodies()
        hits: list[dict] = []
        for body in self._ray_broadphase(bodies, org, d, max_distance):
            if not (body.category_mask & category_mask):
                continue
            hit = self._ray_vs_body(ray, body, max_distance)
            if hit is not None:
                hit["entity"] = body.entity
                hits.append(hit)
        hits.sort(key=lambda h: h["distance"])
        return hits

    def _ray_broadphase(self, bodies: list[_Body3D], origin: Vector3,
                        direction: Vector3, max_distance: float):
        """Yield only bodies whose AABB cells the ray traverses (3D DDA).

        Falls back to the full list for tiny scenes where grid overhead
        would dominate.
        """
        if len(bodies) <= 32 or max_distance == float("inf"):
            return bodies
        self._ensure_spatial_grid(bodies)
        cell = self.cell_size
        grid = self._grid

        ex = origin.x + direction.x * max_distance
        ey = origin.y + direction.y * max_distance
        ez = origin.z + direction.z * max_distance
        cx = int(math.floor(origin.x / cell))
        cy = int(math.floor(origin.y / cell))
        cz = int(math.floor(origin.z / cell))
        tcx = int(math.floor(ex / cell))
        tcy = int(math.floor(ey / cell))
        tcz = int(math.floor(ez / cell))

        def _step(axis_o, axis_d, cell_idx):
            if axis_d > 1e-12:
                return 1, ((cell_idx + 1) * cell - axis_o) / axis_d
            if axis_d < -1e-12:
                return -1, (cell_idx * cell - axis_o) / axis_d
            return 0, float("inf")

        stepx, tmx = _step(origin.x, direction.x, cx)
        stepy, tmy = _step(origin.y, direction.y, cy)
        stepz, tmz = _step(origin.z, direction.z, cz)
        tdx = cell / abs(direction.x) if abs(direction.x) > 1e-12 else float("inf")
        tdy = cell / abs(direction.y) if abs(direction.y) > 1e-12 else float("inf")
        tdz = cell / abs(direction.z) if abs(direction.z) > 1e-12 else float("inf")

        seen: set[int] = set()
        result: list[_Body3D] = []
        for i in self._large_bodies:
            if i not in seen:
                seen.add(i)
                result.append(bodies[i])
        for _ in range(200000):
            for i in grid.get((cx, cy, cz), ()):
                if i not in seen:
                    seen.add(i)
                    result.append(bodies[i])
            if cx == tcx and cy == tcy and cz == tcz:
                break
            if tmx <= tmy and tmx <= tmz:
                cx += stepx
                tmx += tdx
            elif tmy <= tmz:
                cy += stepy
                tmy += tdy
            else:
                cz += stepz
                tmz += tdz
        return result

    def raycast_first(self, origin, direction, max_distance: float = float("inf"),
                      category_mask: int = 0xFFFFFFFF):
        results = self.raycast(origin, direction, max_distance, category_mask)
        return results[0] if results else None

    def screen_to_ray(self, camera, screen_x: float, screen_y: float,
                      screen_width: float, screen_height: float) -> Ray | None:
        """Convert screen pixels to a world-space ``Ray`` through ``camera`` (a Camera3D)."""
        if camera is None or screen_width <= 0 or screen_height <= 0:
            return None
        try:
            aspect = screen_width / screen_height
            vp = (camera.get_projection_matrix(aspect) * camera.get_view_matrix()).inverse()
        except Exception:
            return None
        ndc_x = (2.0 * screen_x / screen_width) - 1.0
        ndc_y = 1.0 - (2.0 * screen_y / screen_height)
        near = vp.transform_point(Vector3(ndc_x, ndc_y, -1.0))
        far = vp.transform_point(Vector3(ndc_x, ndc_y, 1.0))
        direction = far - near
        if direction.sqr_magnitude() < 1e-12:
            return None
        return Ray(near, direction)

    def _ray_vs_body(self, ray: Ray, body: _Body3D, max_distance: float):
        kind = body.kind
        if kind == _SPHERE:
            return self._ray_sphere(ray, body.center, body.radius, max_distance)
        if kind == _BOX:
            return self._ray_box(ray, body, max_distance)
        # capsule: closest approach between ray and segment
        return self._ray_capsule(ray, body, max_distance)

    @staticmethod
    def _ray_sphere(ray: Ray, center: Vector3, radius: float, max_distance: float):
        oc = ray.origin - center
        b = oc.dot(ray.direction)
        c = oc.sqr_magnitude() - radius * radius
        disc = b * b - c
        if disc < 0.0:
            return None
        sqrt_disc = math.sqrt(disc)
        t = -b - sqrt_disc
        if t < 0.0:
            t = -b + sqrt_disc
        if t < 0.0 or t > max_distance:
            return None
        point = ray.point_at(t)
        normal = (point - center).normalize()
        return {"point": point, "normal": normal, "distance": t}

    def _ray_box(self, ray: Ray, body: _Body3D, max_distance: float):
        # Slab test in box-local space
        inv_rot = body.world_rot.inverse()
        local_origin = inv_rot * (ray.origin - body.center)
        local_dir = inv_rot * ray.direction
        bmin = Vector3(-abs(body.half.x), -abs(body.half.y), -abs(body.half.z))
        bmax = Vector3(abs(body.half.x), abs(body.half.y), abs(body.half.z))
        tmin, tmax = -float("inf"), float("inf")
        enter_axis = -1
        for i, (o, d, mn, mx) in enumerate((
            (local_origin.x, local_dir.x, bmin.x, bmax.x),
            (local_origin.y, local_dir.y, bmin.y, bmax.y),
            (local_origin.z, local_dir.z, bmin.z, bmax.z),
        )):
            if abs(d) < 1e-9:
                if o < mn or o > mx:
                    return None
                continue
            inv_d = 1.0 / d
            t1 = (mn - o) * inv_d
            t2 = (mx - o) * inv_d
            if t1 > t2:
                t1, t2 = t2, t1
            if t1 > tmin:
                tmin = t1
                enter_axis = i
            tmax = min(tmax, t2)
            if tmin > tmax:
                return None
        if tmax < 0.0:
            return None
        t = max(0.0, tmin)
        if t > max_distance:
            return None
        local_point = local_origin + local_dir * t
        # Face normal in local space
        if enter_axis == 0:
            n_local = Vector3(-1.0 if local_dir.x > 0 else 1.0, 0.0, 0.0)
        elif enter_axis == 1:
            n_local = Vector3(0.0, -1.0 if local_dir.y > 0 else 1.0, 0.0)
        elif enter_axis == 2:
            n_local = Vector3(0.0, 0.0, -1.0 if local_dir.z > 0 else 1.0)
        else:
            # Origin inside box: push along smallest exit axis
            n_local = Vector3(0.0, 1.0, 0.0)
        point = body.center + (body.world_rot * local_point)
        normal = (body.world_rot * n_local).normalize()
        return {"point": point, "normal": normal, "distance": t}

    def _ray_capsule(self, ray: Ray, body: _Body3D, max_distance: float):
        # Closest approach between the ray and the capsule segment
        seg_dir = body.seg_b - body.seg_a
        seg_len_sq = seg_dir.sqr_magnitude()
        if seg_len_sq < 1e-12:
            # Degenerate capsule -> sphere at midpoint
            return self._ray_sphere(ray, body.seg_a, body.radius, max_distance)
        seg_dir_n = seg_dir / math.sqrt(seg_len_sq)

        # Solve closest approach between ray (o + t*d) and segment (a + s*e)
        w0 = ray.origin - body.seg_a
        a_ = ray.direction.dot(ray.direction)
        b_ = ray.direction.dot(seg_dir_n)
        c_ = seg_dir_n.dot(seg_dir_n)
        d_ = ray.direction.dot(w0)
        e_ = seg_dir_n.dot(w0)
        denom = a_ * c_ - b_ * b_
        if abs(denom) < 1e-12:
            t = 0.0
            s = _clamp(e_ / c_, 0.0, math.sqrt(seg_len_sq))
        else:
            t = (b_ * e_ - c_ * d_) / denom
            s = (a_ * e_ - b_ * d_) / denom
            s = _clamp(s, 0.0, math.sqrt(seg_len_sq))
            # Recompute t for clamped s: t = (b*s - d) / a
            t = (b_ * s - d_) / a_
            if t < 0.0:
                t = 0.0
                s = _clamp(e_ / c_, 0.0, math.sqrt(seg_len_sq))
        if t < 0.0 or t > max_distance:
            return None
        ray_pt = ray.point_at(t)
        seg_pt = body.seg_a + seg_dir_n * s
        delta = ray_pt - seg_pt
        dist = delta.magnitude()
        if dist >= body.radius:
            return None
        if dist < 1e-9:
            normal = ray.direction * -1.0
        else:
            normal = delta / dist
        return {"point": seg_pt + normal * body.radius, "normal": normal, "distance": t}

    def _query_aabb_candidates(self, bodies: list[_Body3D], q_min: Vector3, q_max: Vector3):
        if len(bodies) <= 32:
            return bodies
        self._ensure_spatial_grid(bodies)
        cell = self.cell_size
        x0 = int(math.floor(q_min.x / cell))
        y0 = int(math.floor(q_min.y / cell))
        z0 = int(math.floor(q_min.z / cell))
        x1 = int(math.floor(q_max.x / cell))
        y1 = int(math.floor(q_max.y / cell))
        z1 = int(math.floor(q_max.z / cell))
        grid = self._grid
        seen: set[int] = set()
        candidates: list[_Body3D] = []
        for i in self._large_bodies:
            seen.add(i)
            candidates.append(bodies[i])
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                for cz in range(z0, z1 + 1):
                    for i in grid.get((cx, cy, cz), ()):
                        if i not in seen:
                            seen.add(i)
                            candidates.append(bodies[i])
        return candidates

    def overlap_sphere(self, center, radius: float,
                       category_mask: int = 0xFFFFFFFF) -> list[Entity]:
        """Return entities whose colliders overlap a world-space sphere."""
        c = center if isinstance(center, Vector3) else Vector3(*center)
        r = abs(float(radius))
        bodies, _ = self._query_bodies()
        results: list[Entity] = []
        probe_min = Vector3(c.x - r, c.y - r, c.z - r)
        probe_max = Vector3(c.x + r, c.y + r, c.z + r)
        for body in self._query_aabb_candidates(bodies, probe_min, probe_max):
            if not (body.category_mask & category_mask):
                continue
            if (body.aabb_max.x < probe_min.x or body.aabb_min.x > probe_max.x
                    or body.aabb_max.y < probe_min.y or body.aabb_min.y > probe_max.y
                    or body.aabb_max.z < probe_min.z or body.aabb_min.z > probe_max.z):
                continue
            if self._sphere_overlaps_body(c, r, body):
                results.append(body.entity)
        return results

    def overlap_box(self, center, half_extents,
                    category_mask: int = 0xFFFFFFFF) -> list[Entity]:
        """Return entities whose colliders overlap an axis-aligned box query."""
        c = center if isinstance(center, Vector3) else Vector3(*center)
        he = half_extents if isinstance(half_extents, Vector3) else Vector3(*half_extents)
        h = Vector3(abs(he.x), abs(he.y), abs(he.z))
        bodies, _ = self._query_bodies()
        results: list[Entity] = []
        q_min = Vector3(c.x - h.x, c.y - h.y, c.z - h.z)
        q_max = Vector3(c.x + h.x, c.y + h.y, c.z + h.z)
        for body in self._query_aabb_candidates(bodies, q_min, q_max):
            if not (body.category_mask & category_mask):
                continue
            if (body.aabb_max.x < q_min.x or body.aabb_min.x > q_max.x
                    or body.aabb_max.y < q_min.y or body.aabb_min.y > q_max.y
                    or body.aabb_max.z < q_min.z or body.aabb_min.z > q_max.z):
                continue
            if self._box_overlaps_body(c, h, body):
                results.append(body.entity)
        return results

    def _sphere_overlaps_body(self, c: Vector3, r: float, body: _Body3D) -> bool:
        kind = body.kind
        if kind == _SPHERE:
            return (c - body.center).sqr_magnitude() <= (r + body.radius) ** 2
        if kind == _BOX:
            probe = _Body3D()
            probe.kind = _SPHERE
            probe.center = c
            probe.radius = r
            probe.world_rot = Quaternion.identity()
            return self._sphere_box(probe, body) is not None
        # capsule: distance from sphere center to segment < r + cap.radius
        p, _ = _closest_point_on_segment(c, body.seg_a, body.seg_b)
        return (c - p).magnitude() <= r + body.radius

    def _box_overlaps_body(self, c: Vector3, h: Vector3, body: _Body3D) -> bool:
        # AABB-vs-shape approximation: sphere distance check / OBB SAT-lite.
        if body.kind == _SPHERE:
            # Clamp sphere center to query box
            cx = _clamp(body.center.x, c.x - h.x, c.x + h.x)
            cy = _clamp(body.center.y, c.y - h.y, c.y + h.y)
            cz = _clamp(body.center.z, c.z - h.z, c.z + h.z)
            closest = Vector3(cx, cy, cz)
            return (body.center - closest).sqr_magnitude() <= body.radius ** 2
        if body.kind == _CAPSULE:
            # Sample segment endpoints + midpoint as spheres against the query box
            mid = (body.seg_a + body.seg_b) * 0.5
            box_probe = _make_box_probe(c, h)
            for p in (body.seg_a, mid, body.seg_b):
                sphere_probe = _Body3D()
                sphere_probe.kind = _SPHERE
                sphere_probe.center = p
                sphere_probe.radius = body.radius
                sphere_probe.world_rot = Quaternion.identity()
                if self._sphere_box(sphere_probe, box_probe) is not None:
                    return True
            return False
        # OBB body vs AABB query: SAT on the body's axes plus world axes
        return self._obb_vs_aabb(body, c, h)

    @staticmethod
    def _obb_vs_aabb(body: _Body3D, c: Vector3, h: Vector3) -> bool:
        # Use separating axis test with body's 3 axes + world 3 axes
        d = body.center - c
        axes = list(body.axes) + [Vector3.right(), Vector3.up(), Vector3.forward()]
        for axis in axes:
            ra = Physics3DSystem._box_projection_radius(body.half, body.axes, axis)
            rb = abs(axis.x) * h.x + abs(axis.y) * h.y + abs(axis.z) * h.z
            if abs(d.dot(axis)) > ra + rb:
                return False
        return True


def _make_box_probe(center: Vector3, half: Vector3) -> _Body3D:
    probe = _Body3D()
    probe.kind = _BOX
    probe.center = center
    probe.half = half
    probe.axes = (Vector3.right(), Vector3.up(), Vector3.forward())
    probe.world_rot = Quaternion.identity()
    return probe
