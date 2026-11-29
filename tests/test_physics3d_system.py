import math

import pytest

from core.ecs import World
from core.components.transform3d import Transform3D
from core.components.rigidbody3d import Rigidbody3D
from core.components.colliders3d import (
    BoxCollider3D,
    SphereCollider3D,
    CapsuleCollider3D,
    MeshCollider3D,
)
from core.components.camera3d import Camera3D
from core.math3d import Vector3, Ray
from core.systems.physics3d_system import Physics3DSystem, CollisionInfo3D
from core.serializer import SceneSerializer


@pytest.fixture
def phys_world():
    world = World()
    world.add_system(Physics3DSystem(gravity=Vector3(0.0, -9.81, 0.0)))
    return world


def _step(world, system, n=1, dt=1.0 / 60.0):
    entities = list(world.entities)
    for _ in range(n):
        system.update(dt, entities)


def _make_body(world, pos=(0, 0, 0), collider=None, body_type="dynamic", **rb_kw):
    e = world.create_entity("Body")
    e.add_component(Transform3D(x=pos[0], y=pos[1], z=pos[2]))
    e.add_component(Rigidbody3D(body_type=body_type, **rb_kw))
    e.add_component(collider if collider is not None else BoxCollider3D(size=(1, 1, 1)))
    return e


# ---------------------------------------------------------------------------
# Component tests
# ---------------------------------------------------------------------------

class TestRigidbody3D:
    def test_defaults(self):
        rb = Rigidbody3D()
        assert rb.body_type == Rigidbody3D.BODY_TYPE_DYNAMIC
        assert rb.mass == 1.0
        assert rb.use_gravity is True
        assert rb.is_dynamic is True

    def test_static_and_kinematic(self):
        assert Rigidbody3D(body_type="static").is_dynamic is False
        assert Rigidbody3D(body_type="kinematic").is_kinematic is True
        rb = Rigidbody3D(is_kinematic=True)
        assert rb.body_type == Rigidbody3D.BODY_TYPE_KINEMATIC

    def test_apply_impulse_dynamic(self):
        rb = Rigidbody3D(mass=2.0)
        rb.apply_impulse(Vector3(0, 4, 0))
        assert rb.velocity.y == pytest.approx(2.0)

    def test_apply_impulse_static_ignored(self):
        rb = Rigidbody3D(body_type="static")
        rb.apply_impulse(Vector3(0, 4, 0))
        assert rb.velocity.sqr_magnitude() == 0.0

    def test_velocity_tuple_coercion(self):
        rb = Rigidbody3D(velocity=(1.0, 2.0, 3.0))
        assert isinstance(rb.velocity, Vector3)
        assert rb.velocity == Vector3(1, 2, 3)

    def test_invalid_body_type_falls_back(self):
        assert Rigidbody3D(body_type="bogus").body_type == Rigidbody3D.BODY_TYPE_DYNAMIC


class TestColliders3D:
    def test_box_half_extents(self):
        c = BoxCollider3D(size=(2, 4, 6))
        assert c.half_extents == Vector3(1, 2, 3)

    def test_capsule_axis_validation(self):
        assert CapsuleCollider3D(axis="q").axis == "y"
        assert CapsuleCollider3D(axis="X").axis == "x"

    def test_mesh_collider_defaults(self):
        c = MeshCollider3D()
        assert c.half_extents == Vector3(0.5, 0.5, 0.5)
        assert c.use_mesh_bounds is True


# ---------------------------------------------------------------------------
# Simulation tests
# ---------------------------------------------------------------------------

