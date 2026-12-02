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
        state = emitter._ensure_state()
        if emitter.emitting and emitter.emission_rate > 0.0:
            emitter._rate_carry += emitter.emission_rate * dt
            while emitter._rate_carry >= 1.0:
                emitter._rate_carry -= 1.0
                if state["alive"] >= state["max"]:
                    emitter._rate_carry = 0.0
                    break
                emitter.emit_now(origin, rot)

        # Integrate particles (vectorized NumPy SoA in world space)
        alive = state["alive"]
        if alive <= 0:
            return
        age = state["age"][:alive]
        life = state["life"][:alive]
        age += dt
        keep = age < life
        if not keep.all():
            new_alive = int(keep.sum())
            if new_alive == 0:
                state["alive"] = 0
                return
            for k in ("px", "py", "pz", "vx", "vy", "vz", "age", "life", "size0", "size1"):
                arr = state[k]
                arr[:new_alive] = arr[:alive][keep]
            alive = new_alive
            state["alive"] = alive

        gravity = emitter.gravity
        damping_factor = max(0.0, 1.0 - emitter.damping * dt)
        vx = state["vx"][:alive]
        vy = state["vy"][:alive]
        vz = state["vz"][:alive]
        if gravity.x != 0.0:
            vx += gravity.x * dt
        if gravity.y != 0.0:
            vy += gravity.y * dt
        if gravity.z != 0.0:
            vz += gravity.z * dt
        if damping_factor != 1.0:
            vx *= damping_factor
            vy *= damping_factor
            vz *= damping_factor
        state["px"][:alive] += vx * dt
        state["py"][:alive] += vy * dt
        state["pz"][:alive] += vz * dt
