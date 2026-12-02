import pytest
import math
from core.ecs import World
from core.vector import Vector2
from core.math3d import Vector3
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
)
from core.systems.steering_system import SteeringSystem


@pytest.fixture
def steering_world():
    world = World()
    world.add_system(SteeringSystem())
    return world


def _make_agent(world, x=0.0, y=0.0, max_speed=150.0, max_force=300.0, mass=1.0):
    entity = world.create_entity("Agent")
    entity.add_component(Transform(x=x, y=y))
    entity.add_component(SteeringAgentComponent(
        max_speed=max_speed, max_force=max_force, mass=mass
    ))
    return entity


# ---------------------------------------------------------------------------
# Component unit tests
# ---------------------------------------------------------------------------

class TestSteeringAgentComponent:
    def test_defaults(self):
        a = SteeringAgentComponent()
        assert a.max_speed == 150.0
        assert a.max_force == 300.0
        assert a.mass == 1.0
        assert a.drag == 0.0
        assert a.velocity == Vector3.zero()

    def test_velocity_property(self):
        a = SteeringAgentComponent()
        a.velocity = Vector3(10, 20, 30)
        assert a.velocity.x == 10
        assert a.velocity.y == 20
        assert a.velocity.z == 30

    def test_velocity_accepts_vector2(self):
        a = SteeringAgentComponent()
        a.velocity = Vector2(10, 20)
        assert a.velocity == Vector3(10, 20, 0)

    def test_negative_values_clamped(self):
        a = SteeringAgentComponent(max_speed=-5, max_force=-5, mass=-5, drag=-1)
        assert a.max_speed == 0.0
        assert a.max_force == 0.0
        assert a.mass == 0.01
        assert a.drag == 0.0


class TestSeekBehavior:
    def test_target_property(self):
        s = SeekBehavior(target_x=100, target_y=200)
        assert s.target == Vector3(100, 200, 0)

    def test_target_z(self):
        s = SeekBehavior(target_x=1, target_y=2, target_z=3)
        assert s.target == Vector3(1, 2, 3)

    def test_target_setter(self):
        s = SeekBehavior()
        s.target = Vector3(50, 75, 5)
        assert s.target_x == 50.0
        assert s.target_y == 75.0
        assert s.target_z == 5.0
        s.target = Vector2(1, 2)
        assert s.target == Vector3(1, 2, 0)


class TestFleeBehavior:
    def test_panic_distance(self):
        f = FleeBehavior(panic_distance=300)
        assert f.panic_distance == 300.0

    def test_defaults(self):
        f = FleeBehavior()
        assert f.enabled is True
        assert f.weight == 1.0


class TestArriveBehavior:
    def test_slow_radius(self):
        a = ArriveBehavior(slow_radius=50)
        assert a.slow_radius == 50.0

    def test_slow_radius_min(self):
        a = ArriveBehavior(slow_radius=0)
        assert a.slow_radius == 1.0


# ---------------------------------------------------------------------------
# Static helper tests
# ---------------------------------------------------------------------------

