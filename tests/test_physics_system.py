import pytest
import math
from core.ecs import World, Entity
from core.vector import Vector2
from core.components.transform import Transform
from core.components.rigidbody import Rigidbody2D
from core.components.colliders import BoxCollider2D, CircleCollider2D, PolygonCollider2D
from core.systems.physics_system import PhysicsSystem, SpatialHashGrid, _Body, CollisionInfo


@pytest.fixture
def physics_world():
    world = World()
    world.add_system(PhysicsSystem(gravity_x=0.0, gravity_y=0.0))
    return world


@pytest.fixture
def gravity_world():
    world = World()
    world.add_system(PhysicsSystem(gravity_x=0.0, gravity_y=980.0))
    return world


def _make_body(world, x=0, y=0, body_type="dynamic", collider=None, **rb_kw):
    entity = world.create_entity("Body")
    entity.add_component(Transform(x=x, y=y))
    entity.add_component(Rigidbody2D(body_type=body_type, use_gravity=False, **rb_kw))
    if collider is None:
        collider = BoxCollider2D(width=50, height=50)
    entity.add_component(collider)
    return entity


# ---------------------------------------------------------------------------
# Rigidbody2D component tests
# ---------------------------------------------------------------------------

class TestRigidbody2D:
    def test_defaults(self):
        rb = Rigidbody2D()
        assert rb.is_dynamic is True
        assert rb.mass == 1.0
        assert rb.use_gravity is True
        assert rb.velocity == Vector2(0, 0)

    def test_body_type_static(self):
        rb = Rigidbody2D(body_type="static")
        assert rb.is_static is True
        assert rb.is_dynamic is False

    def test_body_type_kinematic(self):
        rb = Rigidbody2D(is_kinematic=True)
        assert rb.is_kinematic is True

    def test_apply_force(self):
        rb = Rigidbody2D()
        rb.apply_force(10, 20)
        assert rb.force_x == 10
        assert rb.force_y == 20

    def test_apply_impulse(self):
        rb = Rigidbody2D(mass=2.0)
        rb.apply_impulse(10, 0)
        assert rb.velocity.x == pytest.approx(5.0)

    def test_apply_impulse_static_ignored(self):
        rb = Rigidbody2D(body_type="static")
        rb.apply_impulse(10, 0)
        assert rb.velocity.x == 0.0

    def test_clear_forces(self):
        rb = Rigidbody2D()
        rb.apply_force(10, 20)
        rb.apply_torque(5)
        rb.clear_forces()
        assert rb.force_x == 0
        assert rb.force_y == 0
        assert rb.torque == 0

    def test_elasticity_alias(self):
        rb = Rigidbody2D(restitution=0.5)
        assert rb.elasticity == 0.5
        rb.elasticity = 0.8
        assert rb.restitution == 0.8

    def test_freeze_rotation(self):
        rb = Rigidbody2D(freeze_rotation=True)
        assert rb.can_rotate is False


# ---------------------------------------------------------------------------
# Collider component tests
# ---------------------------------------------------------------------------

class TestBoxCollider2D:
    def test_defaults(self):
        c = BoxCollider2D()
        assert c.width is None
        assert c.height is None
        assert c.is_trigger is False

    def test_offset(self):
        c = BoxCollider2D(offset_x=10, offset_y=20)
        assert c.offset.x == 10
        assert c.offset.y == 20


class TestCircleCollider2D:
    def test_defaults(self):
        c = CircleCollider2D()
        assert c.radius is None
        assert c.is_trigger is False

    def test_custom_radius(self):
        c = CircleCollider2D(radius=30)
        assert c.radius == 30


class TestPolygonCollider2D:
    def test_defaults_triangle(self):
        c = PolygonCollider2D()
        assert len(c.points) == 3

    def test_custom_points(self):
        pts = [(0, 0), (10, 0), (10, 10), (0, 10)]
        c = PolygonCollider2D(points=pts)
        assert len(c.points) == 4

    def test_too_few_points_default(self):
        c = PolygonCollider2D(points=[(0, 0)])
        assert len(c.points) == 3  # Defaults to triangle


