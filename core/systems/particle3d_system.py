"""Particle3DSystem: emission, burst scheduling, and integration for ParticleEmitter3D."""
from __future__ import annotations

from core.components.particle_emitter3d import ParticleEmitter3D
from core.components.transform3d import Transform3D
from core.ecs import Entity, System


class Particle3DSystem(System):
    """Simulates ParticleEmitter3D pools attached to Transform3D entities."""

    required_components = (ParticleEmitter3D, Transform3D)

    def update(self, dt: float, entities: list[Entity]) -> None:
        targets = entities
        if self.world is not None:
            try:
                targets = self.world.get_entities_with(ParticleEmitter3D, Transform3D)
            except Exception:
                pass
        for entity in targets:
            if not entity.is_logic_processing():
                continue
            emitter = entity.get_component(ParticleEmitter3D)
            tr = entity.get_component(Transform3D)
            if emitter is None or tr is None:
                continue
            self._update_emitter(dt, emitter, tr)

    def _update_emitter(self, dt: float, emitter: ParticleEmitter3D, tr: Transform3D) -> None:
        dt = max(0.0, float(dt))
        if dt <= 0.0:
            return

        # Emitter lifetime (one-shot emitters stop producing after expiry)
        if emitter.emitter_lifetime >= 0.0:
            emitter._elapsed += dt
            if emitter._elapsed >= emitter.emitter_lifetime and emitter.one_shot:
                emitter.emitting = False

        origin = tr.world_position
        rot = tr.rotation if emitter.local_space else None

        # Pending bursts emit all at once
        while emitter._pending_bursts > 0 and emitter.burst_count > 0:
            for _ in range(emitter.burst_count):
                emitter.emit_now(origin, rot)
            emitter._pending_bursts -= 1

        # Continuous emission
        if emitter.emitting and emitter.emission_rate > 0.0:
            emitter._rate_carry += emitter.emission_rate * dt
            while emitter._rate_carry >= 1.0:
                emitter._rate_carry -= 1.0
                if len(emitter._particles) >= emitter.max_particles:
                    emitter._rate_carry = 0.0
                    break
                emitter.emit_now(origin, rot)

        # Integrate particles (world-space simulation)
        gravity = emitter.gravity
        damping = emitter.damping
        damping_factor = max(0.0, 1.0 - damping * dt)
        alive = emitter._particles
        i = 0
        while i < len(alive):
            p = alive[i]
            p["age"] += dt
            if p["age"] >= p["lifetime"]:
                alive[i] = alive[-1]
                alive.pop()
                continue
            vel = p["vel"]
            vel.x += gravity.x * dt
            vel.y += gravity.y * dt
            vel.z += gravity.z * dt
            vel.x *= damping_factor
            vel.y *= damping_factor
            vel.z *= damping_factor
            pos = p["pos"]
            pos.x += vel.x * dt
            pos.y += vel.y * dt
            pos.z += vel.z * dt
            i += 1