class TestSteeringHelpers:
    def test_seek_towards_target(self):
        pos = Vector3(0, 0, 0)
        target = Vector3(100, 0, 0)
        result = SteeringSystem._seek(pos, target, 150.0)
        assert result.x > 0
        assert result.y == pytest.approx(0.0, abs=1e-4)
        assert result.z == pytest.approx(0.0, abs=1e-4)

    def test_seek_towards_target_3d(self):
        pos = Vector3(0, 0, 0)
        target = Vector3(0, 0, 100)
        result = SteeringSystem._seek(pos, target, 150.0)
        assert result.z == pytest.approx(150.0)
        assert result.x == pytest.approx(0.0, abs=1e-4)

    def test_seek_at_target_returns_zero(self):
        pos = Vector3(5, 5, 5)
        result = SteeringSystem._seek(pos, pos, 150.0)
        assert result == Vector3.zero()

    def test_flee_away_from_target(self):
        pos = Vector3(10, 0, 0)
        target = Vector3(0, 0, 0)
        result = SteeringSystem._flee(pos, target, 150.0, panic_dist=200.0)
        assert result.x > 0  # fleeing to the right

    def test_flee_outside_panic_distance(self):
        pos = Vector3(1000, 0, 0)
        target = Vector3(0, 0, 0)
        result = SteeringSystem._flee(pos, target, 150.0, panic_dist=50.0)
        assert result == Vector3.zero()

    def test_arrive_decelerates_near_target(self):
        pos = Vector3(10, 0, 0)
        target = Vector3(0, 0, 0)
        vel = Vector3(-50, 0, 0)
        result = SteeringSystem._arrive(pos, target, 150.0, 100.0, vel)
        assert isinstance(result, Vector3)

    def test_arrive_stops_at_target(self):
        pos = Vector3(0.1, 0, 0)
        target = Vector3(0, 0, 0)
        vel = Vector3(-10, 0, 0)
        result = SteeringSystem._arrive(pos, target, 150.0, 100.0, vel)
        assert result.x == pytest.approx(10.0, abs=0.5)

    def test_wander_returns_force_and_angle(self):
        force, new_angle = SteeringSystem._wander(
            Vector3(1, 0, 0), 150.0,
            60.0, 30.0, 0.0, 30.0
        )
        assert isinstance(force, Vector3)
        assert isinstance(new_angle, float)
        assert force.z == pytest.approx(0.0)

    def test_wander_3d_returns_vector3(self):
        force, new_angle = SteeringSystem._wander(
            Vector3(1, 0, 0), 150.0,
            60.0, 30.0, 0.0, 30.0, is_3d=True
        )
        assert isinstance(force, Vector3)
        assert isinstance(new_angle, float)

    def test_separation_no_neighbours(self):
        from core.ecs import Entity
        e = Entity("test")
        result = SteeringSystem._separation(e, Vector3(0, 0, 0), [], 50.0)
        assert result == Vector3.zero()

    def test_cohesion_no_neighbours(self):
        from core.ecs import Entity
        e = Entity("test")
        result = SteeringSystem._cohesion(e, Vector3(0, 0, 0), [], 100.0, 150.0)
        assert result == Vector3.zero()

    def test_alignment_no_neighbours(self):
        from core.ecs import Entity
        e = Entity("test")
        result = SteeringSystem._alignment(e, [], 100.0)
        assert result == Vector3.zero()


# ---------------------------------------------------------------------------
# Integration tests
# ---------------------------------------------------------------------------

