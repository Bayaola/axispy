import math
from core.ecs import Component
from core.vector import Vector2


class BoxCollider2D(Component):
    def __init__(
        self,
        width: float = None,
        height: float = None,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        is_trigger: bool = False,
        category_mask: int = 1,
        collision_mask: int = 0xFFFFFFFF,
        rotation: float = 0.0
    ):
        self.entity = None
        self.width = width
        self.height = height
        self.offset = Vector2(offset_x, offset_y)
        self.is_trigger = is_trigger
        self.category_mask = category_mask
        self.collision_mask = collision_mask
        self.rotation = float(rotation)

    @property
    def offset_x(self):
        return self.offset.x

    @offset_x.setter
    def offset_x(self, value):
        self.offset.x = value

    @property
    def offset_y(self):
        return self.offset.y

    @offset_y.setter
    def offset_y(self, value):
        self.offset.y = value


class CircleCollider2D(Component):
    def __init__(
        self,
        radius: float = None,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        is_trigger: bool = False,
        category_mask: int = 1,
        collision_mask: int = 0xFFFFFFFF,
        rotation: float = 0.0
    ):
        self.entity = None
        self.radius = radius
        self.offset = Vector2(offset_x, offset_y)
        self.is_trigger = is_trigger
        self.category_mask = category_mask
        self.collision_mask = collision_mask
        self.rotation = float(rotation)

    @property
    def offset_x(self):
        return self.offset.x

    @offset_x.setter
    def offset_x(self, value):
        self.offset.x = value

    @property
    def offset_y(self):
        return self.offset.y

    @offset_y.setter
    def offset_y(self, value):
        self.offset.y = value


class PolygonCollider2D(Component):
    def __init__(
        self,
        points: list | None = None,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        rotation: float = 0.0,
        is_trigger: bool = False,
        category_mask: int = 1,
        collision_mask: int = 0xFFFFFFFF
    ):
        self.entity = None
        if points is None or len(points) < 3:
            points = [(-25.0, -25.0), (25.0, -25.0), (0.0, 25.0)]
        self.points = points
        self.offset = Vector2(offset_x, offset_y)
        self.is_trigger = is_trigger
        self.category_mask = category_mask
        self.collision_mask = collision_mask
        self.rotation = float(rotation)

    @property
    def points(self):
        return self._points

    @points.setter
    def points(self, value):
        raw_points = value or []
        converted = []
        for point in raw_points:
            if isinstance(point, Vector2):
                converted.append(Vector2(float(point.x), float(point.y)))
            else:
                converted.append(Vector2(float(point[0]), float(point[1])))
        if len(converted) < 3:
            converted = [Vector2(-25.0, -25.0), Vector2(25.0, -25.0), Vector2(0.0, 25.0)]
        self._points = converted

    @property
    def offset_x(self):
        return self.offset.x

    @offset_x.setter
    def offset_x(self, value):
        self.offset.x = value

    @property
    def offset_y(self):
        return self.offset.y

    @offset_y.setter
    def offset_y(self, value):
        self.offset.y = value

    def get_world_points(self, transform) -> list[Vector2]:
        """Return polygon vertices transformed to world space with scale, rotation, and offset."""
        if not self._points or transform is None:
            return []
        scale_x = float(getattr(transform, "scale_x", 1.0))
        scale_y = float(getattr(transform, "scale_y", 1.0))
        center_x = float(transform.x) + float(self.offset.x)
        center_y = float(transform.y) + float(self.offset.y)
        total_rot = (float(getattr(transform, "rotation", 0.0)) + float(self.rotation)) % 360.0
        if abs(total_rot) < 0.001 or abs(total_rot - 360.0) < 0.001:
            return [
                Vector2(center_x + (point.x * scale_x), center_y + (point.y * scale_y))
                for point in self._points
            ]
        rad = math.radians(total_rot)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        world_points = []
        for point in self._points:
            sx = point.x * scale_x
            sy = point.y * scale_y
            rx = (sx * cos_a) - (sy * sin_a)
            ry = (sx * sin_a) + (sy * cos_a)
            world_points.append(Vector2(center_x + rx, center_y + ry))
        return world_points

    def world_to_local_point(self, transform, world_x: float, world_y: float) -> Vector2:
        """Inverse of get_world_points: map a world-space coordinate to collider-local space."""
        dx = float(world_x) - float(transform.x) - float(self.offset.x)
        dy = float(world_y) - float(transform.y) - float(self.offset.y)
        total_rot = (float(getattr(transform, "rotation", 0.0)) + float(self.rotation)) % 360.0
        if not (abs(total_rot) < 0.001 or abs(total_rot - 360.0) < 0.001):
            rad = math.radians(total_rot)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
            lx = (dx * cos_a) + (dy * sin_a)
            ly = (-dx * sin_a) + (dy * cos_a)
        else:
            lx, ly = dx, dy
        scale_x = float(getattr(transform, "scale_x", 1.0))
        scale_y = float(getattr(transform, "scale_y", 1.0))
        local_x = (lx / scale_x) if abs(scale_x) > 1e-8 else lx
        local_y = (ly / scale_y) if abs(scale_y) > 1e-8 else ly
        return Vector2(local_x, local_y)