# ---------------------------------------------------------------------------
# SpatialHashGrid tests
# ---------------------------------------------------------------------------

class TestSpatialHashGrid:
    def test_insert_and_query(self):
        grid = SpatialHashGrid(cell_size=64)
        e = Entity("E")
        grid.insert(e, 0, 0, 50, 50)
        results = grid.query(0, 0, 50, 50)
        assert e in results

    def test_query_no_overlap(self):
        grid = SpatialHashGrid(cell_size=64)
        e = Entity("E")
        grid.insert(e, 0, 0, 10, 10)
        results = grid.query(1000, 1000, 1100, 1100)
        assert e not in results

    def test_remove(self):
        grid = SpatialHashGrid(cell_size=64)
        e = Entity("E")
        grid.insert(e, 0, 0, 50, 50)
        grid.remove(e)
        results = grid.query(0, 0, 50, 50)
        assert e not in results

    def test_move(self):
        grid = SpatialHashGrid(cell_size=64)
        e = Entity("E")
        grid.insert(e, 0, 0, 50, 50)
        grid.move(e, 500, 500, 550, 550)
        assert e not in grid.query(0, 0, 50, 50)
        assert e in grid.query(500, 500, 550, 550)

    def test_clear(self):
        grid = SpatialHashGrid(cell_size=64)
        e = Entity("E")
        grid.insert(e, 0, 0, 50, 50)
        grid.clear()
        assert len(grid.cells) == 0


# ---------------------------------------------------------------------------
# PhysicsSystem integration tests
# ---------------------------------------------------------------------------

class TestPhysicsIntegration:
    def test_gravity_moves_dynamic_body(self, gravity_world):
        entity = gravity_world.create_entity("Ball")
        entity.add_component(Transform(x=0, y=0))
        entity.add_component(Rigidbody2D(body_type="dynamic", use_gravity=True))
        entity.add_component(CircleCollider2D(radius=10))
        gravity_world.update(0.1)
        t = entity.get_component(Transform)
        assert t.y > 0

    def test_static_body_does_not_move(self, gravity_world):
        entity = gravity_world.create_entity("Wall")
        entity.add_component(Transform(x=100, y=100))
        entity.add_component(Rigidbody2D(body_type="static"))
        entity.add_component(BoxCollider2D(width=50, height=50))
        gravity_world.update(0.1)
        t = entity.get_component(Transform)
        assert t.x == pytest.approx(100.0)
        assert t.y == pytest.approx(100.0)

    def test_kinematic_body_uses_velocity(self, physics_world):
        entity = _make_body(physics_world, x=0, y=0, body_type="kinematic",
                            velocity_x=100, velocity_y=0)
        physics_world.update(0.1)
        t = entity.get_component(Transform)
        assert t.x == pytest.approx(10.0, abs=0.5)

    def test_linear_damping(self, physics_world):
        entity = _make_body(physics_world, x=0, y=0,
                            velocity_x=100, linear_damping=5.0)
        rb = entity.get_component(Rigidbody2D)
        physics_world.update(0.1)
        assert abs(rb.velocity.x) < 100

    def test_zero_dt_no_update(self, physics_world):
        entity = _make_body(physics_world, x=0, y=0, velocity_x=100)
        physics_world.update(0.0)
        t = entity.get_component(Transform)
        assert t.x == pytest.approx(0.0)


