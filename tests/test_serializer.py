import json
import pytest

from core.animation import AnimationClip, AnimationController, AnimationNode
from core.components import (
    AnimatorComponent,
    ArriveBehavior,
    AlignmentBehavior,
    BoxCollider2D,
    ButtonComponent,
    CameraComponent,
    CheckBoxComponent,
    CircleCollider2D,
    CohesionBehavior,
    FleeBehavior,
    GridBoxContainerComponent,
    HBoxContainerComponent,
    LightOccluder2D,
    MultiplayerComponent,
    NetworkIdentityComponent,
    ParticleEmitterComponent,
    PointLight2D,
    PolygonCollider2D,
    ProgressBarComponent,
    Rigidbody2D,
    ScriptComponent,
    SeekBehavior,
    SeparationBehavior,
    SliderComponent,
    SoundComponent,
    SpotLight2D,
    SpriteRenderer,
    SteeringAgentComponent,
    TextInputComponent,
    TextRenderer,
    TileLayer,
    TilemapComponent,
    Tileset,
    TimerComponent,
    Transform,
    UIImageRenderer,
    VBoxContainerComponent,
    WanderBehavior,
)
from core.ecs import Component, World
from core.resources import ResourceManager
from core.scene import Scene
from core.serializer import SceneSerializer


class _CustomTagComponent(Component):
    def __init__(self, label="default", level=1):
        self.entity = None
        self.label = label
        self.level = level


@pytest.fixture
def isolated_serializer_resources(monkeypatch):
    snap = ResourceManager.snapshot()
    ResourceManager.set_headless(True)
    SceneSerializer._ensure_default_component_codecs()
    orig_registered = SceneSerializer._default_codecs_registered
    orig_by_name = dict(SceneSerializer._component_codecs_by_name)
    orig_by_type = dict(SceneSerializer._component_codecs_by_type)
    yield
    SceneSerializer._default_codecs_registered = orig_registered
    SceneSerializer._component_codecs_by_name = orig_by_name
    SceneSerializer._component_codecs_by_type = orig_by_type
    ResourceManager.restore(snap)


