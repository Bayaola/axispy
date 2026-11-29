"""3D math primitives (Vector3, Quaternion, Matrix4) for AxisPy."""
from __future__ import annotations

import math
import numpy as np


class Vector3:
    """Mutable 3D vector with right-handed OpenGL coordinate conventions."""

    __slots__ = ("x", "y", "z")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0):
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)

    # -- Arithmetic operators ------------------------------------------------

    def __add__(self, other):
        if isinstance(other, Vector3):
            return Vector3(self.x + other.x, self.y + other.y, self.z + other.z)
        return Vector3(self.x + other, self.y + other, self.z + other)

    def __radd__(self, other):
        return Vector3(other + self.x, other + self.y, other + self.z)

    def __iadd__(self, other):
        if isinstance(other, Vector3):
            self.x += other.x
            self.y += other.y
            self.z += other.z
        else:
            self.x += other
            self.y += other
            self.z += other
        return self

    def __sub__(self, other):
        if isinstance(other, Vector3):
            return Vector3(self.x - other.x, self.y - other.y, self.z - other.z)
        return Vector3(self.x - other, self.y - other, self.z - other)

    def __rsub__(self, other):
        return Vector3(other - self.x, other - self.y, other - self.z)

    def __isub__(self, other):
        if isinstance(other, Vector3):
            self.x -= other.x
            self.y -= other.y
            self.z -= other.z
        else:
            self.x -= other
            self.y -= other
            self.z -= other
        return self

    def __mul__(self, other):
        if isinstance(other, Vector3):
            return Vector3(self.x * other.x, self.y * other.y, self.z * other.z)
        return Vector3(self.x * other, self.y * other, self.z * other)

    def __rmul__(self, other):
        return Vector3(other * self.x, other * self.y, other * self.z)

    def __imul__(self, other):
        if isinstance(other, Vector3):
            self.x *= other.x
            self.y *= other.y
            self.z *= other.z
        else:
            self.x *= other
            self.y *= other
            self.z *= other
        return self

    def __truediv__(self, other):
        if isinstance(other, Vector3):
            return Vector3(self.x / other.x, self.y / other.y, self.z / other.z)
        return Vector3(self.x / other, self.y / other, self.z / other)

    def __itruediv__(self, other):
        if isinstance(other, Vector3):
            self.x /= other.x
            self.y /= other.y
            self.z /= other.z
        else:
            self.x /= other
            self.y /= other
            self.z /= other
        return self

    def __neg__(self):
        return Vector3(-self.x, -self.y, -self.z)

    # -- Comparison and hashing ----------------------------------------------

    def __eq__(self, other):
        if isinstance(other, Vector3):
            return self.x == other.x and self.y == other.y and self.z == other.z
        return NotImplemented

    def __hash__(self):
        return hash((self.x, self.y, self.z))

    def __bool__(self):
        return self.x != 0.0 or self.y != 0.0 or self.z != 0.0

    # -- Iteration and representation ----------------------------------------

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z

    def __getitem__(self, index):
        if index == 0:
            return self.x
        if index == 1:
            return self.y
        if index == 2:
            return self.z
        raise IndexError(f"Vector3 index out of range: {index}")

    def __len__(self):
        return 3

    def __repr__(self):
        return f"Vector3({self.x}, {self.y}, {self.z})"

    # -- Core math -----------------------------------------------------------

    def magnitude(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def sqr_magnitude(self) -> float:
        return self.x * self.x + self.y * self.y + self.z * self.z

    def normalize(self) -> "Vector3":
        m = self.magnitude()
        if m == 0.0:
            return Vector3(0.0, 0.0, 0.0)
        return Vector3(self.x / m, self.y / m, self.z / m)

    normalized = normalize

    def normalize_ip(self) -> "Vector3":
        m = self.magnitude()
        if m != 0.0:
            self.x /= m
            self.y /= m
            self.z /= m
        return self

    def dot(self, other: "Vector3") -> float:
        return self.x * other.x + self.y * other.y + self.z * other.z

    def cross(self, other: "Vector3") -> "Vector3":
        return Vector3(
            self.y * other.z - self.z * other.y,
            self.z * other.x - self.x * other.z,
            self.x * other.y - self.y * other.x,
        )

    def distance_to(self, other: "Vector3") -> float:
        dx = self.x - other.x
        dy = self.y - other.y
        dz = self.z - other.z
        return math.sqrt(dx * dx + dy * dy + dz * dz)

    def distance_to_squared(self, other: "Vector3") -> float:
        dx = self.x - other.x
        dy = self.y - other.y
        dz = self.z - other.z
        return dx * dx + dy * dy + dz * dz

    def lerp(self, other: "Vector3", t: float) -> "Vector3":
        t = max(0.0, min(1.0, float(t)))
        return Vector3(
            self.x + (other.x - self.x) * t,
            self.y + (other.y - self.y) * t,
            self.z + (other.z - self.z) * t,
        )

    def reflect(self, normal: "Vector3") -> "Vector3":
        d = 2.0 * self.dot(normal)
        return Vector3(
            self.x - d * normal.x,
            self.y - d * normal.y,
            self.z - d * normal.z,
        )

    def copy(self) -> "Vector3":
        return Vector3(self.x, self.y, self.z)

    def to_tuple(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)

    # -- Class-level constants -----------------------------------------------

    @classmethod
    def zero(cls) -> "Vector3":
        return cls(0.0, 0.0, 0.0)

    @classmethod
    def one(cls) -> "Vector3":
        return cls(1.0, 1.0, 1.0)

    @classmethod
    def up(cls) -> "Vector3":
        return cls(0.0, 1.0, 0.0)

    @classmethod
    def down(cls) -> "Vector3":
        return cls(0.0, -1.0, 0.0)

    @classmethod
    def left(cls) -> "Vector3":
        return cls(-1.0, 0.0, 0.0)

    @classmethod
    def right(cls) -> "Vector3":
        return cls(1.0, 0.0, 0.0)

    @classmethod
    def forward(cls) -> "Vector3":
        return cls(0.0, 0.0, -1.0)

    @classmethod
    def back(cls) -> "Vector3":
        return cls(0.0, 0.0, 1.0)


class Quaternion:
    """Unit quaternion (x, y, z, w) representing 3D orientation."""

    __slots__ = ("x", "y", "z", "w")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0, w: float = 1.0):
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)
        self.w = float(w)

    def __repr__(self) -> str:
        return f"Quaternion({self.x}, {self.y}, {self.z}, {self.w})"

    def __eq__(self, other) -> bool:
        if isinstance(other, Quaternion):
            return (
                self.x == other.x
                and self.y == other.y
                and self.z == other.z
                and self.w == other.w
            )
        return NotImplemented

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z
        yield self.w

    def copy(self) -> "Quaternion":
        return Quaternion(self.x, self.y, self.z, self.w)

    def to_tuple(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.z, self.w)

    def magnitude(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z + self.w * self.w)

    def normalized(self) -> "Quaternion":
        m = self.magnitude()
        if m == 0.0:
            return Quaternion.identity()
        return Quaternion(self.x / m, self.y / m, self.z / m, self.w / m)

    def normalize_ip(self) -> "Quaternion":
        m = self.magnitude()
        if m == 0.0:
            self.x, self.y, self.z, self.w = 0.0, 0.0, 0.0, 1.0
        else:
            self.x /= m
            self.y /= m
            self.z /= m
            self.w /= m
        return self

    def conjugate(self) -> "Quaternion":
        return Quaternion(-self.x, -self.y, -self.z, self.w)

    def inverse(self) -> "Quaternion":
        norm_sq = self.x * self.x + self.y * self.y + self.z * self.z + self.w * self.w
        if norm_sq == 0.0:
            return Quaternion.identity()
        inv = 1.0 / norm_sq
        return Quaternion(-self.x * inv, -self.y * inv, -self.z * inv, self.w * inv)

    def dot(self, other: "Quaternion") -> float:
        return self.x * other.x + self.y * other.y + self.z * other.z + self.w * other.w

    def __mul__(self, other):
        if isinstance(other, Quaternion):
            x1, y1, z1, w1 = self.x, self.y, self.z, self.w
            x2, y2, z2, w2 = other.x, other.y, other.z, other.w
            return Quaternion(
                w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
                w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
                w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            )
        if isinstance(other, Vector3):
            # Rotate vector: q * (v, 0) * q^-1
            qx, qy, qz, qw = self.x, self.y, self.z, self.w
            vx, vy, vz = other.x, other.y, other.z
            tx = 2.0 * (qy * vz - qz * vy)
            ty = 2.0 * (qz * vx - qx * vz)
            tz = 2.0 * (qx * vy - qy * vx)
            return Vector3(
                vx + qw * tx + (qy * tz - qz * ty),
                vy + qw * ty + (qz * tx - qx * tz),
                vz + qw * tz + (qx * ty - qy * tx),
            )
        return NotImplemented

    @classmethod
    def identity(cls) -> "Quaternion":
        return cls(0.0, 0.0, 0.0, 1.0)

    @classmethod
    def from_axis_angle(cls, axis: Vector3, angle_deg: float) -> "Quaternion":
        n = axis.normalize()
        if n.sqr_magnitude() == 0.0:
            return cls.identity()
        half = math.radians(angle_deg) * 0.5
        s = math.sin(half)
        return cls(n.x * s, n.y * s, n.z * s, math.cos(half))

    @classmethod
    def from_euler(cls, pitch_deg: float = 0.0, yaw_deg: float = 0.0, roll_deg: float = 0.0) -> "Quaternion":
        """Build quaternion from Euler angles (degrees): YXZ intrinsic (yaw, pitch, roll)."""
        hx = math.radians(pitch_deg) * 0.5
        hy = math.radians(yaw_deg) * 0.5
        hz = math.radians(roll_deg) * 0.5
        cx, sx = math.cos(hx), math.sin(hx)
        cy, sy = math.cos(hy), math.sin(hy)
        cz, sz = math.cos(hz), math.sin(hz)
        # q = q_y * q_x * q_z
        return cls(
            cy * sx * cz + sy * cx * sz,
            sy * cx * cz - cy * sx * sz,
            cy * cx * sz - sy * sx * cz,
            cy * cx * cz + sy * sx * sz,
        ).normalized()

    def to_euler(self) -> tuple[float, float, float]:
        """Return (pitch_deg, yaw_deg, roll_deg) matching YXZ intrinsic order."""
        q = self.normalized()
        m = q.to_matrix4()._m
        # For R = Ry(yaw) * Rx(pitch) * Rz(roll), m[1, 2] = -sin(pitch)
        sin_p = max(-1.0, min(1.0, -float(m[1, 2])))
        pitch = math.asin(sin_p)
        if abs(sin_p) < 0.999999:
            yaw = math.atan2(float(m[0, 2]), float(m[2, 2]))
            roll = math.atan2(float(m[1, 0]), float(m[1, 1]))
        else:
            yaw = math.atan2(-float(m[2, 0]), float(m[0, 0]))
            roll = 0.0
        return (math.degrees(pitch), math.degrees(yaw), math.degrees(roll))

    def to_matrix4(self) -> "Matrix4":
        q = self.normalized()
        x, y, z, w = q.x, q.y, q.z, q.w
        xx, yy, zz = x * x, y * y, z * z
        xy, xz, yz = x * y, x * z, y * z
        wx, wy, wz = w * x, w * y, w * z
        m = np.array(
            [
                [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy), 0.0],
                [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx), 0.0],
                [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy), 0.0],
                [0.0, 0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
        return Matrix4(m)

    @classmethod
    def slerp(cls, a: "Quaternion", b: "Quaternion", t: float) -> "Quaternion":
        t = max(0.0, min(1.0, float(t)))
        qa = a.normalized()
        qb = b.normalized()
        dot = qa.dot(qb)
        if dot < 0.0:
            qb = Quaternion(-qb.x, -qb.y, -qb.z, -qb.w)
            dot = -dot
        if dot > 0.9995:
            return Quaternion(
                qa.x + (qb.x - qa.x) * t,
                qa.y + (qb.y - qa.y) * t,
                qa.z + (qb.z - qa.z) * t,
                qa.w + (qb.w - qa.w) * t,
            ).normalized()
        theta_0 = math.acos(max(-1.0, min(1.0, dot)))
        theta = theta_0 * t
        sin_theta = math.sin(theta)
        sin_theta_0 = math.sin(theta_0)
        s0 = math.cos(theta) - dot * sin_theta / sin_theta_0
        s1 = sin_theta / sin_theta_0
        return Quaternion(
            s0 * qa.x + s1 * qb.x,
            s0 * qa.y + s1 * qb.y,
            s0 * qa.z + s1 * qb.z,
            s0 * qa.w + s1 * qb.w,
        ).normalized()


class Matrix4:
    """Row-major 4x4 transformation matrix with OpenGL column-major upload helper."""

    __slots__ = ("_m",)

    def __init__(self, data=None):
        if data is None:
            self._m = np.eye(4, dtype=np.float64)
        elif isinstance(data, Matrix4):
            self._m = data._m.copy()
        else:
            arr = np.asarray(data, dtype=np.float64)
            if arr.shape != (4, 4):
                raise ValueError(f"Matrix4 requires shape (4, 4), got {arr.shape}")
            self._m = arr.copy()

    def __repr__(self) -> str:
        return f"Matrix4({self._m.tolist()})"

    def __eq__(self, other) -> bool:
        if isinstance(other, Matrix4):
            return bool(np.allclose(self._m, other._m, atol=1e-9))
        return NotImplemented

    def copy(self) -> "Matrix4":
        return Matrix4(self._m)

    def __mul__(self, other):
        if isinstance(other, Matrix4):
            return Matrix4(self._m @ other._m)
        if isinstance(other, Vector3):
            return self.transform_point(other)
        return NotImplemented

    def transform_point(self, v: Vector3) -> Vector3:
        x = self._m[0, 0] * v.x + self._m[0, 1] * v.y + self._m[0, 2] * v.z + self._m[0, 3]
        y = self._m[1, 0] * v.x + self._m[1, 1] * v.y + self._m[1, 2] * v.z + self._m[1, 3]
        z = self._m[2, 0] * v.x + self._m[2, 1] * v.y + self._m[2, 2] * v.z + self._m[2, 3]
        w = self._m[3, 0] * v.x + self._m[3, 1] * v.y + self._m[3, 2] * v.z + self._m[3, 3]
        if w != 0.0 and w != 1.0:
            inv_w = 1.0 / w
            return Vector3(x * inv_w, y * inv_w, z * inv_w)
        return Vector3(x, y, z)

    def transform_direction(self, v: Vector3) -> Vector3:
        return Vector3(
            self._m[0, 0] * v.x + self._m[0, 1] * v.y + self._m[0, 2] * v.z,
            self._m[1, 0] * v.x + self._m[1, 1] * v.y + self._m[1, 2] * v.z,
            self._m[2, 0] * v.x + self._m[2, 1] * v.y + self._m[2, 2] * v.z,
        )

    def inverse(self) -> "Matrix4":
        return Matrix4(np.linalg.inv(self._m))

    def transposed(self) -> "Matrix4":
        return Matrix4(self._m.T)

    def to_quaternion(self) -> "Quaternion":
        """Extract rotation as a quaternion. Assumes the upper 3x3 is rotation*scale."""
        m = self._m
        # Normalize basis columns to remove scale before extraction
        sx = math.sqrt(float(m[0, 0]) ** 2 + float(m[1, 0]) ** 2 + float(m[2, 0]) ** 2)
        sy = math.sqrt(float(m[0, 1]) ** 2 + float(m[1, 1]) ** 2 + float(m[2, 1]) ** 2)
        sz = math.sqrt(float(m[0, 2]) ** 2 + float(m[1, 2]) ** 2 + float(m[2, 2]) ** 2)
        if sx < 1e-12 or sy < 1e-12 or sz < 1e-12:
            return Quaternion.identity()
        r00, r01, r02 = m[0, 0] / sx, m[0, 1] / sy, m[0, 2] / sz
        r10, r11, r12 = m[1, 0] / sx, m[1, 1] / sy, m[1, 2] / sz
        r20, r21, r22 = m[2, 0] / sx, m[2, 1] / sy, m[2, 2] / sz
        trace = r00 + r11 + r22
        if trace > 0.0:
            s = math.sqrt(trace + 1.0) * 2.0
            w = 0.25 * s
            x = (r21 - r12) / s
            y = (r02 - r20) / s
            z = (r10 - r01) / s
        elif r00 > r11 and r00 > r22:
            s = math.sqrt(1.0 + r00 - r11 - r22) * 2.0
            w = (r21 - r12) / s
            x = 0.25 * s
            y = (r01 + r10) / s
            z = (r02 + r20) / s
        elif r11 > r22:
            s = math.sqrt(1.0 + r11 - r00 - r22) * 2.0
            w = (r02 - r20) / s
            x = (r01 + r10) / s
            y = 0.25 * s
            z = (r12 + r21) / s
        else:
            s = math.sqrt(1.0 + r22 - r00 - r11) * 2.0
            w = (r10 - r01) / s
            x = (r02 + r20) / s
            y = (r12 + r21) / s
            z = 0.25 * s
        return Quaternion(x, y, z, w).normalized()

    def to_scale(self) -> "Vector3":
        """Extract per-axis scale as the norms of the basis columns."""
        m = self._m
        return Vector3(
            math.sqrt(float(m[0, 0]) ** 2 + float(m[1, 0]) ** 2 + float(m[2, 0]) ** 2),
            math.sqrt(float(m[0, 1]) ** 2 + float(m[1, 1]) ** 2 + float(m[2, 1]) ** 2),
            math.sqrt(float(m[0, 2]) ** 2 + float(m[1, 2]) ** 2 + float(m[2, 2]) ** 2),
        )

    def to_gl_bytes(self) -> bytes:
        """Return column-major float32 bytes for OpenGL/moderngl mat4 uniforms."""
        return np.ascontiguousarray(self._m.T, dtype=np.float32).tobytes()

    @classmethod
    def identity(cls) -> "Matrix4":
        return cls()

    @classmethod
    def translation(cls, x: float, y: float, z: float) -> "Matrix4":
        m = np.eye(4, dtype=np.float64)
        m[0, 3] = float(x)
        m[1, 3] = float(y)
        m[2, 3] = float(z)
        return cls(m)

    @classmethod
    def scaling(cls, sx: float, sy: float, sz: float) -> "Matrix4":
        m = np.eye(4, dtype=np.float64)
        m[0, 0] = float(sx)
        m[1, 1] = float(sy)
        m[2, 2] = float(sz)
        return cls(m)

    @classmethod
    def from_trs(cls, position: Vector3, rotation: Quaternion, scale: Vector3) -> "Matrix4":
        mat = rotation.to_matrix4()._m
        mat[0, 0] *= scale.x
        mat[1, 0] *= scale.x
        mat[2, 0] *= scale.x
        mat[0, 1] *= scale.y
        mat[1, 1] *= scale.y
        mat[2, 1] *= scale.y
        mat[0, 2] *= scale.z
        mat[1, 2] *= scale.z
        mat[2, 2] *= scale.z
        mat[0, 3] = position.x
        mat[1, 3] = position.y
        mat[2, 3] = position.z
        return cls(mat)

    @classmethod
    def perspective(cls, fov_deg: float, aspect: float, near: float, far: float) -> "Matrix4":
        aspect = max(1e-6, float(aspect))
        near = max(1e-5, float(near))
        far = max(near + 1e-4, float(far))
        f = 1.0 / math.tan(math.radians(max(1.0, min(179.0, float(fov_deg)))) * 0.5)
        nf = 1.0 / (near - far)
        m = np.zeros((4, 4), dtype=np.float64)
        m[0, 0] = f / aspect
        m[1, 1] = f
        m[2, 2] = (far + near) * nf
        m[2, 3] = (2.0 * far * near) * nf
        m[3, 2] = -1.0
        return cls(m)

    @classmethod
    def orthographic(
        cls, left: float, right: float, bottom: float, top: float, near: float, far: float
    ) -> "Matrix4":
        rl = right - left if right != left else 1e-6
        tb = top - bottom if top != bottom else 1e-6
        fn = far - near if far != near else 1e-6
        m = np.zeros((4, 4), dtype=np.float64)
        m[0, 0] = 2.0 / rl
        m[1, 1] = 2.0 / tb
        m[2, 2] = -2.0 / fn
        m[0, 3] = -(right + left) / rl
        m[1, 3] = -(top + bottom) / tb
        m[2, 3] = -(far + near) / fn
        m[3, 3] = 1.0
        return cls(m)

    @classmethod
    def look_at(cls, eye: Vector3, target: Vector3, up: Vector3 | None = None) -> "Matrix4":
        if up is None:
            up = Vector3.up()
        f = (target - eye).normalize()
        if f.sqr_magnitude() == 0.0:
            f = Vector3.forward()
        s = f.cross(up).normalize()
        if s.sqr_magnitude() == 0.0:
            # eye-target is parallel to up; pick an orthogonal fallback up
            fallback_up = Vector3(0.0, 0.0, 1.0) if abs(f.y) > 0.9 else Vector3.up()
            s = f.cross(fallback_up).normalize()
        u = s.cross(f)
        m = np.array(
            [
                [s.x, s.y, s.z, -s.dot(eye)],
                [u.x, u.y, u.z, -u.dot(eye)],
                [-f.x, -f.y, -f.z, f.dot(eye)],
                [0.0, 0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
        return cls(m)

    @staticmethod
    def project_to_screen(
        world_pos: Vector3,
        view: "Matrix4",
        proj: "Matrix4",
        width: int,
        height: int,
    ) -> tuple[float, float, float] | None:
        """Project a world-space point to top-left screen pixels (sx, sy, ndc_z), or None if behind camera."""
        vp = proj._m @ view._m
        vec = np.array([world_pos.x, world_pos.y, world_pos.z, 1.0], dtype=np.float64)
        clip = vp @ vec
        w = float(clip[3])
        if w <= 1e-6:
            return None
        inv_w = 1.0 / w
        ndc_x = float(clip[0]) * inv_w
        ndc_y = float(clip[1]) * inv_w
        ndc_z = float(clip[2]) * inv_w
        sx = (ndc_x * 0.5 + 0.5) * max(1, int(width))
        sy = (1.0 - (ndc_y * 0.5 + 0.5)) * max(1, int(height))
        return (sx, sy, ndc_z)

    @staticmethod
    def screen_to_ray(
        sx: float,
        sy: float,
        width: int,
        height: int,
        view: "Matrix4",
        proj: "Matrix4",
    ) -> "Ray":
        """Build a world-space Ray from top-left screen coordinates (sx, sy)."""
        w = max(1.0, float(width))
        h = max(1.0, float(height))
        ndc_x = (2.0 * float(sx) / w) - 1.0
        ndc_y = 1.0 - (2.0 * float(sy) / h)
        inv_vp = np.linalg.inv(proj._m @ view._m)

        near_clip = inv_vp @ np.array([ndc_x, ndc_y, -1.0, 1.0], dtype=np.float64)
        far_clip = inv_vp @ np.array([ndc_x, ndc_y, 1.0, 1.0], dtype=np.float64)
        near_w = near_clip[3] if abs(near_clip[3]) > 1e-9 else 1.0
        far_w = far_clip[3] if abs(far_clip[3]) > 1e-9 else 1.0
        origin = Vector3(
            float(near_clip[0] / near_w),
            float(near_clip[1] / near_w),
            float(near_clip[2] / near_w),
        )
        far_pt = Vector3(
            float(far_clip[0] / far_w),
            float(far_clip[1] / far_w),
            float(far_clip[2] / far_w),
        )
        direction = (far_pt - origin).normalize()
        return Ray(origin, direction)


class Ray:
    """3D ray defined by an origin and normalized direction."""

    __slots__ = ("origin", "direction")

    def __init__(self, origin: Vector3, direction: Vector3):
        self.origin = origin.copy()
        d = direction.normalize()
        self.direction = d if d.sqr_magnitude() > 0.0 else Vector3.forward()

    def point_at(self, t: float) -> Vector3:
        return self.origin + (self.direction * float(t))

    def intersect_plane(self, plane_point: Vector3, plane_normal: Vector3) -> float | None:
        denom = self.direction.dot(plane_normal)
        if abs(denom) < 1e-7:
            return None
        t = (plane_point - self.origin).dot(plane_normal) / denom
        return t if t >= 0.0 else None

    def intersect_aabb(self, bmin: Vector3, bmax: Vector3) -> float | None:
        return self._intersect_aabb_raw(self.origin, self.direction, bmin, bmax)

    def intersect_obb(
        self,
        world_matrix: Matrix4,
        half_extents: Vector3 | None = None,
    ) -> float | None:
        """Intersect this world-space ray with an oriented box centered at local origin."""
        if half_extents is None:
            half_extents = Vector3(0.5, 0.5, 0.5)
        try:
            inv_m = world_matrix.inverse()
        except np.linalg.LinAlgError:
            return None
        local_origin = inv_m.transform_point(self.origin)
        local_dir = inv_m.transform_direction(self.direction)
        bmin = Vector3(-abs(half_extents.x), -abs(half_extents.y), -abs(half_extents.z))
        bmax = Vector3(abs(half_extents.x), abs(half_extents.y), abs(half_extents.z))
        return self._intersect_aabb_raw(local_origin, local_dir, bmin, bmax)

    @staticmethod
    def _intersect_aabb_raw(
        origin: Vector3,
        direction: Vector3,
        bmin: Vector3,
        bmax: Vector3,
    ) -> float | None:
        tmin = -float("inf")
        tmax = float("inf")
        for o, d, mn, mx in (
            (origin.x, direction.x, bmin.x, bmax.x),
            (origin.y, direction.y, bmin.y, bmax.y),
            (origin.z, direction.z, bmin.z, bmax.z),
        ):
            if abs(d) < 1e-9:
                if o < mn or o > mx:
                    return None
            else:
                inv_d = 1.0 / d
                t1 = (mn - o) * inv_d
                t2 = (mx - o) * inv_d
                if t1 > t2:
                    t1, t2 = t2, t1
                tmin = max(tmin, t1)
                tmax = min(tmax, t2)
                if tmin > tmax:
                    return None
        if tmax < 0.0:
            return None
        return max(0.0, tmin)

    def closest_point_on_line(
        self, line_origin: Vector3, line_dir: Vector3
    ) -> tuple[float, float] | None:
        """Return (t_ray, t_line) for the closest points between this ray and an infinite 3D line."""
        u = self.direction
        v = line_dir.normalize()
        w = self.origin - line_origin
        a = u.dot(u)
        b = u.dot(v)
        c = v.dot(v)
        d = u.dot(w)
        e = v.dot(w)
        denom = a * c - b * b
        if abs(denom) < 1e-8:
            return None
        t_ray = (b * e - c * d) / denom
        t_line = (a * e - b * d) / denom
        return (t_ray, t_line)
