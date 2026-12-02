"""Steering Behaviors System — composable autonomous movement (2D and 3D)."""
from __future__ import annotations

import math
import random
from typing import List

from core.ecs import System, Entity
from core.math3d import Vector3
from core.vector import Vector2
from core.components.transform import Transform
from core.components.transform3d import Transform3D
from core.components.steering import (
    SteeringAgentComponent,
    SeekBehavior,
    FleeBehavior,
    ArriveBehavior,
    WanderBehavior,
    SeparationBehavior,
    CohesionBehavior,
    AlignmentBehavior,
    _coerce_vec3,
)
from core.logger import get_logger

_steer_logger = get_logger("steering")


class _PointSpatialHash:
    """Uniform 3D grid partitioning point agents for O(N) flocking queries.

    2D agents are hashed at z = 0, so they only neighbour 3D agents that are
    actually near that plane."""

    def __init__(self, cell_size: float = 64.0):
        self.cell_size = max(1.0, float(cell_size))
        self.cells: dict[tuple[int, int, int], list] = {}

    def rebuild(self, entries: list, cell_size: float) -> None:
        self.cell_size = max(1.0, float(cell_size))
        self.cells.clear()
        inv_cell = 1.0 / self.cell_size
        cells = self.cells
        for item in entries:
            pos = item[1]
            key = (
                int(math.floor(pos.x * inv_cell)),
                int(math.floor(pos.y * inv_cell)),
                int(math.floor(pos.z * inv_cell)),
            )
            bucket = cells.get(key)
            if bucket is None:
                cells[key] = [item]
            else:
                bucket.append(item)

    def query(self, x: float, y: float, z: float, radius: float) -> list:
        if radius <= 0.0:
            return []
        inv_cell = 1.0 / self.cell_size
        min_cx = int(math.floor((x - radius) * inv_cell))
        max_cx = int(math.floor((x + radius) * inv_cell))
        min_cy = int(math.floor((y - radius) * inv_cell))
        max_cy = int(math.floor((y + radius) * inv_cell))
        min_cz = int(math.floor((z - radius) * inv_cell))
        max_cz = int(math.floor((z + radius) * inv_cell))
        cells = self.cells
        results = []
        for cx in range(min_cx, max_cx + 1):
            for cy in range(min_cy, max_cy + 1):
                for cz in range(min_cz, max_cz + 1):
                    bucket = cells.get((cx, cy, cz))
                    if bucket is not None:
                        results.extend(bucket)
        return results


