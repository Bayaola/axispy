"""3D math primitives (Vector3, Quaternion, Matrix4) for AxisPy."""
from __future__ import annotations

import math
import struct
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
        x, y, z, w = q.x, q.y, q.z, q.w
        xx, yy, zz = x * x, y * y, z * z
        xy, xz, yz = x * y, x * z, y * z
        wx, wy, wz = w * x, w * y, w * z
        m12 = 2.0 * (yz - wx)
        # For R = Ry(yaw) * Rx(pitch) * Rz(roll), m[1, 2] = -sin(pitch)
        sin_p = max(-1.0, min(1.0, -m12))
        pitch = math.asin(sin_p)
        if abs(sin_p) < 0.999999:
            m02 = 2.0 * (xz + wy)
            m22 = 1.0 - 2.0 * (xx + yy)
            m10 = 2.0 * (xy + wz)
            m11 = 1.0 - 2.0 * (xx + zz)
            yaw = math.atan2(m02, m22)
            roll = math.atan2(m10, m11)
        else:
            m20 = 2.0 * (xz - wy)
            m00 = 1.0 - 2.0 * (yy + zz)
            yaw = math.atan2(-m20, m00)
            roll = 0.0
        return (math.degrees(pitch), math.degrees(yaw), math.degrees(roll))

    def to_matrix4(self) -> "Matrix4":
        q = self.normalized()
        x, y, z, w = q.x, q.y, q.z, q.w
        xx, yy, zz = x * x, y * y, z * z
        xy, xz, yz = x * y, x * z, y * z
        wx, wy, wz = w * x, w * y, w * z
        return Matrix4._from_list([
            1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy), 0.0,
            2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx), 0.0,
            2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy), 0.0,
            0.0, 0.0, 0.0, 1.0,
        ])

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


_IDENTITY_16 = (
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
)
_GL_STRUCT_16F = struct.Struct("<16f")


