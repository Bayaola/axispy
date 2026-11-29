"""3D collider components for Physics3DSystem."""
from __future__ import annotations

from core.ecs import Component
from core.math3d import Vector3


def _coerce_vec3(value, default: float = 0.0) -> Vector3:
    if isinstance(value, Vector3):
        return value.copy()
    if hasattr(value, "__len__"):
        if len(value) == 3:
            return Vector3(value[0], value[1], value[2])
        if len(value) == 2:
            return Vector3(value[0], value[1], 0.0)
    if value is None:
        return Vector3(default, default, default)
    return Vector3(float(value), float(value), float(value))


class _Collider3DBase(Component):
    def __init__(self, offset=None, is_trigger: bool = False,
                 category_mask: int = 1, collision_mask: int = 0xFFFFFFFF):
        self.entity = None
        self.offset = _coerce_vec3(offset, 0.0)
        self.is_trigger = bool(is_trigger)
        self.category_mask = int(category_mask)
        self.collision_mask = int(collision_mask)


class BoxCollider3D(_Collider3DBase):
    """Oriented box collider. ``size`` is the full extent along local X/Y/Z."""

    def __init__(self, size=None, offset=None, is_trigger: bool = False,
                 category_mask: int = 1, collision_mask: int = 0xFFFFFFFF):
        super().__init__(offset=offset, is_trigger=is_trigger,
                         category_mask=category_mask, collision_mask=collision_mask)
        self.size = _coerce_vec3(size, 1.0)

    @property
    def half_extents(self) -> Vector3:
        return Vector3(abs(self.size.x) * 0.5, abs(self.size.y) * 0.5, abs(self.size.z) * 0.5)


class SphereCollider3D(_Collider3DBase):
    def __init__(self, radius: float = 0.5, offset=None, is_trigger: bool = False,
                 category_mask: int = 1, collision_mask: int = 0xFFFFFFFF):
        super().__init__(offset=offset, is_trigger=is_trigger,
                         category_mask=category_mask, collision_mask=collision_mask)
        self.radius = max(0.0, float(radius))


class CapsuleCollider3D(_Collider3DBase):
    """Capsule defined by ``height`` (cylinder mid-section length) and ``radius``.

    ``axis`` selects the local axis the capsule is aligned to: "x", "y" or "z".
    """

    VALID_AXES = ("x", "y", "z")

    def __init__(self, radius: float = 0.5, height: float = 1.0, axis: str = "y",
                 offset=None, is_trigger: bool = False,
                 category_mask: int = 1, collision_mask: int = 0xFFFFFFFF):
        super().__init__(offset=offset, is_trigger=is_trigger,
                         category_mask=category_mask, collision_mask=collision_mask)
        self.radius = max(0.0, float(radius))
        self.height = max(0.0, float(height))
        self.axis = str(axis).lower() if str(axis).lower() in self.VALID_AXES else "y"


class MeshCollider3D(_Collider3DBase):
    """Collider for mesh assets, approximated by an oriented box.

    When ``use_mesh_bounds`` is True and ``mesh_path`` points to a Wavefront
    .obj file, bounds are derived from the mesh vertices; otherwise
    ``half_extents`` is used directly. Triangle-accurate narrowphase is
    planned for a later milestone.
    """

    def __init__(self, mesh_path: str | None = None, half_extents=None,
                 use_mesh_bounds: bool = True, offset=None, is_trigger: bool = False,
                 category_mask: int = 1, collision_mask: int = 0xFFFFFFFF):
        super().__init__(offset=offset, is_trigger=is_trigger,
                         category_mask=category_mask, collision_mask=collision_mask)
        self.mesh_path = mesh_path
        self.half_extents = _coerce_vec3(half_extents, 0.5)
        self.use_mesh_bounds = bool(use_mesh_bounds)
