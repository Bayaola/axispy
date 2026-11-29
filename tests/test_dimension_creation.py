"""Tests for scene/project dimension plumbing and entity factories."""
import json

from core.scene import Scene
from core.serializer import SceneSerializer
from core import factories
from core.components import (
    Transform, Transform3D, CameraComponent, Camera3D, MeshRenderer,
    SpriteRenderer, Rigidbody3D, BoxCollider3D, SphereCollider3D,
    CapsuleCollider3D, DirectionalLight3D, PointLight3D, SpotLight3D,
    ParticleEmitter3D, SkinnedMeshRenderer, Animator3D,
)
from core.components.ui import ButtonComponent


# -- Scene dimension ---------------------------------------------------------

def test_scene_dimension_default_and_normalize():
    assert Scene("a").dimension == "2d"
    assert Scene("b", dimension="3D").dimension == "3d"
    assert Scene("c", dimension="bogus").dimension == "2d"
    assert Scene("d", dimension="3d").is_3d


def test_ensure_main_camera_2d():
    scene = Scene("s", dimension="2d")
    cam = scene.ensure_main_camera()
    assert cam.get_component(CameraComponent) is not None
    assert cam.get_component(Transform) is not None
    assert cam.get_component(Camera3D) is None


def test_ensure_main_camera_3d():
    scene = Scene("s", dimension="3d")
    cam = scene.ensure_main_camera()
    assert cam.get_component(Camera3D) is not None
    assert cam.get_component(Transform3D) is not None
    tr = cam.get_component(Transform3D)
    # Camera should be off-origin and looking toward the origin
    assert tr.world_position.z > 0


def test_ensure_main_camera_idempotent_3d():
    scene = Scene("s", dimension="3d")
    cam1 = scene.ensure_main_camera()
    cam2 = scene.ensure_main_camera()
    assert cam1 is cam2
    assert len(scene.world.entities) == 1


# -- Serialization ------------------------------------------------------------

def test_scene_dimension_roundtrip():
    scene = Scene("Level1", dimension="3d")
    scene.ensure_main_camera()
    data = json.loads(SceneSerializer.to_json(scene))
    assert data["dimension"] == "3d"

    loaded = SceneSerializer.from_json(SceneSerializer.to_json(scene))
    assert loaded.dimension == "3d"
    assert loaded.world.get_entity_by_id(
        next(iter(loaded.world.entities)).id
    ) is not None


def test_legacy_scene_without_dimension_defaults_2d():
    scene = Scene("old")
    scene.ensure_main_camera()
    raw = json.loads(SceneSerializer.to_json(scene))
    del raw["dimension"]
    loaded = SceneSerializer.from_json(json.dumps(raw))
    assert loaded.dimension == "2d"


def test_legacy_scene_with_3d_components_infers_3d():
    world_scene = Scene("legacy")
    e = world_scene.world.create_entity("Cube")
    e.add_component(Transform3D())
    e.add_component(MeshRenderer(primitive="cube"))
    raw = json.loads(SceneSerializer.to_json(world_scene))
    del raw["dimension"]
    loaded = SceneSerializer.from_json(json.dumps(raw))
    assert loaded.dimension == "3d"


# -- Factories ---------------------------------------------------------------

def test_create_empty_dimensions():
    world = Scene("w").world
    e2d = factories.create_empty(world, "E2D", dimension="2d")
    assert e2d.get_component(Transform) is not None
    assert e2d.get_component(Transform3D) is None

    e3d = factories.create_empty(world, "E3D", dimension="3d")
    assert e3d.get_component(Transform3D) is not None
    assert e3d.get_component(Transform) is None


def test_create_primitive_3d():
    world = Scene("w").world
    e = factories.create_primitive_3d(world, "sphere", name="Ball")
    assert e.get_component(Transform3D) is not None
    mr = e.get_component(MeshRenderer)
    assert mr is not None and mr.primitive == "sphere"

    # Invalid primitive falls back to cube
    e2 = factories.create_primitive_3d(world, "torus")
    assert e2.get_component(MeshRenderer).primitive == "cube"