class TestCollisionDetection:
    def test_box_box_overlap(self, physics_world):
        e1 = _make_body(physics_world, x=0, y=0,
                        collider=BoxCollider2D(width=50, height=50))
        e2 = _make_body(physics_world, x=30, y=0,
                        collider=BoxCollider2D(width=50, height=50))
        physics_world.update(0.016)
        t1 = e1.get_component(Transform)
        t2 = e2.get_component(Transform)
        # After resolution, they should be pushed apart
        assert t2.x - t1.x > 30

    def test_circle_circle_overlap(self, physics_world):
        e1 = _make_body(physics_world, x=0, y=0,
                        collider=CircleCollider2D(radius=25))
        e2 = _make_body(physics_world, x=30, y=0,
                        collider=CircleCollider2D(radius=25))
        physics_world.update(0.016)
        t1 = e1.get_component(Transform)
        t2 = e2.get_component(Transform)
        dist = abs(t2.x - t1.x)
        # Bodies should be pushed apart (distance increases from initial 30)
        assert dist > 30

    def test_no_collision_far_apart(self, physics_world):
        e1 = _make_body(physics_world, x=0, y=0,
                        collider=BoxCollider2D(width=10, height=10))
        e2 = _make_body(physics_world, x=1000, y=0,
                        collider=BoxCollider2D(width=10, height=10))
        physics_world.update(0.016)
        t2 = e2.get_component(Transform)
        assert t2.x == pytest.approx(1000.0, abs=0.1)

    def test_trigger_collider_no_resolution(self, physics_world):
        e1 = _make_body(physics_world, x=0, y=0,
                        collider=BoxCollider2D(width=50, height=50, is_trigger=True))
        e2 = _make_body(physics_world, x=10, y=0,
                        collider=BoxCollider2D(width=50, height=50))
        physics_world.update(0.016)
        t1 = e1.get_component(Transform)
        # Trigger should not push
        assert t1.x == pytest.approx(0.0, abs=0.5)


class TestCollisionHelpers:
    def test_box_box_collision_no_overlap(self):
        ps = PhysicsSystem()
        a = _Body()
        a.center = Vector2(0, 0)
        a.half_w = 10
        a.half_h = 10
        b = _Body()
        b.center = Vector2(100, 0)
        b.half_w = 10
        b.half_h = 10
        assert ps._box_box_collision(a, b) is None

    def test_box_box_collision_overlap(self):
        ps = PhysicsSystem()
        a = _Body()
        a.center = Vector2(0, 0)
        a.half_w = 20
        a.half_h = 20
        b = _Body()
        b.center = Vector2(15, 0)
        b.half_w = 20
        b.half_h = 20
        result = ps._box_box_collision(a, b)
        assert result is not None
        assert result["penetration"] > 0

    def test_circle_circle_no_overlap(self):
        ps = PhysicsSystem()
        a = _Body()
        a.center = Vector2(0, 0)
        a.radius = 10
        b = _Body()
        b.center = Vector2(100, 0)
        b.radius = 10
        assert ps._circle_circle_collision(a, b) is None

    def test_circle_circle_overlap(self):
        ps = PhysicsSystem()
        a = _Body()
        a.center = Vector2(0, 0)
        a.radius = 20
        b = _Body()
        b.center = Vector2(15, 0)
        b.radius = 20
        result = ps._circle_circle_collision(a, b)
        assert result is not None
        assert result["penetration"] > 0


class TestCollisionInfo:
    def test_collision_info_fields(self):
        info = CollisionInfo(Vector2(1, 0), 5.0)
        assert info.normal == Vector2(1, 0)
        assert info.penetration == 5.0


class TestPhysicsRaycast:
    def test_raycast_hits_box(self, physics_world):
        _make_body(physics_world, x=100, y=0,
                    collider=BoxCollider2D(width=50, height=50))
        ps = physics_world.get_system(PhysicsSystem)
        hits = ps.raycast(Vector2(0, 0), Vector2(1, 0), max_distance=200)
        assert len(hits) >= 1
        assert hits[0]["distance"] < 200

    def test_raycast_hits_circle(self, physics_world):
        _make_body(physics_world, x=100, y=0,
                    collider=CircleCollider2D(radius=25))
        ps = physics_world.get_system(PhysicsSystem)
        hits = ps.raycast(Vector2(0, 0), Vector2(1, 0), max_distance=200)
        assert len(hits) >= 1

    def test_raycast_misses(self, physics_world):
        _make_body(physics_world, x=100, y=100,
                    collider=BoxCollider2D(width=10, height=10))
        ps = physics_world.get_system(PhysicsSystem)
        hits = ps.raycast(Vector2(0, 0), Vector2(1, 0), max_distance=200)
        assert len(hits) == 0

    def test_raycast_first(self, physics_world):
        _make_body(physics_world, x=100, y=0,
                    collider=BoxCollider2D(width=50, height=50))
        ps = physics_world.get_system(PhysicsSystem)
        hit = ps.raycast_first(Vector2(0, 0), Vector2(1, 0), max_distance=200)
        assert hit is not None

    def test_raycast_zero_direction(self, physics_world):
        ps = physics_world.get_system(PhysicsSystem)
        hits = ps.raycast(Vector2(0, 0), Vector2(0, 0), max_distance=200)
        assert hits == []