class TestPhysics3DSimulation:
    def test_dynamic_body_falls_and_rests_on_static_box(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        ground = _make_body(phys_world, pos=(0, -0.5, 0), body_type="static",
                            collider=BoxCollider3D(size=(40, 1, 40)))
        ball = _make_body(phys_world, pos=(0, 3, 0),
                          collider=SphereCollider3D(radius=0.5), mass=1.0)
        _step(phys_world, system, n=600)
        tr = ball.get_component(Transform3D)
        # sphere radius 0.5 resting on top of ground (top at y=0)
        assert tr.y == pytest.approx(0.5, abs=0.05)
        assert ball.get_component(Rigidbody3D).velocity.sqr_magnitude() < 0.01

    def test_box_settles_at_rest_height(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        _make_body(phys_world, pos=(0, -0.5, 0), body_type="static",
                   collider=BoxCollider3D(size=(40, 1, 40)))
        crate = _make_body(phys_world, pos=(0, 3, 0), collider=BoxCollider3D(size=(1, 1, 1)))
        _step(phys_world, system, n=600)
        tr = crate.get_component(Transform3D)
        assert tr.y == pytest.approx(0.5, abs=0.05)

    def test_static_body_does_not_move(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        wall = _make_body(phys_world, pos=(0, 5, 0), body_type="static")
        _step(phys_world, system, n=60)
        assert wall.get_component(Transform3D).y == pytest.approx(5.0)

    def test_capsule_rests_on_ground(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        _make_body(phys_world, pos=(0, -0.5, 0), body_type="static",
                   collider=BoxCollider3D(size=(40, 1, 40)))
        cap = _make_body(phys_world, pos=(0, 3, 0),
                         collider=CapsuleCollider3D(radius=0.4, height=1.0, axis="y"))
        _step(phys_world, system, n=600)
        tr = cap.get_component(Transform3D)
        # capsule total height = height + 2*radius = 1.8 -> center rests at 0.9
        assert tr.y == pytest.approx(0.9, abs=0.08)

    def test_impulse_pushes_dynamic_body(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        ball = _make_body(phys_world, pos=(0, 5, 0),
                          collider=SphereCollider3D(radius=0.5), mass=1.0)
        rb = ball.get_component(Rigidbody3D)
        rb.apply_impulse(Vector3(10.0, 0.0, 0.0))
        _step(phys_world, system, n=10)
        tr = ball.get_component(Transform3D)
        assert tr.x > 0.5

    def test_collision_enter_event(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        _make_body(phys_world, pos=(0, -0.5, 0), body_type="static",
                   collider=BoxCollider3D(size=(40, 1, 40)))
        ball = _make_body(phys_world, pos=(0, 3, 0),
                          collider=SphereCollider3D(radius=0.5))
        events = []
        ball.events.subscribe("collision_enter", lambda other, info: events.append((other, info)))
        _step(phys_world, system, n=600)
        assert len(events) >= 1
        info = events[0][1]
        assert isinstance(info, CollisionInfo3D)
        # convention (same as 2D): normal points from the notified entity toward the other body
        assert abs(info.normal.y) == pytest.approx(1.0, abs=0.2)

    def test_trigger_pair_does_not_resolve(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        sensor = _make_body(phys_world, pos=(0, 0, 0), body_type="static",
                            collider=BoxCollider3D(size=(4, 4, 4), is_trigger=True))
        ball = _make_body(phys_world, pos=(0, 0, 0), use_gravity=False,
                          collider=SphereCollider3D(radius=0.5))
        entered = []
        ball.events.subscribe("collision_enter", lambda other, info: entered.append(other))
        _step(phys_world, system, n=5)
        # trigger generates events but no positional response
        assert len(entered) >= 1
        assert ball.get_component(Transform3D).y == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Query API tests
# ---------------------------------------------------------------------------

class TestPhysics3DQueries:
    def test_raycast_hits_ordered_nearest_first(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        _make_body(phys_world, pos=(0, 0, 5), body_type="static",
                   collider=SphereCollider3D(radius=0.5))
        _make_body(phys_world, pos=(0, 0, 10), body_type="static",
                   collider=SphereCollider3D(radius=0.5))
        hits = system.raycast(Vector3(0, 0, 0), Vector3(0, 0, 1), max_distance=50.0)
        assert len(hits) == 2
        assert hits[0]["distance"] < hits[1]["distance"]
        assert hits[0]["point"].z == pytest.approx(4.5, abs=0.01)

    def test_raycast_first_returns_none_on_miss(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        assert system.raycast_first(Vector3(0, 10, 0), Vector3(0, 1, 0)) is None

    def test_overlap_sphere_finds_bodies(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        target = _make_body(phys_world, pos=(3, 0, 0), body_type="static",
                            collider=SphereCollider3D(radius=0.5))
        found = system.overlap_sphere(Vector3(0, 0, 0), 4.0)
        assert target in found
        assert system.overlap_sphere(Vector3(0, 0, 0), 1.0) == []

    def test_overlap_box_finds_body(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        target = _make_body(phys_world, pos=(2, 0, 0), body_type="static")
        found = system.overlap_box(Vector3(0, 0, 0), Vector3(3, 3, 3))
        assert target in found

    def test_screen_to_ray_perspective(self, phys_world):
        system = phys_world.get_system(Physics3DSystem)
        cam_e = phys_world.create_entity("Cam")
        cam_e.add_component(Transform3D(x=0, y=0, z=0))
        cam = Camera3D(fov=60.0)
        cam_e.add_component(cam)
        # center of screen should produce a ray along camera forward (+Z? depends on convention)
        ray = system.screen_to_ray(cam, 320.0, 180.0, 640.0, 360.0)
        assert isinstance(ray, Ray)
        assert ray.direction.sqr_magnitude() == pytest.approx(1.0, abs=1e-4)
        assert system.screen_to_ray(cam, 320, 180, 0, 360) is None


# ---------------------------------------------------------------------------
# Serializer round-trip
# ---------------------------------------------------------------------------

class TestPhysics3DSerialization:
    def test_rigidbody_round_trip(self):
        rb = Rigidbody3D(body_type="kinematic", mass=3.5, restitution=0.4,
                         friction=0.7, linear_damping=0.2, angular_damping=0.3,
                         freeze_rotation=True, gravity_scale=0.5,
                         velocity=(1, 2, 3), angular_velocity=(0, 1, 0))
        data = SceneSerializer._rigidbody3d_to_data(rb)
        rb2 = SceneSerializer._rigidbody3d_from_data(data)
        assert rb2.body_type == "kinematic"
        assert rb2.mass == pytest.approx(3.5)
        assert rb2.restitution == pytest.approx(0.4)
        assert rb2.velocity == Vector3(1, 2, 3)
        assert rb2.angular_velocity == Vector3(0, 1, 0)
        assert rb2.freeze_rotation is True
        assert rb2.gravity_scale == pytest.approx(0.5)

    def test_collider_round_trips(self):
        cases = [
            BoxCollider3D(size=(2, 3, 4), is_trigger=True, category_mask=2, collision_mask=8),
            SphereCollider3D(radius=1.25, offset=(1, 2, 3)),
            CapsuleCollider3D(radius=0.3, height=1.5, axis="z"),
            MeshCollider3D(mesh_path="meshes/x.obj", half_extents=(1, 2, 3), use_mesh_bounds=False),
        ]
        SceneSerializer._ensure_default_component_codecs()
        for comp in cases:
            codec = SceneSerializer._component_codecs_by_type[type(comp)]
            data = codec["to_data"](comp)
            comp2 = codec["from_data"](data)
            assert type(comp2) is type(comp)

    def test_box_collider_field_values(self):
        c = BoxCollider3D(size=(2, 2, 2), is_trigger=True, category_mask=4, collision_mask=12)
        data = SceneSerializer._box_collider3d_to_data(c)
        c2 = SceneSerializer._box_collider3d_from_data(data)
        assert c2.size == Vector3(2, 2, 2)
        assert c2.is_trigger is True
        assert c2.category_mask == 4
        assert c2.collision_mask == 12

    def test_scene_with_physics_components_serializes(self, phys_world):
        e = phys_world.create_entity("Crate")
        e.add_component(Transform3D(x=1, y=2, z=3))
        e.add_component(Rigidbody3D(body_type="dynamic", mass=2.0))
        e.add_component(BoxCollider3D(size=(1, 1, 1)))
        scene = __import__("core.scene", fromlist=["Scene"]).Scene("T")
        for ent in phys_world.entities:
            scene.world.entities.append(ent)
        js = SceneSerializer.to_json(scene)
        scene2 = SceneSerializer.from_json(js)
        names = [ent.name for ent in scene2.world.entities]
        assert "Crate" in names
