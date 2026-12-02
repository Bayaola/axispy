import numpy as np
import pytest

from core.ecs import World
from core.vector import Vector2
from core.math3d import Matrix4, Quaternion, Vector3
from core.components import (
    Transform,
    PolygonCollider2D,
    Transform3D,
    BoxCollider3D,
    SphereCollider3D,
    Rigidbody3D,
    ParticleEmitter3D,
    ButtonComponent,
)
from core.systems.physics_system import PhysicsSystem
from core.systems.physics3d_system import Physics3DSystem
from core.systems.particle3d_system import Particle3DSystem
from core.systems.render3d_system import _build_particle_vertices
from core.ui_raster import render_ui_entity_surface, get_ui_surface_version


def test_matrix4_pure_python_ops_and_numpy_compat():
    pos = Vector3(3.0, -4.0, 5.0)
    rot = Quaternion.from_euler(15.0, 45.0, -10.0)
    scale = Vector3(2.0, 1.5, 0.5)
    m = Matrix4.from_trs(pos, rot, scale)

    # Inverse round-trip
    inv = m.inverse()
    ident = m * inv
    assert ident == Matrix4.identity()

    # Point transform and inverse transform
    p = Vector3(1.0, 2.0, -3.0)
    tp = m * p
    back = inv * tp
    assert back.x == pytest.approx(p.x, abs=1e-6)
    assert back.y == pytest.approx(p.y, abs=1e-6)
    assert back.z == pytest.approx(p.z, abs=1e-6)

    # Scale & quaternion extraction
    s = m.to_scale()
    assert (s.x, s.y, s.z) == pytest.approx((2.0, 1.5, 0.5), abs=1e-6)

    # GL bytes match transposed float32
    expected_bytes = np.ascontiguousarray(m._m.T, dtype=np.float32).tobytes()
    assert m.to_gl_bytes() == expected_bytes


def test_2d_polygon_decomp_cache_does_not_thrash_on_rotation():
    ps = PhysicsSystem()
    poly = PolygonCollider2D(
        points=[Vector2(-10, -10), Vector2(10, -10), Vector2(10, 10), Vector2(0, 2), Vector2(-10, 10)]
    )
    for angle in range(0, 360, 7):
        res = ps._get_local_polygon_decomp(poly, 1.0, 1.0, float(angle))
        assert len(res[1]) >= 2
    assert len(ps._polygon_decomp_cache) == 1


def test_3d_persistent_spatial_hash_and_large_body_separation():
    world = World()
    ps3d = Physics3DSystem(gravity=Vector3(0.0, 0.0, 0.0), cell_size=4.0)
    world.add_system(ps3d)

    # Huge static floor (> 64 cells) should go to _large_bodies
    floor = world.create_entity("Floor")
    floor.add_component(Transform3D(x=0.0, y=-1.0, z=0.0))
    floor.add_component(BoxCollider3D(size=Vector3(1000.0, 1.0, 1000.0)))
    floor.add_component(Rigidbody3D(body_type="static"))

    # Add 40 small spheres so len(bodies) > 32 (exercises grid path in overlap/raycast)
    spheres = []
    for i in range(40):
        e = world.create_entity(f"S{i}")
        e.add_component(Transform3D(x=float(i * 5), y=0.5, z=0.0))
        e.add_component(SphereCollider3D(radius=0.5))
        spheres.append(e)

    world.simulate(1.0 / 60.0)
    assert len(ps3d._large_bodies) == 1
    assert len(ps3d._grid) < 500

    # Overlap should find both the small sphere and the large floor
    hits = ps3d.overlap_sphere(Vector3(0.0, 0.0, 0.0), 1.5)
    assert floor in hits
    assert spheres[0] in hits


def test_ui_raster_dirty_version_skips_redundant_redraws():
    world = World()
    e = world.create_entity("Btn")
    btn = e.add_component(ButtonComponent(width=120, height=40, text="Play"))

    s1 = render_ui_entity_surface(e)
    v1 = get_ui_surface_version(e)
    s2 = render_ui_entity_surface(e)
    v2 = get_ui_surface_version(e)
    assert s1 is s2
    assert v1 == v2 == 1

    btn.text = "Resume"
    s3 = render_ui_entity_surface(e)
    v3 = get_ui_surface_version(e)
    assert s3 is s1
    assert v3 == 2


def test_3d_particles_soa_pipeline_and_compat():
    world = World()
    p3d = Particle3DSystem()
    world.add_system(p3d)

    e = world.create_entity("Emitter3D")
    e.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
    em = e.add_component(ParticleEmitter3D(
        emitting=False, max_particles=32, burst_count=5, lifetime_min=0.5, lifetime_max=0.5
    ))
    em.trigger_burst(1)
    world.simulate(0.1)

    assert len(em._particles) == 5
    verts = _build_particle_vertices(em)
    assert verts is not None
    assert verts.shape == (5 * 6, 12)

    # Advance past lifetime so particles expire cleanly
    world.simulate(0.5)
    assert len(em._particles) == 0
    assert _build_particle_vertices(em) is None