class TestSceneSerializerRoundtrip:
    def test_full_scene_hierarchy_metadata_and_components_roundtrip(self, isolated_serializer_resources):
        scene = Scene("IntegrationLevel")
        scene.world.layers = ["Default", "Background", "Gameplay", "UI"]
        scene.editor_view_state = {"zoom": 1.5, "physics_debug_mode": True}

        parent = scene.world.create_entity("Hero")
        parent.set_layer("Gameplay")
        parent.add_group("Players")
        parent.add_tag("controllable")
        parent.add_component(Transform(120.5, -45.25, rotation=90.0, scale_x=2.0, scale_y=0.5))
        parent.add_component(CameraComponent(active=True, zoom=1.75, priority=5, follow_target_id="hero_id", follow_rotation=False, max_render_distance=250.0))
        parent.add_component(SpriteRenderer(color=(20, 40, 60), width=64, height=48, image_path="assets/images/hero.png"))
        parent.add_component(Rigidbody2D(velocity_x=10.0, velocity_y=-20.0, mass=3.5, gravity_scale=0.5, freeze_rotation=True))
        parent.add_component(BoxCollider2D(width=32, height=64, offset_x=2, offset_y=-4, is_trigger=True))
        parent.add_component(PointLight2D(color=(255, 128, 64), radius=240.0, intensity=1.4, falloff=1.5))
        parent.add_component(SpotLight2D(color=(100, 200, 255), radius=300.0, intensity=2.0, cone_angle=35.0, offset_x=5.0))
        parent.add_component(TimerComponent(duration=2.5, one_shot=False, autostart=True))
        parent.add_component(SteeringAgentComponent(max_speed=220.0, max_force=400.0, mass=2.0, drag=0.25))
        parent.add_component(SeekBehavior(target_x=50.0, target_y=60.0, weight=0.8))

        child = scene.world.create_entity("Shield")
        child.set_layer("Gameplay")
        child.hide()
        child.process_physics(False)
        child.add_component(Transform(140.0, -45.25))
        child.add_component(PolygonCollider2D(points=[[0, 0], [10, 0], [5, 10]], is_trigger=True))
        child.add_component(LightOccluder2D(shape="polygon", points=[[0, 0], [10, 0], [10, 10]], receive_light=True))
        parent.add_child(child)

        raw = SceneSerializer.to_json(scene)
        loaded = SceneSerializer.from_json(raw)

        assert loaded.name == "IntegrationLevel"
        assert loaded.world.layers == ["Default", "Background", "Gameplay", "UI"]
        assert loaded.editor_view_state == {"zoom": 1.5, "physics_debug_mode": True}

        loaded_parent = loaded.world.get_entity_by_id(parent.id)
        loaded_child = loaded.world.get_entity_by_id(child.id)
        assert loaded_parent is not None and loaded_child is not None
        assert loaded_child.parent is loaded_parent
        assert loaded_child in loaded_parent.children
        assert loaded_parent.has_group("Players")
        assert loaded_parent.has_tag("controllable")
        assert loaded_child.is_visible() is False
        assert loaded_child.is_physics_processing() is False

        p_tr = loaded_parent.get_component(Transform)
        assert (p_tr.x, p_tr.y, p_tr.rotation, p_tr.scale_x, p_tr.scale_y) == pytest.approx((120.5, -45.25, 90.0, 2.0, 0.5))

        cam = loaded_parent.get_component(CameraComponent)
        assert cam.zoom == pytest.approx(1.75)
        assert cam.follow_rotation is False
        assert cam.max_render_distance == pytest.approx(250.0)

        spr = loaded_parent.get_component(SpriteRenderer)
        assert spr.color == (20, 40, 60)
        assert (spr._local_width, spr._local_height) == pytest.approx((64, 48))
        assert (spr.width, spr.height) == pytest.approx((128.0, 24.0))

        rb = loaded_parent.get_component(Rigidbody2D)
        assert rb.mass == pytest.approx(3.5) and rb.freeze_rotation is True

        poly = loaded_child.get_component(PolygonCollider2D)
        assert len(poly.points) == 3 and poly.is_trigger is True
        occ = loaded_child.get_component(LightOccluder2D)
        assert occ.shape == "polygon" and occ.receive_light is True

    def test_prefab_entity_json_roundtrip_and_invalid_json(self, isolated_serializer_resources):
        world = World()
        root = world.create_entity("Enemy")
        root.add_tag("boss")
        root.add_component(Transform(10.0, 20.0))
        root.add_component(CircleCollider2D(radius=18.0))
        sub = world.create_entity("Weapon")
        sub.add_component(Transform(15.0, 20.0))
        root.add_child(sub)

        prefab_json = SceneSerializer.entity_to_json(root)

        target_world = World()
        spawned = SceneSerializer.entity_from_json(prefab_json, target_world)
        assert spawned is not None
        assert spawned.id != root.id  # Fresh ID on prefab instantiation
        assert spawned.name == "Enemy"
        assert spawned.has_tag("boss")
        assert len(spawned.children) == 1
        assert spawned.children[0].name == "Weapon"
        assert spawned.get_component(CircleCollider2D).radius == pytest.approx(18.0)

        assert SceneSerializer.entity_from_json("{bad json", target_world) is None

    def test_instance_codec_isolation_and_animation_files(self, tmp_path, isolated_serializer_resources):
        serializer = SceneSerializer()
        serializer.register_codec(
            _CustomTagComponent,
            lambda c: {"label": c.label, "level": c.level},
            lambda d: _CustomTagComponent(label=d["label"], level=d["level"]),
        )
        assert _CustomTagComponent not in SceneSerializer._component_codecs_by_type

        clip = AnimationClip("run")
        clip.fps = 12.5
        clip.loop = False
        clip_path = str(tmp_path / "run.anim")
        SceneSerializer.save_animation_clip(clip_path, clip)
        loaded_clip = SceneSerializer.load_animation_clip(clip_path)
        assert loaded_clip.name == "run"
        assert loaded_clip.fps == pytest.approx(12.5)
        assert loaded_clip.loop is False

        ctrl = AnimationController()
        ctrl.add_node("idle", str(clip_path))
        ctrl.add_transition(AnimationController.ROOT_NODE_NAME, "idle")
        ctrl_path = str(tmp_path / "hero.animctrl")
        SceneSerializer.save_animation_controller(ctrl_path, ctrl)
        loaded_ctrl = SceneSerializer.load_animation_controller(ctrl_path)
        assert loaded_ctrl.get_default_state() == "idle"
        assert "idle" in loaded_ctrl.nodes