class TestPhysicsAreaQuery:
    def test_overlap_box(self, physics_world):
        entity = _make_body(physics_world, x=50, y=50,
                            collider=BoxCollider2D(width=20, height=20))
        # Force a physics step to build bodies
        physics_world.update(0.016)
        ps = physics_world.get_system(PhysicsSystem)
        results = ps.overlap_box(Vector2(50, 50), Vector2(100, 100))
        assert entity in results

    def test_overlap_circle(self, physics_world):
        entity = _make_body(physics_world, x=50, y=50,
                            collider=CircleCollider2D(radius=10))
        physics_world.update(0.016)
        ps = physics_world.get_system(PhysicsSystem)
        results = ps.overlap_circle(Vector2(50, 50), 100)
        assert entity in results


class TestStaticBroadphaseOptimization:
    def test_static_static_pairs_skip_broadphase_query(self, physics_world, monkeypatch):
        ps = physics_world.get_system(PhysicsSystem)
        _make_body(physics_world, x=0, y=0, body_type="static",
                   collider=BoxCollider2D(width=50, height=50))
        no_rb = physics_world.create_entity("WallNoRB")
        no_rb.add_component(Transform(x=10, y=0))
        no_rb.add_component(BoxCollider2D(width=50, height=50))

        query_calls = 0
        narrow_calls = 0
        orig_query = ps.grid.query
        orig_check = ps._check_collision

        def spy_query(*args, **kwargs):
            nonlocal query_calls
            query_calls += 1
            return orig_query(*args, **kwargs)

        def spy_check(*args, **kwargs):
            nonlocal narrow_calls
            narrow_calls += 1
            return orig_check(*args, **kwargs)

        monkeypatch.setattr(ps.grid, "query", spy_query)
        monkeypatch.setattr(ps, "_check_collision", spy_check)

        physics_world.update(0.016)
        assert query_calls == 0
        assert narrow_calls == 0

    def test_dynamic_still_collides_with_static(self, physics_world):
        dyn = _make_body(physics_world, x=0, y=0, body_type="dynamic",
                         collider=BoxCollider2D(width=50, height=50))
        static = _make_body(physics_world, x=30, y=0, body_type="static",
                            collider=BoxCollider2D(width=50, height=50))
        physics_world.update(0.016)
        assert dyn.get_component(Transform).x < 0.0
        assert static.get_component(Transform).x == pytest.approx(30.0)