class Matrix4:
    """Row-major 4x4 transformation matrix with OpenGL column-major upload helper."""

    __slots__ = ("_d", "_np_cache")

    def __init__(self, data=None):
        self._np_cache = None
        if data is None:
            self._d = list(_IDENTITY_16)
        elif isinstance(data, Matrix4):
            self._d = data._d.copy()
        elif isinstance(data, (list, tuple)) and len(data) == 16 and not isinstance(data[0], (list, tuple)):
            self._d = [float(x) for x in data]
        else:
            arr = np.asarray(data, dtype=np.float64)
            if arr.shape != (4, 4):
                raise ValueError(f"Matrix4 requires shape (4, 4), got {arr.shape}")
            self._d = [float(x) for x in arr.ravel()]

    @classmethod
    def _from_list(cls, d: list[float]) -> "Matrix4":
        obj = cls.__new__(cls)
        obj._d = d
        obj._np_cache = None
        return obj

    @property
    def _m(self) -> np.ndarray:
        cache = self._np_cache
        if cache is None:
            d = self._d
            cache = np.array(
                [
                    [d[0], d[1], d[2], d[3]],
                    [d[4], d[5], d[6], d[7]],
                    [d[8], d[9], d[10], d[11]],
                    [d[12], d[13], d[14], d[15]],
                ],
                dtype=np.float64,
            )
            self._np_cache = cache
        return cache

    def __repr__(self) -> str:
        d = self._d
        rows = [d[0:4], d[4:8], d[8:12], d[12:16]]
        return f"Matrix4({rows})"

    def __eq__(self, other) -> bool:
        if isinstance(other, Matrix4):
            a = self._d
            b = other._d
            for i in range(16):
                if abs(a[i] - b[i]) > 1e-9 + 1e-8 * abs(b[i]):
                    return False
            return True
        return NotImplemented

    def copy(self) -> "Matrix4":
        return Matrix4._from_list(self._d.copy())

    def __mul__(self, other):
        if isinstance(other, Matrix4):
            a = self._d
            b = other._d
            return Matrix4._from_list([
                a[0]*b[0]  + a[1]*b[4]  + a[2]*b[8]   + a[3]*b[12],
                a[0]*b[1]  + a[1]*b[5]  + a[2]*b[9]   + a[3]*b[13],
                a[0]*b[2]  + a[1]*b[6]  + a[2]*b[10]  + a[3]*b[14],
                a[0]*b[3]  + a[1]*b[7]  + a[2]*b[11]  + a[3]*b[15],

                a[4]*b[0]  + a[5]*b[4]  + a[6]*b[8]   + a[7]*b[12],
                a[4]*b[1]  + a[5]*b[5]  + a[6]*b[9]   + a[7]*b[13],
                a[4]*b[2]  + a[5]*b[6]  + a[6]*b[10]  + a[7]*b[14],
                a[4]*b[3]  + a[5]*b[7]  + a[6]*b[11]  + a[7]*b[15],

                a[8]*b[0]  + a[9]*b[4]  + a[10]*b[8]  + a[11]*b[12],
                a[8]*b[1]  + a[9]*b[5]  + a[10]*b[9]  + a[11]*b[13],
                a[8]*b[2]  + a[9]*b[6]  + a[10]*b[10] + a[11]*b[14],
                a[8]*b[3]  + a[9]*b[7]  + a[10]*b[11] + a[11]*b[15],

                a[12]*b[0] + a[13]*b[4] + a[14]*b[8]  + a[15]*b[12],
                a[12]*b[1] + a[13]*b[5] + a[14]*b[9]  + a[15]*b[13],
                a[12]*b[2] + a[13]*b[6] + a[14]*b[10] + a[15]*b[14],
                a[12]*b[3] + a[13]*b[7] + a[14]*b[11] + a[15]*b[15],
            ])
        if isinstance(other, Vector3):
            return self.transform_point(other)
        return NotImplemented

    def transform_point(self, v: Vector3) -> Vector3:
        d = self._d
        vx, vy, vz = v.x, v.y, v.z
        x = d[0] * vx + d[1] * vy + d[2] * vz + d[3]
        y = d[4] * vx + d[5] * vy + d[6] * vz + d[7]
        z = d[8] * vx + d[9] * vy + d[10] * vz + d[11]
        w = d[12] * vx + d[13] * vy + d[14] * vz + d[15]
        if w != 0.0 and w != 1.0:
            inv_w = 1.0 / w
            return Vector3(x * inv_w, y * inv_w, z * inv_w)
        return Vector3(x, y, z)

    def transform_direction(self, v: Vector3) -> Vector3:
        d = self._d
        vx, vy, vz = v.x, v.y, v.z
        return Vector3(
            d[0] * vx + d[1] * vy + d[2] * vz,
            d[4] * vx + d[5] * vy + d[6] * vz,
            d[8] * vx + d[9] * vy + d[10] * vz,
        )

    def inverse(self) -> "Matrix4":
        m = self._d
        m00, m01, m02, m03 = m[0], m[1], m[2], m[3]
        m10, m11, m12, m13 = m[4], m[5], m[6], m[7]
        m20, m21, m22, m23 = m[8], m[9], m[10], m[11]
        m30, m31, m32, m33 = m[12], m[13], m[14], m[15]

        b00 = m00 * m11 - m01 * m10
        b01 = m00 * m12 - m02 * m10
        b02 = m00 * m13 - m03 * m10
        b03 = m01 * m12 - m02 * m11
        b04 = m01 * m13 - m03 * m11
        b05 = m02 * m13 - m03 * m12
        b06 = m20 * m31 - m21 * m30
        b07 = m20 * m32 - m22 * m30
        b08 = m20 * m33 - m23 * m30
        b09 = m21 * m32 - m22 * m31
        b10 = m21 * m33 - m23 * m31
        b11 = m22 * m33 - m23 * m32

        det = b00 * b11 - b01 * b10 + b02 * b09 + b03 * b08 - b04 * b07 + b05 * b06
        if abs(det) < 1e-18:
            return Matrix4(np.linalg.inv(self._m))
        inv_det = 1.0 / det
        return Matrix4._from_list([
            (m11 * b11 - m12 * b10 + m13 * b09) * inv_det,
            (m02 * b10 - m01 * b11 - m03 * b09) * inv_det,
            (m31 * b05 - m32 * b04 + m33 * b03) * inv_det,
            (m22 * b04 - m21 * b05 - m23 * b03) * inv_det,
            (m12 * b08 - m10 * b11 - m13 * b07) * inv_det,
            (m00 * b11 - m02 * b08 + m03 * b07) * inv_det,
            (m32 * b02 - m30 * b05 - m33 * b01) * inv_det,
            (m20 * b05 - m22 * b02 + m23 * b01) * inv_det,
            (m10 * b10 - m11 * b08 + m13 * b06) * inv_det,
            (m01 * b08 - m00 * b10 - m03 * b06) * inv_det,
            (m30 * b04 - m31 * b02 + m33 * b00) * inv_det,
            (m21 * b02 - m20 * b04 - m23 * b00) * inv_det,
            (m11 * b07 - m10 * b09 - m12 * b06) * inv_det,
            (m00 * b09 - m01 * b07 + m02 * b06) * inv_det,
            (m31 * b01 - m30 * b03 - m32 * b00) * inv_det,
            (m20 * b03 - m21 * b01 + m22 * b00) * inv_det,
        ])

    def transposed(self) -> "Matrix4":
        d = self._d
        return Matrix4._from_list([
            d[0], d[4], d[8], d[12],
            d[1], d[5], d[9], d[13],
            d[2], d[6], d[10], d[14],
            d[3], d[7], d[11], d[15],
        ])

    def to_quaternion(self) -> "Quaternion":
        """Extract rotation as a quaternion. Assumes the upper 3x3 is rotation*scale."""
        d = self._d
        d0, d1, d2 = d[0], d[1], d[2]
        d4, d5, d6 = d[4], d[5], d[6]
        d8, d9, d10 = d[8], d[9], d[10]
        sx = math.sqrt(d0 * d0 + d4 * d4 + d8 * d8)
        sy = math.sqrt(d1 * d1 + d5 * d5 + d9 * d9)
        sz = math.sqrt(d2 * d2 + d6 * d6 + d10 * d10)
        if sx < 1e-12 or sy < 1e-12 or sz < 1e-12:
            return Quaternion.identity()
        r00, r01, r02 = d0 / sx, d1 / sy, d2 / sz
        r10, r11, r12 = d4 / sx, d5 / sy, d6 / sz
        r20, r21, r22 = d8 / sx, d9 / sy, d10 / sz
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
        d = self._d
        return Vector3(
            math.sqrt(d[0] * d[0] + d[4] * d[4] + d[8] * d[8]),
            math.sqrt(d[1] * d[1] + d[5] * d[5] + d[9] * d[9]),
            math.sqrt(d[2] * d[2] + d[6] * d[6] + d[10] * d[10]),
        )

    def to_gl_bytes(self) -> bytes:
        """Return column-major float32 bytes for OpenGL/moderngl mat4 uniforms."""
        d = self._d
        return _GL_STRUCT_16F.pack(
            d[0], d[4], d[8], d[12],
            d[1], d[5], d[9], d[13],
            d[2], d[6], d[10], d[14],
            d[3], d[7], d[11], d[15],
        )

    @classmethod
    def identity(cls) -> "Matrix4":
        return cls._from_list(list(_IDENTITY_16))

    @classmethod
    def translation(cls, x: float, y: float, z: float) -> "Matrix4":
        return cls._from_list([
            1.0, 0.0, 0.0, float(x),
            0.0, 1.0, 0.0, float(y),
            0.0, 0.0, 1.0, float(z),
            0.0, 0.0, 0.0, 1.0,
        ])

    @classmethod
    def scaling(cls, sx: float, sy: float, sz: float) -> "Matrix4":
        return cls._from_list([
            float(sx), 0.0, 0.0, 0.0,
            0.0, float(sy), 0.0, 0.0,
            0.0, 0.0, float(sz), 0.0,
            0.0, 0.0, 0.0, 1.0,
        ])

    @classmethod
    def from_trs(cls, position: Vector3, rotation: Quaternion, scale: Vector3) -> "Matrix4":
        q = rotation.normalized()
        qx, qy, qz, qw = q.x, q.y, q.z, q.w
        xx, yy, zz = qx * qx, qy * qy, qz * qz
        xy, xz, yz = qx * qy, qx * qz, qy * qz
        wx, wy, wz = qw * qx, qw * qy, qw * qz
        sx, sy, sz = scale.x, scale.y, scale.z
        return cls._from_list([
            (1.0 - 2.0 * (yy + zz)) * sx, (2.0 * (xy - wz)) * sy, (2.0 * (xz + wy)) * sz, position.x,
            (2.0 * (xy + wz)) * sx, (1.0 - 2.0 * (xx + zz)) * sy, (2.0 * (yz - wx)) * sz, position.y,
            (2.0 * (xz - wy)) * sx, (2.0 * (yz + wx)) * sy, (1.0 - 2.0 * (xx + yy)) * sz, position.z,
            0.0, 0.0, 0.0, 1.0,
        ])

    @classmethod
    def perspective(cls, fov_deg: float, aspect: float, near: float, far: float) -> "Matrix4":
        aspect = max(1e-6, float(aspect))
        near = max(1e-5, float(near))
        far = max(near + 1e-4, float(far))
        f = 1.0 / math.tan(math.radians(max(1.0, min(179.0, float(fov_deg)))) * 0.5)
        nf = 1.0 / (near - far)
        return cls._from_list([
            f / aspect, 0.0, 0.0, 0.0,
            0.0, f, 0.0, 0.0,
            0.0, 0.0, (far + near) * nf, (2.0 * far * near) * nf,
            0.0, 0.0, -1.0, 0.0,
        ])

    @classmethod
    def orthographic(
        cls, left: float, right: float, bottom: float, top: float, near: float, far: float
    ) -> "Matrix4":
        rl = right - left if right != left else 1e-6
        tb = top - bottom if top != bottom else 1e-6
        fn = far - near if far != near else 1e-6
        return cls._from_list([
            2.0 / rl, 0.0, 0.0, -(right + left) / rl,
            0.0, 2.0 / tb, 0.0, -(top + bottom) / tb,
            0.0, 0.0, -2.0 / fn, -(far + near) / fn,
            0.0, 0.0, 0.0, 1.0,
        ])

    @classmethod
    def look_at(cls, eye: Vector3, target: Vector3, up: Vector3 | None = None) -> "Matrix4":
        if up is None:
            up = Vector3.up()
        f = (target - eye).normalize()
        if f.sqr_magnitude() == 0.0:
            f = Vector3.forward()
        s = f.cross(up).normalize()
        if s.sqr_magnitude() == 0.0:
            fallback_up = Vector3(0.0, 0.0, 1.0) if abs(f.y) > 0.9 else Vector3.up()
            s = f.cross(fallback_up).normalize()
        u = s.cross(f)
        return cls._from_list([
            s.x, s.y, s.z, -s.dot(eye),
            u.x, u.y, u.z, -u.dot(eye),
            -f.x, -f.y, -f.z, f.dot(eye),
            0.0, 0.0, 0.0, 1.0,
        ])

    @staticmethod
    def project_to_screen(
        world_pos: Vector3,
        view: "Matrix4",
        proj: "Matrix4",
        width: int,
        height: int,
    ) -> tuple[float, float, float] | None:
        """Project a world-space point to top-left screen pixels (sx, sy, ndc_z), or None if behind camera."""
        vp = (proj * view)._d
        vx, vy, vz = world_pos.x, world_pos.y, world_pos.z
        cx = vp[0] * vx + vp[1] * vy + vp[2] * vz + vp[3]
        cy = vp[4] * vx + vp[5] * vy + vp[6] * vz + vp[7]
        cz = vp[8] * vx + vp[9] * vy + vp[10] * vz + vp[11]
        w = vp[12] * vx + vp[13] * vy + vp[14] * vz + vp[15]
        if w <= 1e-6:
            return None
        inv_w = 1.0 / w
        ndc_x = cx * inv_w
        ndc_y = cy * inv_w
        ndc_z = cz * inv_w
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
        d = (proj * view).inverse()._d

        def _unproject(ndc_z: float) -> Vector3:
            ux = d[0] * ndc_x + d[1] * ndc_y + d[2] * ndc_z + d[3]
            uy = d[4] * ndc_x + d[5] * ndc_y + d[6] * ndc_z + d[7]
            uz = d[8] * ndc_x + d[9] * ndc_y + d[10] * ndc_z + d[11]
            uw = d[12] * ndc_x + d[13] * ndc_y + d[14] * ndc_z + d[15]
            inv_w = 1.0 / uw if abs(uw) > 1e-9 else 1.0
            return Vector3(ux * inv_w, uy * inv_w, uz * inv_w)

        origin = _unproject(-1.0)
        far_pt = _unproject(1.0)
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