def test_create_camera_and_lights_3d():
    world = Scene("w").world
    cam = factories.create_camera_3d(world)
    assert cam.get_component(Camera3D) is not None
    assert cam.get_component(Transform3D) is not None

    for kind, cls in (("directional", DirectionalLight3D),
                      ("point", PointLight3D),
                      ("spot", SpotLight3D)):
        e = factories.create_light_3d(world, kind)
        assert e.get_component(cls) is not None
        assert e.get_component(Transform3D) is not None


def test_create_particle_emitter_3d():
    world = Scene("w").world
    e = factories.create_particle_emitter_3d(world)
    assert e.get_component(ParticleEmitter3D) is not None
    assert e.get_component(Transform3D) is not None


def test_create_skinned_mesh_entity():
    world = Scene("w").world
    e = factories.create_skinned_mesh(world, "models/char.glb")
    assert e.get_component(SkinnedMeshRenderer) is not None
    assert e.get_component(Animator3D) is not None
    assert e.get_component(Transform3D) is not None


def test_create_physics_primitive_3d():
    world = Scene("w").world
    e = factories.create_physics_primitive_3d(world, "sphere")
    assert e.get_component(Rigidbody3D) is not None
    assert e.get_component(SphereCollider3D) is not None
    assert e.get_component(BoxCollider3D) is None

    e2 = factories.create_physics_primitive_3d(world, "cube", body_type="static")
    assert e2.get_component(BoxCollider3D) is not None
    assert e2.get_component(Rigidbody3D).body_type == "static"

    e3 = factories.create_physics_primitive_3d(world, "capsule")
    assert e3.get_component(CapsuleCollider3D) is not None


def test_spawn_by_kind_and_parent():
    scene = Scene("w", dimension="3d")
    parent = factories.create_empty(scene.world, "Parent", dimension="3d")
    child = factories.spawn_by_kind(
        scene.world, "primitive", "3d", args=("cube",), parent=parent
    )
    assert child.parent is parent
    assert child in parent.children


def test_creation_options_structure():
    opts3d = factories.creation_options("3d")
    kinds = {o.get("kind") for o in opts3d}
    assert "empty" in kinds and "camera3d" in kinds
    sub_kinds = set()
    for o in opts3d:
        for s in o.get("submenu", []):
            sub_kinds.add(s["kind"])
    assert {"primitive", "light3d", "physics3d"} <= sub_kinds

    opts2d = factories.creation_options("2d")
    kinds = {o.get("kind") for o in opts2d}
    assert "empty" in kinds and "sprite" not in kinds  # sprite is nested
    sub_kinds = {s["kind"] for o in opts2d for s in o.get("submenu", [])}
    assert {"sprite", "sprite_physics", "ui"} <= sub_kinds


def test_create_sprite_physics_2d():
    from core.components import Rigidbody2D, BoxCollider2D, CircleCollider2D
    world = Scene("w").world
    e = factories.create_sprite_physics_2d(world, "box")
    assert e.get_component(SpriteRenderer) is not None
    assert e.get_component(Rigidbody2D) is not None
    assert e.get_component(BoxCollider2D) is not None
    assert e.get_component(CircleCollider2D) is None

    e2 = factories.create_sprite_physics_2d(world, "circle")
    assert e2.get_component(CircleCollider2D) is not None


def test_create_ui_element():
    from core.components.ui import TextRenderer, ButtonComponent, ImageRenderer, CheckBoxComponent
    world = Scene("w").world
    panel = factories.create_ui_element(world, "panel")
    assert panel.get_component(Transform) is not None
    assert panel.get_component(ImageRenderer) is not None
    assert factories.create_ui_element(world, "button").get_component(ButtonComponent)
    assert factories.create_ui_element(world, "text").get_component(TextRenderer)
    assert factories.create_ui_element(world, "checkbox").get_component(CheckBoxComponent)


def test_spawn_by_kind_2d_presets():
    world = Scene("w", dimension="2d").world
    e = factories.spawn_by_kind(world, "sprite_physics", "2d", args=("circle",))
    assert e.get_component(SpriteRenderer) is not None
    u = factories.spawn_by_kind(world, "ui", "2d", args=("button",))
    assert u.get_component(ButtonComponent) is not None
