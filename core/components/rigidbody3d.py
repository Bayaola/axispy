from core.ecs import Component
from core.math3d import Vector3


class Rigidbody3D(Component):
    """3D rigid body driven by Physics3DSystem.

    Mirrors the Rigidbody2D API but with Vector3 linear/angular motion.
    """

    BODY_TYPE_STATIC = "static"
    BODY_TYPE_KINEMATIC = "kinematic"
    BODY_TYPE_DYNAMIC = "dynamic"
    _VALID_BODY_TYPES = {BODY_TYPE_STATIC, BODY_TYPE_KINEMATIC, BODY_TYPE_DYNAMIC}

    def __init__(
        self,
        velocity_x: float = 0.0,
        velocity_y: float = 0.0,
        velocity_z: float = 0.0,
        mass: float = 1.0,
        angular_velocity_x: float = 0.0,
        angular_velocity_y: float = 0.0,
        angular_velocity_z: float = 0.0,
        gravity_scale: float = 1.0,
        use_gravity: bool = True,
        body_type: str = BODY_TYPE_DYNAMIC,
        is_kinematic: bool = False,
        restitution: float = 0.0,
        friction: float = 0.0,
        linear_damping: float = 0.0,
        angular_damping: float = 0.0,
        freeze_rotation: bool = False,
        velocity=None,
        angular_velocity=None,
    ):
        self.entity = None
        if velocity is not None:
            self.velocity = velocity if isinstance(velocity, Vector3) else Vector3(*velocity)
        else:
            self.velocity = Vector3(velocity_x, velocity_y, velocity_z)
        self.mass = max(0.0001, mass)
        if angular_velocity is not None:
            self.angular_velocity = (
                angular_velocity if isinstance(angular_velocity, Vector3)
                else Vector3(*angular_velocity)
            )
        else:
            self.angular_velocity = Vector3(
                angular_velocity_x, angular_velocity_y, angular_velocity_z
            )
        self.gravity_scale = gravity_scale
        self.use_gravity = use_gravity
        self.body_type = body_type
        if is_kinematic:
            self.body_type = self.BODY_TYPE_KINEMATIC
        self.restitution = max(0.0, min(1.0, restitution))
        self.friction = max(0.0, float(friction))
        self.linear_damping = max(0.0, linear_damping)
        self.angular_damping = max(0.0, angular_damping)
        self.freeze_rotation = freeze_rotation
        self._force = Vector3(0.0, 0.0, 0.0)
        self._torque = Vector3(0.0, 0.0, 0.0)

    # -- velocity component accessors (inspector / convenience) --------------

    @property
    def velocity_x(self):
        return self.velocity.x

    @velocity_x.setter
    def velocity_x(self, value):
        self.velocity.x = float(value)

    @property
    def velocity_y(self):
        return self.velocity.y

    @velocity_y.setter
    def velocity_y(self, value):
        self.velocity.y = float(value)

    @property
    def velocity_z(self):
        return self.velocity.z

    @velocity_z.setter
    def velocity_z(self, value):
        self.velocity.z = float(value)

    @property
    def angular_velocity_x(self):
        return self.angular_velocity.x

    @angular_velocity_x.setter
    def angular_velocity_x(self, value):
        self.angular_velocity.x = float(value)

    @property
    def angular_velocity_y(self):
        return self.angular_velocity.y

    @angular_velocity_y.setter
    def angular_velocity_y(self, value):
        self.angular_velocity.y = float(value)

    @property
    def angular_velocity_z(self):
        return self.angular_velocity.z

    @angular_velocity_z.setter
    def angular_velocity_z(self, value):
        self.angular_velocity.z = float(value)

    @property
    def elasticity(self):
        return self.restitution

    @elasticity.setter
    def elasticity(self, value):
        self.restitution = max(0.0, min(1.0, value))

    @property
    def can_rotate(self):
        return not self.freeze_rotation

    @can_rotate.setter
    def can_rotate(self, value):
        self.freeze_rotation = not value

    # -- force / impulse API -------------------------------------------------

    def apply_force(self, force):
        f = force if isinstance(force, Vector3) else Vector3(*force)
        self._force.x += f.x
        self._force.y += f.y
        self._force.z += f.z

    def apply_impulse(self, impulse):
        if not self.is_dynamic:
            return
        imp = impulse if isinstance(impulse, Vector3) else Vector3(*impulse)
        self.velocity.x += imp.x / self.mass
        self.velocity.y += imp.y / self.mass
        self.velocity.z += imp.z / self.mass

    def apply_torque(self, torque):
        """Accumulate torque (integrated with dt by Physics3DSystem)."""
        if not self.is_dynamic:
            return
        t = torque if isinstance(torque, Vector3) else Vector3(*torque)
        self._torque.x += t.x
        self._torque.y += t.y
        self._torque.z += t.z

    def apply_angular_impulse(self, impulse):
        """Instantaneous change in angular velocity (impulse, not torque)."""
        if not self.is_dynamic:
            return
        imp = impulse if isinstance(impulse, Vector3) else Vector3(*impulse)
        self.angular_velocity.x += imp.x / self.mass
        self.angular_velocity.y += imp.y / self.mass
        self.angular_velocity.z += imp.z / self.mass

    def clear_forces(self):
        self._force.x = 0.0
        self._force.y = 0.0
        self._force.z = 0.0
        self._torque.x = 0.0
        self._torque.y = 0.0
        self._torque.z = 0.0

    @property
    def force(self):
        return self._force.copy()

    @property
    def torque(self):
        return self._torque.copy()

    # -- body type ------------------------------------------------------------

    @property
    def body_type(self):
        return self._body_type

    @body_type.setter
    def body_type(self, value):
        normalized = str(value).lower()
        if normalized not in self._VALID_BODY_TYPES:
            normalized = self.BODY_TYPE_DYNAMIC
        self._body_type = normalized

    @property
    def is_static(self):
        return self.body_type == self.BODY_TYPE_STATIC

    @property
    def is_dynamic(self):
        return self.body_type == self.BODY_TYPE_DYNAMIC

    @property
    def is_kinematic(self):
        return self.body_type == self.BODY_TYPE_KINEMATIC

    @is_kinematic.setter
    def is_kinematic(self, value):
        self.body_type = self.BODY_TYPE_KINEMATIC if value else self.BODY_TYPE_DYNAMIC