class SteeringSystem(System):
    """Evaluates all steering behaviour components on each entity that has a
    SteeringAgentComponent, sums the weighted forces, and applies the
    resulting velocity to the entity's transform.

    Entities with a ``Transform3D`` component steer in full 3D; entities with
    only the 2D ``Transform`` steer in the XY plane (z is ignored)."""

    required_components = (SteeringAgentComponent,)

    def __init__(self):
        super().__init__()
        self._spatial_grid = _PointSpatialHash()

    def update(self, dt: float, entities: List[Entity]):
        if not self.world or dt <= 0.0:
            return

        agents = self.world.get_entities_with(SteeringAgentComponent)
        if not agents:
            return

        # Pre-collect positions + active flocking radii for spatial hashing.
        # agent_data entries: (entity, pos: Vector3, agent, transform, is_3d)
        agent_data: list[tuple] = []
        flocking_radii: list[float] = []
        agent_max_radii: list[float] = []
        for entity in agents:
            if not entity.is_logic_processing():
                continue
            agent = entity.get_component(SteeringAgentComponent)
            if not agent:
                continue
            t3d = entity.get_component(Transform3D)
            if t3d is not None:
                pos = Vector3(t3d.x, t3d.y, t3d.z)
                transform = t3d
                is_3d = True
            else:
                t2d = entity.get_component(Transform)
                if t2d is None:
                    continue
                pos = Vector3(t2d.x, t2d.y, 0.0)
                transform = t2d
                is_3d = False

            # Tolerate legacy Vector2 velocities assigned by user code.
            if not isinstance(agent._velocity, Vector3):
                agent._velocity = _coerce_vec3(agent._velocity)

            agent_data.append((entity, pos, agent, transform, is_3d))

            comps = entity.components
            sep = comps.get(SeparationBehavior)
            coh = comps.get(CohesionBehavior)
            ali = comps.get(AlignmentBehavior)
            max_r = 0.0
            if sep and sep.enabled and sep.neighbor_radius > max_r:
                max_r = sep.neighbor_radius
            if coh and coh.enabled and coh.neighbor_radius > max_r:
                max_r = coh.neighbor_radius
            if ali and ali.enabled and ali.neighbor_radius > max_r:
                max_r = ali.neighbor_radius
            agent_max_radii.append(max_r)
            if max_r > 0.0:
                flocking_radii.append(max_r)

        use_spatial = len(flocking_radii) > 0
        if use_spatial:
            min_r = min(flocking_radii)
            max_r = max(flocking_radii)
            cell_size = max(16.0, min_r, max_r / 8.0)
            self._spatial_grid.rebuild(agent_data, cell_size)

        for item, agent_max_r in zip(agent_data, agent_max_radii):
            entity, pos, agent, transform, is_3d = item
            comps = entity.components
            total_force = Vector3.zero()

            # Seek
            seek = comps.get(SeekBehavior)
            if seek and seek.enabled:
                total_force += self._seek(pos, seek.target, agent.max_speed, agent._velocity) * seek.weight

            # Flee
            flee = comps.get(FleeBehavior)
            if flee and flee.enabled:
                total_force += self._flee(pos, flee.target, agent.max_speed, flee.panic_distance, agent._velocity) * flee.weight

            # Arrive
            arrive = comps.get(ArriveBehavior)
            if arrive and arrive.enabled:
                total_force += self._arrive(pos, arrive.target, agent.max_speed, arrive.slow_radius, agent._velocity) * arrive.weight

            # Wander (2D agents wander in the XY plane, 3D agents on a
            # heading-perpendicular plane)
            wander = comps.get(WanderBehavior)
            if wander and wander.enabled:
                force, new_angle = self._wander(
                    agent._velocity, agent.max_speed,
                    wander.circle_distance, wander.circle_radius,
                    wander._wander_angle, wander.angle_change,
                    is_3d=is_3d,
                )
                wander._wander_angle = new_angle
                total_force += force * wander.weight

            neighbors = None
            if use_spatial and agent_max_r > 0.0:
                neighbors = self._spatial_grid.query(pos.x, pos.y, pos.z, agent_max_r)

            # Separation
            sep = comps.get(SeparationBehavior)
            if sep and sep.enabled and sep.neighbor_radius > 0.0:
                candidates = neighbors if neighbors is not None else agent_data
                total_force += self._separation(entity, pos, candidates, sep.neighbor_radius) * sep.weight

            # Cohesion
            coh = comps.get(CohesionBehavior)
            if coh and coh.enabled and coh.neighbor_radius > 0.0:
                candidates = neighbors if neighbors is not None else agent_data
                total_force += self._cohesion(entity, pos, candidates, coh.neighbor_radius, agent.max_speed, agent._velocity) * coh.weight

            # Alignment
            ali = comps.get(AlignmentBehavior)
            if ali and ali.enabled and ali.neighbor_radius > 0.0:
                candidates = neighbors if neighbors is not None else agent_data
                total_force += self._alignment(entity, candidates, ali.neighbor_radius, self_pos=pos, current_vel=agent._velocity) * ali.weight

            # Clamp total force
            if total_force.sqr_magnitude() > agent.max_force * agent.max_force:
                total_force = total_force.normalize() * agent.max_force

            # Apply force -> acceleration -> velocity
            accel = total_force * (1.0 / agent.mass)
            agent._velocity += accel * dt

            # 2D agents never gain z velocity
            if not is_3d:
                agent._velocity.z = 0.0

            # Drag
            if agent.drag > 0.0:
                damping = math.exp(-agent.drag * dt)
                agent._velocity *= damping

            # Clamp speed
            spd_sq = agent._velocity.sqr_magnitude()
            if spd_sq > agent.max_speed * agent.max_speed:
                agent._velocity = agent._velocity.normalize() * agent.max_speed

            # Move transform
            if is_3d:
                transform.set_position(
                    transform.x + agent._velocity.x * dt,
                    transform.y + agent._velocity.y * dt,
                    transform.z + agent._velocity.z * dt,
                )
            else:
                transform.x += agent._velocity.x * dt
                transform.y += agent._velocity.y * dt

    # -- Individual behaviour calculations ----------------------------------

    @staticmethod
    def _seek(pos: Vector3, target: Vector3, max_speed: float,
              current_vel: Vector3 | None = None) -> Vector3:
        desired = target - pos
        if desired.sqr_magnitude() < 0.0001:
            return Vector3.zero()
        desired_vel = desired.normalize() * max_speed
        return desired_vel - current_vel if current_vel is not None else desired_vel

    @staticmethod
    def _flee(pos: Vector3, target: Vector3, max_speed: float, panic_dist: float,
              current_vel: Vector3 | None = None) -> Vector3:
        diff = pos - target
        dist_sq = diff.sqr_magnitude()
        if panic_dist > 0 and dist_sq > panic_dist * panic_dist:
            return Vector3.zero()
        if dist_sq < 0.0001:
            v = Vector3(random.uniform(-1, 1), random.uniform(-1, 1), random.uniform(-1, 1))
            if v.sqr_magnitude() < 1e-6:
                v = Vector3(1.0, 0.0, 0.0)
            desired_vel = v.normalize() * max_speed
        else:
            desired_vel = diff.normalize() * max_speed
        return desired_vel - current_vel if current_vel is not None else desired_vel

    @staticmethod
    def _arrive(pos: Vector3, target: Vector3, max_speed: float,
                slow_radius: float, current_vel: Vector3) -> Vector3:
        diff = target - pos
        dist = diff.magnitude()
        if dist < 0.5:
            return -current_vel
        if dist < slow_radius:
            desired_speed = max_speed * (dist / slow_radius)
        else:
            desired_speed = max_speed
        desired = diff.normalize() * desired_speed
        return desired - current_vel

    @staticmethod
    def _wander(velocity, max_speed: float,
                circle_dist: float, circle_rad: float,
                wander_angle: float, angle_change: float,
                is_3d: bool = False, up_hint: Vector3 | None = None):
        new_angle = wander_angle + random.uniform(-angle_change, angle_change)

        if not is_3d:
            # Legacy 2D wander in the XY plane.
            v2 = velocity if isinstance(velocity, Vector2) else Vector2(velocity.x, velocity.y)
            speed = v2.magnitude()
            heading = v2.normalize() if speed >= 0.001 else Vector2(1.0, 0.0)
            circle_center = heading * circle_dist
            displacement = Vector2(
                math.cos(math.radians(new_angle)) * circle_rad,
                math.sin(math.radians(new_angle)) * circle_rad,
            )
            force = circle_center + displacement
            return Vector3(force.x, force.y, 0.0), new_angle

        # 3D wander: place the displacement on a plane perpendicular to the
        # current heading, oriented by *up_hint* (defaults to world up).
        v3 = _coerce_vec3(velocity)
        speed = v3.magnitude()
        heading = v3.normalize() if speed >= 0.001 else Vector3(1.0, 0.0, 0.0)

        ref = up_hint if up_hint is not None else Vector3.up()
        if abs(heading.dot(ref)) > 0.99:
            ref = Vector3.forward() if abs(heading.z) < 0.9 else Vector3.up()
        side = ref.cross(heading)
        if side.sqr_magnitude() < 1e-8:
            side = Vector3(0.0, 0.0, 1.0)
        side = side.normalize()
        up2 = heading.cross(side).normalize()

        a = math.radians(new_angle)
        circle_center = heading * circle_dist
        displacement = (side * math.cos(a) + up2 * math.sin(a)) * circle_rad
        force = circle_center + displacement
        return force, new_angle

    @staticmethod
    def _separation(self_entity: Entity, pos: Vector3,
                    agent_data: list, neighbor_radius: float) -> Vector3:
        force = Vector3.zero()
        r_sq = neighbor_radius * neighbor_radius
        for item in agent_data:
            entity, other_pos = item[0], item[1]
            if entity is self_entity:
                continue
            diff = pos - other_pos
            dist_sq = diff.sqr_magnitude()
            if 0.0 < dist_sq < r_sq:
                dist = math.sqrt(dist_sq)
                force += diff.normalize() * (1.0 / max(dist, 0.001))
        return force

    @staticmethod
    def _cohesion(self_entity: Entity, pos: Vector3,
                  agent_data: list, neighbor_radius: float,
                  max_speed: float,
                  current_vel: Vector3 | None = None) -> Vector3:
        center = Vector3.zero()
        count = 0
        r_sq = neighbor_radius * neighbor_radius
        for item in agent_data:
            entity, other_pos = item[0], item[1]
            if entity is self_entity:
                continue
            if pos.distance_to_squared(other_pos) < r_sq:
                center += other_pos
                count += 1
        if count == 0:
            return Vector3.zero()
        center *= (1.0 / count)
        desired = center - pos
        if desired.sqr_magnitude() < 0.0001:
            return Vector3.zero()
        desired_vel = desired.normalize() * max_speed
        return desired_vel - current_vel if current_vel is not None else desired_vel

    @staticmethod
    def _alignment(self_entity: Entity,
                   agent_data: list, neighbor_radius: float,
                   self_pos: Vector3 | None = None,
                   current_vel: Vector3 | None = None) -> Vector3:
        avg_vel = Vector3.zero()
        count = 0
        if self_pos is None:
            for item in agent_data:
                if item[0] is self_entity:
                    self_pos = item[1]
                    break
            if self_pos is None:
                return Vector3.zero()
        r_sq = neighbor_radius * neighbor_radius
        for item in agent_data:
            entity, other_pos, agent = item[0], item[1], item[2]
            if entity is self_entity:
                continue
            if self_pos.distance_to_squared(other_pos) < r_sq:
                vel = agent._velocity
                if not isinstance(vel, Vector3):
                    vel = _coerce_vec3(vel)
                avg_vel += vel
                count += 1
        if count == 0:
            return Vector3.zero()
        avg_vel *= (1.0 / count)
        return avg_vel - current_vel if current_vel is not None else avg_vel
