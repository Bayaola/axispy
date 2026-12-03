"""3D transform component with parent-child matrix hierarchy."""
from __future__ import annotations

from core.ecs import Component
from core.math3d import Matrix4, Quaternion, Vector3


def _coerce_vec3(value, default_z: float = 0.0) -> Vector3:
    if isinstance(value, Vector3):
        return value.copy()
    if hasattr(value, "__len__"):
        if len(value) == 3:
            return Vector3(value[0], value[1], value[2])
        if len(value) == 2:
            return Vector3(value[0], value[1], default_z)
    raise ValueError(f"Expected Vector3 or 3-tuple, got {value!r}")


def _coerce_pivot3(value) -> Vector3:
    if isinstance(value, Vector3):
        return Vector3(value.x, value.y, value.z)
    if hasattr(value, "__len__") and len(value) == 3:
        return Vector3(float(value[0]), float(value[1]), float(value[2]))
    raise ValueError(f"Expected Vector3 or 3-tuple for pivot, got {value!r}")


class Transform3D(Component):
    """3D transform storing local position, rotation (quaternion), and scale."""

    def __init__(
        self,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        rotation_x: float = 0.0,
        rotation_y: float = 0.0,
        rotation_z: float = 0.0,
        scale_x: float = 1.0,
        scale_y: float = 1.0,
        scale_z: float = 1.0,
        rotation: Quaternion | None = None,
        pivot: Vector3 | tuple[float, float, float] | None = None,
    ):
        self.entity = None
        self._position = Vector3(x, y, z)
        self._scale = Vector3(scale_x, scale_y, scale_z)
        if rotation is not None:
            self._rotation = rotation.normalized()
            self._euler_cache = Vector3(*self._rotation.to_euler())
        else:
            self._euler_cache = Vector3(rotation_x, rotation_y, rotation_z)
            self._rotation = Quaternion.from_euler(rotation_x, rotation_y, rotation_z)

        self._local_dirty = True
        self._local_matrix = Matrix4.identity()
        self._world_matrix = Matrix4.identity()
        self._world_version = 0
        self._cached_parent_id: str | None = None
        self._cached_parent_version: int = -1
        self._pivot = _coerce_pivot3(pivot) if pivot is not None else Vector3(0.5, 0.5, 0.5)

    def _invalidate_local(self) -> None:
        self._local_dirty = True
        self._world_version += 1

    # -- Position ------------------------------------------------------------

    @property
    def position(self) -> Vector3:
        return self._position.copy()

    @position.setter
    def position(self, value) -> None:
        self._position = _coerce_vec3(value, 0.0)
        self._invalidate_local()

    @property
    def x(self) -> float:
        return self._position.x

    @x.setter
    def x(self, value: float) -> None:
        self._position.x = float(value)
        self._invalidate_local()

    @property
    def y(self) -> float:
        return self._position.y

    @y.setter
    def y(self, value: float) -> None:
        self._position.y = float(value)
        self._invalidate_local()

    @property
    def z(self) -> float:
        return self._position.z

    @z.setter
    def z(self, value: float) -> None:
        self._position.z = float(value)
        self._invalidate_local()

    def set_position(self, x: float, y: float, z: float) -> None:
        self._position.x = float(x)
        self._position.y = float(y)
        self._position.z = float(z)
        self._invalidate_local()

    def translate(self, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> None:
        self._position.x += float(dx)
        self._position.y += float(dy)
        self._position.z += float(dz)
        self._invalidate_local()

    # -- Rotation ------------------------------------------------------------

    @property
    def rotation(self) -> Quaternion:
        return self._rotation.copy()

    @rotation.setter
    def rotation(self, value: Quaternion) -> None:
        if not isinstance(value, Quaternion):
            if hasattr(value, "__len__") and len(value) == 4:
                value = Quaternion(value[0], value[1], value[2], value[3])
            else:
                raise ValueError(f"Expected Quaternion, got {value!r}")
        self._rotation = value.normalized()
        self._euler_cache = Vector3(*self._rotation.to_euler())
        self._invalidate_local()

    @property
    def euler_angles(self) -> Vector3:
        return self._euler_cache.copy()

    @euler_angles.setter
    def euler_angles(self, value) -> None:
        vec = _coerce_vec3(value, 0.0)
        self._euler_cache = vec
        self._rotation = Quaternion.from_euler(vec.x, vec.y, vec.z)
        self._invalidate_local()

    @property
    def rotation_x(self) -> float:
        return self._euler_cache.x

    @rotation_x.setter
    def rotation_x(self, value: float) -> None:
        self._euler_cache.x = float(value)
        self._rotation = Quaternion.from_euler(
            self._euler_cache.x, self._euler_cache.y, self._euler_cache.z
        )
        self._invalidate_local()

    @property
    def rotation_y(self) -> float:
        return self._euler_cache.y

    @rotation_y.setter
    def rotation_y(self, value: float) -> None:
        self._euler_cache.y = float(value)
        self._rotation = Quaternion.from_euler(
            self._euler_cache.x, self._euler_cache.y, self._euler_cache.z
        )
        self._invalidate_local()

    @property
    def rotation_z(self) -> float:
        return self._euler_cache.z

    @rotation_z.setter
    def rotation_z(self, value: float) -> None:
        self._euler_cache.z = float(value)
        self._rotation = Quaternion.from_euler(
            self._euler_cache.x, self._euler_cache.y, self._euler_cache.z
        )
        self._invalidate_local()

    def rotate(self, pitch_deg: float = 0.0, yaw_deg: float = 0.0, roll_deg: float = 0.0, space: str = "local") -> None:
        delta = Quaternion.from_euler(pitch_deg, yaw_deg, roll_deg)
        if space == "world":
            self._rotation = (delta * self._rotation).normalized()
        else:
            self._rotation = (self._rotation * delta).normalized()
        self._euler_cache = Vector3(*self._rotation.to_euler())
        self._invalidate_local()

    def look_at(self, target: Vector3 | tuple[float, float, float], up: Vector3 | None = None) -> None:
        target_vec = _coerce_vec3(target)
        pos = self.world_position
        direction = (target_vec - pos).normalize()
        if direction.sqr_magnitude() == 0.0:
            return
        up_vec = up.normalize() if up is not None else Vector3.up()
        if abs(direction.dot(up_vec)) > 0.999:
            up_vec = Vector3(0.0, 0.0, 1.0) if abs(direction.y) > 0.9 else Vector3.up()
        right = direction.cross(up_vec).normalize()
        cam_up = right.cross(direction).normalize()
        # Local -Z points toward target, +X is right, +Y is cam_up
        import math
        m00, m01, m02 = right.x, cam_up.x, -direction.x
        m10, m11, m12 = right.y, cam_up.y, -direction.y
        m20, m21, m22 = right.z, cam_up.z, -direction.z
        trace = m00 + m11 + m22
        if trace > 0.0:
            s = math.sqrt(trace + 1.0) * 2.0
            w = 0.25 * s
            x = (m21 - m12) / s
            y = (m02 - m20) / s
            z = (m10 - m01) / s
        elif m00 > m11 and m00 > m22:
            s = math.sqrt(1.0 + m00 - m11 - m22) * 2.0
            w = (m21 - m12) / s
            x = 0.25 * s
            y = (m01 + m10) / s
            z = (m02 + m20) / s
        elif m11 > m22:
            s = math.sqrt(1.0 + m11 - m00 - m22) * 2.0
            w = (m02 - m20) / s
            x = (m01 + m10) / s
            y = 0.25 * s
            z = (m12 + m21) / s
        else:
            s = math.sqrt(1.0 + m22 - m00 - m11) * 2.0
            w = (m10 - m01) / s
            x = (m02 + m20) / s
            y = (m12 + m21) / s
            z = 0.25 * s
        self.rotation = Quaternion(x, y, z, w)

    # -- Scale ---------------------------------------------------------------

    @property
    def scale(self) -> Vector3:
        return self._scale.copy()

    @scale.setter
    def scale(self, value) -> None:
        self._scale = _coerce_vec3(value, 1.0)
        self._invalidate_local()

    @property
    def scale_x(self) -> float:
        return self._scale.x

    @scale_x.setter
    def scale_x(self, value: float) -> None:
        self._scale.x = float(value)
        self._invalidate_local()

    @property
    def scale_y(self) -> float:
        return self._scale.y

    @scale_y.setter
    def scale_y(self, value: float) -> None:
        self._scale.y = float(value)
        self._invalidate_local()

    @property
    def scale_z(self) -> float:
        return self._scale.z

    @scale_z.setter
    def scale_z(self, value: float) -> None:
        self._scale.z = float(value)
        self._invalidate_local()

    # -- Pivot ----------------------------------------------------------------
    # The pivot is the point of the entity's local volume that is placed at
    # ``position``. Rotations and scales are centered on the pivot, i.e. on
    # ``position`` itself. Default (0.5, 0.5, 0.5) is the center.

    @property
    def pivot(self) -> Vector3:
        return self._pivot.copy()

    @pivot.setter
    def pivot(self, value) -> None:
        self._pivot = _coerce_pivot3(value)
        self._invalidate_local()

    # -- Matrices & world-space helpers --------------------------------------

    @property
    def local_matrix(self) -> Matrix4:
        if self._local_dirty:
            self._local_matrix = Matrix4.from_trs(self._position, self._rotation, self._scale)
            self._local_dirty = False
        return self._local_matrix

    def _get_parent_transform(self) -> "Transform3D | None":
        # Walk up the hierarchy: organisational parents without a Transform3D
        # must not break world-transform inheritance.
        ent = self.entity
        parent = ent.parent if ent is not None else None
        while parent is not None:
            tr = parent.get_component(Transform3D)
            if tr is not None:
                return tr
            parent = parent.parent
        return None

    def _sync_world_matrix(self) -> int:
        parent_tr = self._get_parent_transform()
        parent_id = parent_tr.entity.id if (parent_tr and parent_tr.entity) else None
        parent_ver = parent_tr._sync_world_matrix() if parent_tr is not None else -1

        if (
            self._local_dirty
            or parent_id != self._cached_parent_id
            or parent_ver != self._cached_parent_version
            or self._cached_parent_version == -2
        ):
            local_m = self.local_matrix
            if parent_tr is not None:
                self._world_matrix = parent_tr._world_matrix * local_m
            else:
                self._world_matrix = local_m.copy()
            self._cached_parent_id = parent_id
            self._cached_parent_version = parent_ver
            self._world_version += 1
        return self._world_version

    @property
    def world_matrix(self) -> Matrix4:
        # Returns the cached matrix itself (not a copy): callers only read it,
        # and copying a 4x4 numpy array per access was a measurable hot-path cost.
        self._sync_world_matrix()
        return self._world_matrix

    @property
    def world_position(self) -> Vector3:
        self._sync_world_matrix()
        m = self._world_matrix._m
        return Vector3(float(m[0, 3]), float(m[1, 3]), float(m[2, 3]))

    @property
    def forward(self) -> Vector3:
        self._sync_world_matrix()
        return self._world_matrix.transform_direction(Vector3.forward()).normalize()

    @property
    def right(self) -> Vector3:
        self._sync_world_matrix()
        return self._world_matrix.transform_direction(Vector3.right()).normalize()

    @property
    def up(self) -> Vector3:
        self._sync_world_matrix()
        return self._world_matrix.transform_direction(Vector3.up()).normalize()