class TestPolygonColliderTransform:
    def test_world_points_apply_scale_and_rotation_and_inverse_roundtrips(self):
        ps = PhysicsSystem()
        poly = PolygonCollider2D(
            points=[(20.0, 0.0), (0.0, 10.0), (-20.0, -10.0)],
            offset_x=5.0,
            offset_y=-5.0,
            rotation=45.0,
        )
        tr = Transform(x=100.0, y=200.0, rotation=45.0, scale_x=2.0, scale_y=3.0)

        world_pts = ps._polygon_world_points(tr, poly)
        # First vertex (20, 0) scaled -> (40, 0), rotated 90 deg -> (0, 40), shifted -> (105, 235)
        assert world_pts[0].x == pytest.approx(105.0, abs=1e-4)
        assert world_pts[0].y == pytest.approx(235.0, abs=1e-4)

        for local_pt, world_pt in zip(poly.points, world_pts):
            recovered = poly.world_to_local_point(tr, world_pt.x, world_pt.y)
            assert recovered.x == pytest.approx(local_pt.x, abs=1e-4)
            assert recovered.y == pytest.approx(local_pt.y, abs=1e-4)

    def test_rotated_polygon_collider_physics_collision(self, physics_world):
        # Wide bar 100x10 rotated by 90 deg becomes tall bar 10x100 along Y axis
        bar = physics_world.create_entity("RotatedBar")
        bar.add_component(Transform(x=0.0, y=0.0, rotation=90.0))
        bar.add_component(Rigidbody2D(body_type="static", use_gravity=False))
        bar.add_component(PolygonCollider2D(
            points=[(-50.0, -5.0), (50.0, -5.0), (50.0, 5.0), (-50.0, 5.0)]
        ))

        probe = physics_world.create_entity("Probe")
        probe.add_component(Transform(x=2.0, y=40.0))
        probe.add_component(Rigidbody2D(body_type="dynamic", use_gravity=False))
        probe.add_component(CircleCollider2D(radius=6.0))

        physics_world.update(0.016)
        # Should be pushed outward along +X away from the vertical rotated bar
        assert probe.get_component(Transform).x > 2.0


class TestPhysicsBodyCaching:
    def test_raycast_and_overlap_reuse_cached_bodies_after_update(self, physics_world, monkeypatch):
        ps = physics_world.get_system(PhysicsSystem)
        target = _make_body(
            physics_world,
            x=100.0,
            y=0.0,
            body_type="static",
            collider=BoxCollider2D(width=40, height=40),
        )
        physics_world.update(0.016)

        collect_calls = 0
        orig_collect = ps._collect_bodies

        def spy_collect(*args, **kwargs):
            nonlocal collect_calls
            collect_calls += 1
            return orig_collect(*args, **kwargs)

        monkeypatch.setattr(ps, "_collect_bodies", spy_collect)

        hits = ps.raycast(Vector2(0, 0), Vector2(1, 0), max_distance=200)
        assert len(hits) == 1 and hits[0]["entity"] is target
        assert target in ps.overlap_box(Vector2(100, 0), Vector2(30, 30))
        assert target in ps.overlap_circle(Vector2(100, 0), 30)
        assert collect_calls == 0

        # Moving transform manually after update still reflects accurately without full rebuild
        target.get_component(Transform).x = 500.0
        assert ps.raycast(Vector2(0, 0), Vector2(1, 0), max_distance=200) == []
        hits_moved = ps.raycast(Vector2(0, 0), Vector2(1, 0), max_distance=600)
        assert len(hits_moved) == 1 and hits_moved[0]["entity"] is target
        assert target in ps.overlap_box(Vector2(500, 0), Vector2(30, 30))
        assert collect_calls == 0

    def test_polygon_decomposition_cached_across_translating_ticks(self, physics_world, monkeypatch):
        ps = physics_world.get_system(PhysicsSystem)
        concave = physics_world.create_entity("ConcaveMover")
        concave.add_component(Transform(x=0.0, y=0.0))
        concave.add_component(Rigidbody2D(body_type="dynamic", use_gravity=False, velocity_x=60.0))
        concave.add_component(
            PolygonCollider2D(
                points=[(-20, -20), (20, -20), (5, 0), (20, 20), (-20, 20)]
            )
        )

        decomp_calls = 0
        orig_decomp = ps._decompose_polygon

        def spy_decomp(*args, **kwargs):
            nonlocal decomp_calls
            decomp_calls += 1
            return orig_decomp(*args, **kwargs)

        monkeypatch.setattr(ps, "_decompose_polygon", spy_decomp)

        for _ in range(10):
            physics_world.update(0.016)
        assert decomp_calls == 1

        # Changing rotation rotates the cached local decomposition without re-running ear-clipping
        concave.get_component(Transform).rotation = 45.0
        for _ in range(5):
            physics_world.update(0.016)
        assert decomp_calls == 1
