"""3D particle emitter component: camera-facing billboard particles in world space."""
from __future__ import annotations

import math
import random

from core.ecs import Component
from core.math3d import Vector3


class ParticleEmitter3D(Component):
    """Emits billboarded particles rendered by Render3DSystem via Renderer3D.

    Particles live in the component's ``_particles`` list (dicts) and are
    integrated by Particle3DSystem each frame.
    """

    def __init__(
        self,
        emitting: bool = True,
        one_shot: bool = False,
        local_space: bool = False,
        max_particles: int = 512,
        emission_rate: float = 0.0,
        burst_count: int = 0,
        burst_interval: float = 1.0,
        lifetime_min: float = 0.25,
        lifetime_max: float = 0.75,
        speed_min: float = 0.5,
        speed_max: float = 2.0,
        direction: Vector3 | tuple[float, float, float] | None = None,
        spread_degrees: float = 25.0,
        emission_radius: float = 0.0,
        gravity: Vector3 | tuple[float, float, float] | None = None,
        damping: float = 0.0,
        start_size_min: float = 0.05,
        start_size_max: float = 0.15,
        end_size_min: float = 0.0,
        end_size_max: float = 0.05,
        start_color: tuple[int, int, int, int] = (255, 220, 140, 255),
        end_color: tuple[int, int, int, int] = (255, 80, 20, 0),
        blend_additive: bool = True,
        texture_path: str | None = None,
        emitter_lifetime: float = -1.0,
    ):
        self.entity = None
        self.emitting = bool(emitting)
        self.one_shot = bool(one_shot)
        self.local_space = bool(local_space)
        self.max_particles = max(1, int(max_particles))
        self.emission_rate = max(0.0, float(emission_rate))
        self.burst_count = max(0, int(burst_count))
        self.burst_interval = max(0.01, float(burst_interval))
        self.lifetime_min = max(0.01, float(lifetime_min))
        self.lifetime_max = max(self.lifetime_min, float(lifetime_max))
        self.speed_min = float(speed_min)
        self.speed_max = max(self.speed_min, float(speed_max))

        if direction is None:
            direction = (0.0, 1.0, 0.0)
        if isinstance(direction, Vector3):
            self.direction = direction.copy()
        else:
            self.direction = Vector3(direction[0], direction[1], direction[2])
        if self.direction.sqr_magnitude() > 0.0:
            self.direction.normalize_ip()

        self.spread_degrees = max(0.0, min(360.0, float(spread_degrees)))
        self.emission_radius = max(0.0, float(emission_radius))

        if gravity is None:
            gravity = (0.0, -9.81, 0.0)
        if isinstance(gravity, Vector3):
            self.gravity = gravity.copy()
        else:
            self.gravity = Vector3(gravity[0], gravity[1], gravity[2])

        self.damping = max(0.0, float(damping))
        self.start_size_min = max(0.001, float(start_size_min))
        self.start_size_max = max(self.start_size_min, float(start_size_max))
        self.end_size_min = max(0.0, float(end_size_min))
        self.end_size_max = max(self.end_size_min, float(end_size_max))
        self.start_color = tuple(int(max(0, min(255, c))) for c in start_color[:4])
        self.end_color = tuple(int(max(0, min(255, c))) for c in end_color[:4])
        while len(self.start_color) < 4:
            self.start_color += (255,)
        while len(self.end_color) < 4:
            self.end_color += (0,)
        self.blend_additive = bool(blend_additive)
        self.texture_path = texture_path
        self.emitter_lifetime = float(emitter_lifetime)

        self._particles: list[dict] = []
        self._rate_carry = 0.0
        self._burst_timer = 0.0
        self._pending_bursts = 1 if self.one_shot and self.burst_count > 0 and self.emitting else 0
        self._elapsed = 0.0
        self._rng = random.Random()

    # -- Control -------------------------------------------------------------

    def start(self, reset: bool = False) -> None:
        self.emitting = True
        if reset:
            self._particles.clear()
            self._rate_carry = 0.0
            self._burst_timer = 0.0
            self._elapsed = 0.0
        if self.one_shot and self.burst_count > 0:
            self._pending_bursts += 1

    def stop(self, clear_particles: bool = False) -> None:
        self.emitting = False
        if clear_particles:
            self._particles.clear()

    def trigger_burst(self, count: int = 1) -> None:
        self._pending_bursts += max(1, int(count))

    # -- Particle spawning ---------------------------------------------------

    def _random_direction(self, rng: random.Random) -> Vector3:
        spread = self.spread_degrees
        base = self.direction if self.direction.sqr_magnitude() > 0.0 else Vector3.up()
        if spread >= 359.999:
            # Uniform random direction on sphere
            z = rng.uniform(-1.0, 1.0)
            theta = rng.uniform(0.0, 2.0 * math.pi)
            r = math.sqrt(max(0.0, 1.0 - z * z))
            return Vector3(r * math.cos(theta), z, r * math.sin(theta))
        half = math.radians(spread) * 0.5
        cos_theta = rng.uniform(math.cos(half), 1.0)
        sin_theta = math.sqrt(max(0.0, 1.0 - cos_theta * cos_theta))
        phi = rng.uniform(0.0, 2.0 * math.pi)
        # Build orthonormal basis around base direction
        up_ref = Vector3.up() if abs(base.y) < 0.99 else Vector3.right()
        right = base.cross(up_ref).normalize()
        up = right.cross(base).normalize()
        local = Vector3(
            sin_theta * math.cos(phi),
            cos_theta,
            sin_theta * math.sin(phi),
        )
        # local.y is the cone axis
        return (right * local.x + base * local.y + up * local.z).normalize()

    def _spawn(self, origin: Vector3, base_rotation=None) -> None:
        if len(self._particles) >= self.max_particles:
            return
        rng = self._rng
        direction = self._random_direction(rng)
        if self.local_space and base_rotation is not None:
            direction = base_rotation * direction
        speed = rng.uniform(self.speed_min, self.speed_max)
        velocity = direction * speed
        if not self.local_space:
            velocity = velocity + self.gravity * 0.0  # gravity applied during integration
        lifetime = rng.uniform(self.lifetime_min, self.lifetime_max)
        radius = rng.uniform(0.0, self.emission_radius) if self.emission_radius > 0.0 else 0.0
        pos = origin.copy()
        if radius > 0.0:
            off = self._random_direction(rng) * radius
            if self.local_space and base_rotation is not None:
                off = base_rotation * off
            pos = pos + off
        size0 = rng.uniform(self.start_size_min, self.start_size_max)
        size1 = rng.uniform(self.end_size_min, self.end_size_max)
        self._particles.append({
            "pos": pos,
            "vel": velocity,
            "age": 0.0,
            "lifetime": lifetime,
            "size0": size0,
            "size1": size1,
        })

    def emit_now(self, origin: Vector3, base_rotation=None) -> None:
        """Spawn a single particle (used by bursts and external triggers)."""
        self._spawn(origin, base_rotation)
