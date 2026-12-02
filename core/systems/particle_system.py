from __future__ import annotations
import math
import random

import numpy as np

from core.ecs import System, Entity
from core.components.transform import Transform
from core.components.particle_emitter import ParticleEmitterComponent

_STATE_FIELDS = (
    "x", "y", "vx", "vy", "age", "life", "size0", "size1",
    "r0", "g0", "b0", "a0", "r1", "g1", "b1", "a1",
    "angle", "ang_vel",
)


class ParticleSystem(System):
    required_components = (ParticleEmitterComponent,)

    def __init__(self):
        super().__init__()
        self._random = random.Random()

    def update(self, dt: float, entities: list[Entity]):
        if self.world:
            target_entities = self.world.get_entities_with(Transform, ParticleEmitterComponent)
        else:
            target_entities = entities
        for entity in target_entities:
            if not entity.is_logic_processing():
                continue
            transform = entity.get_component(Transform)
            emitter = entity.get_component(ParticleEmitterComponent)
            if not transform or not emitter:
                continue
            state = self._ensure_state(emitter)
            self._update_emitter(dt, transform, emitter, state)

    def _ensure_state(self, emitter: ParticleEmitterComponent):
        if emitter._particle_state:
            return emitter._particle_state
        max_particles = max(1, int(emitter.max_particles))
        f = lambda n, v=0.0: np.full(n, v, dtype=np.float32)
        i = lambda n, v=0: np.full(n, v, dtype=np.int32)
        emitter._particle_state = {
            "alive": 0,
            "max": max_particles,
            "rate_carry": 0.0,
            "burst_timer": 0.0,
            "elapsed": 0.0,
            "x": f(max_particles),
            "y": f(max_particles),
            "vx": f(max_particles),
            "vy": f(max_particles),
            "age": f(max_particles),
            "life": f(max_particles, 1.0),
            "size0": f(max_particles, 1.0),
            "size1": f(max_particles, 1.0),
            "r0": i(max_particles, 255),
            "g0": i(max_particles, 255),
            "b0": i(max_particles, 255),
            "a0": i(max_particles, 255),
            "r1": i(max_particles, 255),
            "g1": i(max_particles, 255),
            "b1": i(max_particles, 255),
            "a1": i(max_particles, 0),
            "angle": f(max_particles),
            "ang_vel": f(max_particles),
        }
        return emitter._particle_state

    def _update_emitter(self, dt: float, transform: Transform, emitter: ParticleEmitterComponent, state: dict):
        if state["max"] != emitter.max_particles:
            emitter._particle_state = None
            state = self._ensure_state(emitter)

        state["elapsed"] += dt
        if emitter.emitting and emitter.emitter_lifetime >= 0.0 and state["elapsed"] >= emitter.emitter_lifetime:
            emitter.emitting = False

        if emitter.emitting:
            spawn_count = 0
            if emitter.emission_rate > 0.0:
                state["rate_carry"] += emitter.emission_rate * dt
                spawn_count += int(state["rate_carry"])
                state["rate_carry"] -= int(state["rate_carry"])

            if emitter.burst_count > 0 and not emitter.one_shot:
                state["burst_timer"] += dt
                while state["burst_timer"] >= emitter.burst_interval:
                    state["burst_timer"] -= emitter.burst_interval
                    spawn_count += emitter.burst_count

            if emitter._pending_bursts > 0 and emitter.burst_count > 0:
                spawn_count += emitter.burst_count * emitter._pending_bursts
                emitter._pending_bursts = 0

            if spawn_count > 0:
                self._spawn_particles(spawn_count, transform, emitter, state)
            if emitter.one_shot and state["alive"] > 0 and emitter._pending_bursts == 0:
                emitter.emitting = False

        self._integrate_particles(dt, emitter, state)

    def _spawn_particles(self, spawn_count: int, transform: Transform, emitter: ParticleEmitterComponent, state: dict):
        alive = state["alive"]
        max_particles = state["max"]
        free_slots = max_particles - alive
        count = min(spawn_count, free_slots)
        if count <= 0:
            return

        for i in range(count):
            idx = alive + i
            speed = self._random.uniform(emitter.speed_min, emitter.speed_max)
            angle_deg = emitter.direction_degrees + self._random.uniform(
                -emitter.spread_degrees * 0.5,
                emitter.spread_degrees * 0.5
            )
            angle_rad = math.radians(angle_deg)
            radial_dist = self._random.uniform(emitter.radial_offset_min, emitter.radial_offset_max)
            radial_ang = self._random.uniform(0.0, 360.0)
            radial_rad = math.radians(radial_ang)
            offset_x = math.cos(radial_rad) * radial_dist
            offset_y = math.sin(radial_rad) * radial_dist

            if emitter.local_space:
                state["x"][idx] = offset_x
                state["y"][idx] = offset_y
            else:
                state["x"][idx] = transform.x + offset_x
                state["y"][idx] = transform.y + offset_y

            state["vx"][idx] = math.cos(angle_rad) * speed
            state["vy"][idx] = math.sin(angle_rad) * speed
            state["age"][idx] = 0.0
            state["life"][idx] = self._random.uniform(emitter.lifetime_min, emitter.lifetime_max)
            state["size0"][idx] = self._random.uniform(emitter.start_size_min, emitter.start_size_max)
            state["size1"][idx] = self._random.uniform(emitter.end_size_min, emitter.end_size_max)
            state["r0"][idx] = int(emitter.start_color[0])
            state["g0"][idx] = int(emitter.start_color[1])
            state["b0"][idx] = int(emitter.start_color[2])
            state["a0"][idx] = int(emitter.start_color[3])
            state["r1"][idx] = int(emitter.end_color[0])
            state["g1"][idx] = int(emitter.end_color[1])
            state["b1"][idx] = int(emitter.end_color[2])
            state["a1"][idx] = int(emitter.end_color[3])
            state["angle"][idx] = self._random.uniform(0.0, 360.0)
            state["ang_vel"][idx] = self._random.uniform(emitter.angular_velocity_min, emitter.angular_velocity_max)

        state["alive"] += count

    def _integrate_particles(self, dt: float, emitter: ParticleEmitterComponent, state: dict):
        alive = state["alive"]
        if alive <= 0:
            return

        # Age all live particles, then compact out the dead in one vectorized
        # pass (preserves relative order; render only needs the alive prefix).
        age = state["age"]
        life = state["life"]
        age[:alive] += np.float32(dt)
        keep = np.nonzero(age[:alive] < life[:alive])[0]
        new_alive = int(keep.shape[0])
        if new_alive != alive:
            for field in _STATE_FIELDS:
                arr = state[field]
                arr[:new_alive] = arr[keep]
            alive = new_alive
            state["alive"] = alive
            if alive <= 0:
                return

        damping_factor = max(0.0, 1.0 - (emitter.damping * dt))
        gdt_x = np.float32(emitter.gravity_x * dt)
        gdt_y = np.float32(emitter.gravity_y * dt)
        dts = np.float32(dt)

        vx = state["vx"][:alive]
        vy = state["vy"][:alive]
        vx *= np.float32(damping_factor)
        vy *= np.float32(damping_factor)
        vx += gdt_x
        vy += gdt_y
        state["x"][:alive] += vx * dts
        state["y"][:alive] += vy * dts
        state["angle"][:alive] += state["ang_vel"][:alive] * dts