class TestSteeringSystemIntegration:
    def test_seek_moves_entity(self, steering_world):
        entity = _make_agent(steering_world, x=0, y=0)
        entity.add_component(SeekBehavior(target_x=500, target_y=0))
        steering_world.update(0.1)
        t = entity.get_component(Transform)
        assert t.x > 0

    def test_flee_moves_entity_away(self, steering_world):
        entity = _make_agent(steering_world, x=50, y=0)
        entity.add_component(FleeBehavior(target_x=0, target_y=0, panic_distance=200))
        steering_world.update(0.1)
        t = entity.get_component(Transform)
        assert t.x > 50

    def test_no_update_when_dt_zero(self, steering_world):
        entity = _make_agent(steering_world, x=0, y=0)
        entity.add_component(SeekBehavior(target_x=500, target_y=0))
        steering_world.update(0.0)
        t = entity.get_component(Transform)
        assert t.x == pytest.approx(0.0)

    def test_no_update_without_world(self):
        system = SteeringSystem()
        system.update(0.016, [])

    def test_drag_slows_agent(self, steering_world):
        entity = _make_agent(steering_world, x=0, y=0)
        agent = entity.get_component(SteeringAgentComponent)
        agent.drag = 5.0
        agent._velocity = Vector2(100, 0)
        entity.add_component(SeekBehavior(target_x=0, target_y=0))
        steering_world.update(0.1)
        # Velocity should be damped
        assert agent._velocity.magnitude() < 100

    def test_max_force_clamped(self, steering_world):
        entity = _make_agent(steering_world, max_force=10.0)
        entity.add_component(SeekBehavior(target_x=99999, target_y=99999, weight=1000.0))
        steering_world.update(0.1)
        agent = entity.get_component(SteeringAgentComponent)
        # Speed shouldn't be astronomically high due to force clamping
        assert agent._velocity.magnitude() < 200

    def test_disabled_behavior_ignored(self, steering_world):
        entity = _make_agent(steering_world, x=0, y=0)
        seek = SeekBehavior(target_x=500, target_y=0)
        seek.enabled = False
        entity.add_component(seek)
        steering_world.update(0.1)
        t = entity.get_component(Transform)
        assert t.x == pytest.approx(0.0)

    def test_multiple_behaviors_combined(self, steering_world):
        entity = _make_agent(steering_world, x=0, y=0)
        entity.add_component(SeekBehavior(target_x=500, target_y=0, weight=1.0))
        entity.add_component(FleeBehavior(target_x=0, target_y=500, weight=1.0,
                                          panic_distance=1000))
        steering_world.update(0.1)
        t = entity.get_component(Transform)
        # Should have moved in some direction due to combined forces
        assert t.x != 0.0 or t.y != 0.0

    def test_flocking_separation(self, steering_world):
        e1 = _make_agent(steering_world, x=0, y=0)
        e1.add_component(SeparationBehavior(weight=1.0, neighbor_radius=100))
        e2 = _make_agent(steering_world, x=10, y=0)
        e2.add_component(SeparationBehavior(weight=1.0, neighbor_radius=100))
        steering_world.update(0.1)
        t1 = e1.get_component(Transform)
        t2 = e2.get_component(Transform)
        # They should move apart
        assert t2.x - t1.x > 10

    def test_entity_without_transform_skipped(self, steering_world):
        entity = steering_world.create_entity("NoTransform")
        entity.add_component(SteeringAgentComponent())
        steering_world.update(0.1)  # Should not crash

    def test_spatial_hash_filters_distant_neighbors_and_matches_exact_flocking(self, steering_world, monkeypatch):
        from core.systems.steering_system import SteeringSystem

        seen_candidate_counts = []
        orig_sep = SteeringSystem._separation

        def spy_sep(self_entity, pos, candidate_data, neighbor_radius):
            seen_candidate_counts.append(len(candidate_data))
            return orig_sep(self_entity, pos, candidate_data, neighbor_radius)

        monkeypatch.setattr(SteeringSystem, "_separation", staticmethod(spy_sep))

        # Local cluster at origin + one flockmate with Cohesion+Alignment+Separation
        a1 = _make_agent(steering_world, x=0.0, y=0.0)
        a1.get_component(SteeringAgentComponent)._velocity = Vector2(20.0, 0.0)
        a1.add_component(SeparationBehavior(weight=1.0, neighbor_radius=50.0))
        a1.add_component(CohesionBehavior(weight=1.0, neighbor_radius=60.0))
        a1.add_component(AlignmentBehavior(weight=1.0, neighbor_radius=60.0))

        a2 = _make_agent(steering_world, x=20.0, y=0.0)
        a2.get_component(SteeringAgentComponent)._velocity = Vector2(0.0, 40.0)

        # Distant cluster far outside spatial window
        for i in range(25):
            far = _make_agent(steering_world, x=5000.0 + i * 20.0, y=5000.0)
            far.add_component(SeparationBehavior(weight=1.0, neighbor_radius=50.0))

        steering_world.update(0.1)

        # a1 only evaluated nearby cell candidates (2), not all 27 agents in the world
        assert seen_candidate_counts[0] < 10
        assert a1.get_component(SteeringAgentComponent)._velocity.y > 0.0  # Aligned with a2

        # Exact equivalence against isolated 2-agent world without distant agents
        ref_world = steering_world.__class__()
        ref_world.add_system(SteeringSystem())
        r1 = _make_agent(ref_world, x=0.0, y=0.0)
        r1.get_component(SteeringAgentComponent)._velocity = Vector2(20.0, 0.0)
        r1.add_component(SeparationBehavior(weight=1.0, neighbor_radius=50.0))
        r1.add_component(CohesionBehavior(weight=1.0, neighbor_radius=60.0))
        r1.add_component(AlignmentBehavior(weight=1.0, neighbor_radius=60.0))
        r2 = _make_agent(ref_world, x=20.0, y=0.0)
        r2.get_component(SteeringAgentComponent)._velocity = Vector2(0.0, 40.0)
        ref_world.update(0.1)

        assert a1.get_component(Transform).x == pytest.approx(r1.get_component(Transform).x)
        assert a1.get_component(Transform).y == pytest.approx(r1.get_component(Transform).y)


# ---------------------------------------------------------------------------
# 3D integration tests (Transform3D)
# ---------------------------------------------------------------------------

