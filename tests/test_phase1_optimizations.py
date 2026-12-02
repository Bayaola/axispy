import math
import pytest

from core.ecs import World
from core.vector import Vector2
from core.math3d import Vector3
from core.components import (
    Transform,
    BoxCollider2D,
    Rigidbody2D,
    SteeringAgentComponent,
    SeekBehavior,
    Transform3D,
    BoxCollider3D,
    Rigidbody3D,
    Animator3D,
)
from core.systems.physics_system import PhysicsSystem
from core.systems.physics3d_system import Physics3DSystem
from core.systems.steering_system import SteeringSystem


def test_2d_raycast_inf_distance_with_populated_grid():
    world = World()
    ps = PhysicsSystem()
    world.add_system(ps)

    box = world.create_entity("Target")
    box.add_component(Transform(x=200.0, y=0.0))
    box.add_component(BoxCollider2D(width=40.0, height=40.0))

    # Populate spatial hash grid via update()
    world.simulate(1.0 / 60.0)
    assert ps.grid.cells

    # Axis-aligned ray with default max_distance=inf (d.y == 0.0 -> 0 * inf = nan previously)
    hits = ps.raycast(Vector2(0.0, 0.0), Vector2(1.0, 0.0))
    assert len(hits) == 1
    assert hits[0]["entity"] is box
    assert hits[0]["normal"] == Vector2(-1.0, 0.0)

    # Ray pointing away from grid should return empty without OverflowError
    assert ps.raycast(Vector2(500.0, 0.0), Vector2(1.0, 0.0)) == []


def test_2d_ray_aabb_thin_box_normal():
    ps = PhysicsSystem()
    hit = ps._ray_aabb(
        Vector2(-10.0, 0.0),
        Vector2(1.0, 0.0),
        100.0,
        Vector2(0.0, 0.0),
        half_w=1e-5,
        half_h=10.0,
    )
    assert hit is not None
    assert hit["normal"] == Vector2(-1.0, 0.0)


def test_2d_dynamic_bounces_off_static_floor():
    world = World()
    ps = PhysicsSystem(gravity_x=0.0, gravity_y=0.0)
    world.add_system(ps)

    floor = world.create_entity("Floor")
    floor.add_component(Transform(x=0.0, y=50.0))
    floor.add_component(BoxCollider2D(width=200.0, height=20.0))
    floor.add_component(Rigidbody2D(body_type="static", restitution=0.0))

    ball = world.create_entity("Ball")
    ball.add_component(Transform(x=0.0, y=32.0))
    ball.add_component(BoxCollider2D(width=20.0, height=20.0))
    rb = ball.add_component(Rigidbody2D(body_type="dynamic", velocity_y=100.0, restitution=0.8))

    world.simulate(1.0 / 60.0)
    assert rb.velocity_y < 0.0


def test_3d_broadphase_skips_static_pairs_and_bounces_off_static():
    world = World()
    ps3d = Physics3DSystem(gravity=Vector3(0.0, 0.0, 0.0))
    world.add_system(ps3d)

    s1 = world.create_entity("S1")
    s1.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
    s1.add_component(BoxCollider3D(size=Vector3(10.0, 1.0, 10.0)))
    s1.add_component(Rigidbody3D(body_type="static", restitution=0.0))

    s2 = world.create_entity("S2")
    s2.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
    s2.add_component(BoxCollider3D(size=Vector3(10.0, 1.0, 10.0)))
    s2.add_component(Rigidbody3D(body_type="static", restitution=0.0))

    bodies, _ = ps3d._get_bodies(world.entities)
    ps3d._sync_shapes(bodies)
    pairs = ps3d._broadphase_pairs(bodies)
    assert pairs == []

    ball = world.create_entity("Ball3D")
    ball.add_component(Transform3D(x=0.0, y=0.9, z=0.0))
    ball.add_component(BoxCollider3D(size=Vector3(1.0, 1.0, 1.0)))
    rb = ball.add_component(Rigidbody3D(body_type="dynamic", velocity_y=-10.0, restitution=0.8))

    world.simulate(1.0 / 60.0)
    assert rb.velocity_y > 0.0


def test_steering_seek_subtracts_current_velocity_and_wander_uses_new_angle():
    force = SteeringSystem._seek(
        Vector3(0.0, 0.0, 0.0),
        Vector3(100.0, 0.0, 0.0),
        100.0,
        current_vel=Vector3(100.0, 0.0, 0.0),
    )
    assert force.magnitude() == pytest.approx(0.0)

    # With wander_angle=0 and angle_change=45, 2D wander should still use new_angle
    # (just verify it returns finite force and updated angle)
    f, ang = SteeringSystem._wander(Vector2(1.0, 0.0), 100.0, 10.0, 5.0, 0.0, 45.0)
    assert math.isfinite(f.x) and math.isfinite(ang)


def test_animator3d_skips_recompute_when_paused_same_time(monkeypatch):
    anim = Animator3D(play_on_start=False)
    fake_clip = type("Clip", (), {"duration": 1.0})()
    fake_asset = object()
    monkeypatch.setattr(anim, "get_clip", lambda: fake_clip)
    monkeypatch.setattr(anim, "_ensure_asset", lambda: fake_asset)

    calls = {"n": 0}
    import core.mesh3d as mesh3d

    def fake_worlds(asset, clip, t):
        calls["n"] += 1
        return []

    def fake_palettes(asset, worlds):
        return [[[1, 0, 0, 0]]]

    monkeypatch.setattr(mesh3d, "compute_world_matrices", fake_worlds)
    monkeypatch.setattr(mesh3d, "compute_skin_palettes_from_worlds", fake_palettes)

    anim.update(0.016)
    anim.update(0.016)
    anim.update(0.016)
    assert calls["n"] == 1