def _make_agent_3d(world, x=0.0, y=0.0, z=0.0, max_speed=150.0, max_force=300.0, mass=1.0):
    entity = world.create_entity("Agent3D")
    entity.add_component(Transform3D(x=x, y=y, z=z))
    entity.add_component(SteeringAgentComponent(
        max_speed=max_speed, max_force=max_force, mass=mass
    ))
    return entity


class TestSteeringSystem3D:
    def test_seek_moves_entity_in_z(self, steering_world):
        entity = _make_agent_3d(steering_world, x=0, y=0, z=0)
        entity.add_component(SeekBehavior(target_x=0, target_y=0, target_z=500))
        steering_world.update(0.1)
        t = entity.get_component(Transform3D)
        assert t.z > 0
        assert t.x == pytest.approx(0.0, abs=1e-6)

    def test_seek_3d_diagonal(self, steering_world):
        entity = _make_agent_3d(steering_world, x=0, y=0, z=0)
        entity.add_component(SeekBehavior(target_x=300, target_y=0, target_z=400))
        steering_world.update(0.1)
        t = entity.get_component(Transform3D)
        assert t.x > 0
        assert t.z > 0

    def test_2d_agent_ignores_z_velocity(self, steering_world):
        entity = _make_agent(steering_world, x=0, y=0)
        agent = entity.get_component(SteeringAgentComponent)
        agent._velocity = Vector3(50, 0, 999)
        entity.add_component(SeekBehavior(target_x=0, target_y=0))
        steering_world.update(0.1)
        assert agent._velocity.z == pytest.approx(0.0)

    def test_separation_respects_z_distance(self, steering_world):
        e1 = _make_agent_3d(steering_world, x=0, y=0, z=0)
        e1.add_component(SeparationBehavior(weight=1.0, neighbor_radius=100))
        e2 = _make_agent_3d(steering_world, x=10, y=0, z=0)
        e2.add_component(SeparationBehavior(weight=1.0, neighbor_radius=100))
        # Far away in z — outside radius, should not be affected
        e3 = _make_agent_3d(steering_world, x=10, y=0, z=500)
        e3.add_component(SeparationBehavior(weight=1.0, neighbor_radius=100))
        steering_world.update(0.1)
        t1 = e1.get_component(Transform3D)
        t3 = e3.get_component(Transform3D)
        assert t3.z == pytest.approx(500.0)  # unmoved
        assert t1.x != pytest.approx(0.0) or t1.y != pytest.approx(0.0) or t1.z != pytest.approx(0.0)

    def test_mixed_2d_3d_flocking_uses_3d_distance(self, steering_world):
        e2d = _make_agent(steering_world, x=0, y=0)
        e2d.add_component(SeparationBehavior(weight=1.0, neighbor_radius=100))
        # 3D agent directly above the 2D agent, within XY radius but 50 units in z
        e3d = _make_agent_3d(steering_world, x=10, y=0, z=50)
        e3d.add_component(SeparationBehavior(weight=1.0, neighbor_radius=100))
        steering_world.update(0.1)
        t2d = e2d.get_component(Transform)
        # 3D distance is sqrt(10^2 + 50^2) < 100, so they still repel — in z direction for e3d
        t3d = e3d.get_component(Transform3D)
        assert t3d.z != pytest.approx(50.0)

    def test_wander_3d_stays_in_3d(self, steering_world):
        entity = _make_agent_3d(steering_world, x=0, y=0, z=0)
        agent = entity.get_component(SteeringAgentComponent)
        agent._velocity = Vector3(10, 0, 0)
        entity.add_component(WanderBehavior(weight=1.0, circle_distance=60, circle_radius=30))
        steering_world.update(0.1)
        # Wander produces a 3D force; z velocity may be non-zero for 3D agents
        assert agent._velocity != Vector3.zero()

    def test_entity_with_both_transforms_prefers_3d(self, steering_world):
        entity = steering_world.create_entity("Both")
        entity.add_component(Transform(x=0, y=0))
        entity.add_component(Transform3D(x=0, y=0, z=0))
        entity.add_component(SteeringAgentComponent())
        entity.add_component(SeekBehavior(target_x=0, target_y=0, target_z=300))
        steering_world.update(0.1)
        t3d = entity.get_component(Transform3D)
        assert t3d.z > 0

