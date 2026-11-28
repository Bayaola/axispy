import json
from types import SimpleNamespace
import pygame
import pytest

from core.components import Transform, SpriteRenderer
from core.input import Input
from core.input_map import InputMap
from core.scene import Scene
from core.serializer import SceneSerializer


class TestSpriteScaleSerialization:
    def test_sprite_roundtrip_does_not_compound_transform_scale(self):
        scene = Scene("ScaleTest")
        ent = scene.world.create_entity("ScaledRect")
        ent.add_component(Transform(x=10.0, y=20.0, scale_x=2.0, scale_y=3.0))
        sr = SpriteRenderer(color=(10, 20, 30), width=50, height=40)
        ent.add_component(sr)

        assert sr.width == pytest.approx(100.0)
        assert sr.height == pytest.approx(120.0)

        payload_1 = SceneSerializer.to_json(scene)
        loaded_1 = SceneSerializer.from_json(payload_1)
        ent_1 = loaded_1.world.get_entity_by_name("ScaledRect")
        tr_1 = ent_1.get_component(Transform)
        sr_1 = ent_1.get_component(SpriteRenderer)

        assert sr_1._local_width == pytest.approx(50.0)
        assert sr_1._local_height == pytest.approx(40.0)
        assert tr_1.scale_x == pytest.approx(2.0)
        assert tr_1.scale_y == pytest.approx(3.0)
        assert sr_1.width == pytest.approx(100.0)
        assert sr_1.height == pytest.approx(120.0)

        # Second roundtrip must remain identical without compounding
        loaded_2 = SceneSerializer.from_json(SceneSerializer.to_json(loaded_1))
        ent_2 = loaded_2.world.get_entity_by_name("ScaledRect")
        sr_2 = ent_2.get_component(SpriteRenderer)
        assert sr_2._local_width == pytest.approx(50.0)
        assert sr_2._local_height == pytest.approx(40.0)
        assert sr_2.width == pytest.approx(100.0)
        assert sr_2.height == pytest.approx(120.0)


class TestSerializerEntityIdIndexing:
    def test_loaded_entities_are_indexed_by_serialized_id_immediately(self):
        raw_scene = {
            "name": "IdIndexTest",
            "layers": ["Default"],
            "entities": [
                {
                    "id": "parent-fixed-001",
                    "name": "Parent",
                    "layer": "Default",
                    "groups": [],
                    "tags": [],
                    "parent": None,
                    "visible": True,
                    "process_physics": True,
                    "components": {"Transform": {"x": 0, "y": 0, "rotation": 0, "scale_x": 1, "scale_y": 1}},
                },
                {
                    "id": "child-fixed-002",
                    "name": "Child",
                    "layer": "Default",
                    "groups": [],
                    "tags": [],
                    "parent": "parent-fixed-001",
                    "visible": True,
                    "process_physics": True,
                    "components": {"Transform": {"x": 5, "y": 5, "rotation": 0, "scale_x": 1, "scale_y": 1}},
                },
            ],
        }

        loaded = SceneSerializer.from_json(json.dumps(raw_scene))
        world = loaded.world

        # Index must map exact serialized IDs with no leftover temporary UUIDs
        assert set(world._entity_id_index.keys()) == {"parent-fixed-001", "child-fixed-002"}
        assert world.get_entity_by_id("parent-fixed-001").name == "Parent"
        assert world.get_entity_by_id("child-fixed-002").name == "Child"
        assert world.get_entity_by_id("child-fixed-002").parent is world.get_entity_by_id("parent-fixed-001")

    def test_world_set_entity_id_updates_indices_and_snapshots(self):
        scene = Scene("Reassign")
        ent = scene.world.create_entity("Obj")
        old_id = ent.id
        ent.add_component(Transform(x=12.0, y=34.0))

        scene.world.set_entity_id(ent, "custom-id-99")
        assert old_id not in scene.world._entity_id_index
        assert scene.world._entity_id_index["custom-id-99"] is ent
        assert "custom-id-99" in scene.world._transform_curr_states
        assert old_id not in scene.world._transform_curr_states


class TestFixedStepInputSynchronization:
    def test_zero_step_frame_preserves_just_pressed_and_events_until_substep(self, monkeypatch):
        if not pygame.get_init():
            pygame.init()
        Input.clear_provider()
        InputMap.clear()
        try:
            InputMap.register("jump", [pygame.K_SPACE])

            class FakePressed:
                def __init__(self, active):
                    self.active = set(active)

                def __getitem__(self, key):
                    return key in self.active

                def __len__(self):
                    return 512

            events_queue = [[SimpleNamespace(type=pygame.KEYDOWN, key=pygame.K_SPACE, repeat=False)]]
            pressed_queue = [FakePressed({pygame.K_SPACE})]

            monkeypatch.setattr(pygame.event, "get", lambda: events_queue.pop(0))
            monkeypatch.setattr(pygame.key, "get_pressed", lambda: pressed_queue.pop(0))
            monkeypatch.setattr(pygame.mouse, "get_pressed", lambda: (False, False, False))
            monkeypatch.setattr(pygame.mouse, "get_pos", lambda: (0, 0))

            # Frame 1: key pressed, 0 simulation substeps execute
            Input.update(accumulate=False)
            InputMap.update(accumulate=False, events=Input._last_polled_events)
            assert InputMap.is_just_pressed("jump") is True
            assert len(Input.get_events()) == 1

            # Frame 2: key released cleanly on OS before Step 0 runs (ultra-fast tap)
            events_queue.append([SimpleNamespace(type=pygame.KEYUP, key=pygame.K_SPACE)])
            pressed_queue.append(FakePressed(set()))

            Input.update(accumulate=True)
            InputMap.update(accumulate=True, events=Input._last_polled_events)

            # Simulation Step 0 must STILL observe both the tap and its event
            assert InputMap.is_just_pressed("jump") is True
            assert InputMap.is_just_released("jump") is True
            assert len(Input.get_events()) == 2

            # After Step 0 consumes inputs, Step 1 in same frame sees no duplicate triggers/events
            Input.consume_step()
            InputMap.consume_step()
            assert InputMap.is_just_pressed("jump") is False
            assert InputMap.is_just_released("jump") is False
            assert Input.get_events() == []
        finally:
            Input.consume_step()
            InputMap.clear()
            Input.clear_provider()

    def test_multi_substep_does_not_double_fire_just_pressed(self, monkeypatch):
        if not pygame.get_init():
            pygame.init()
        Input.clear_provider()
        InputMap.clear()
        try:
            InputMap.register("fire", [pygame.K_f])

            class FakePressed:
                def __init__(self, active):
                    self.active = set(active)

                def __getitem__(self, key):
                    return key in self.active

                def __len__(self):
                    return 512

            monkeypatch.setattr(
                pygame.event,
                "get",
                lambda: [SimpleNamespace(type=pygame.KEYDOWN, key=pygame.K_f, repeat=False)],
            )
            monkeypatch.setattr(pygame.key, "get_pressed", lambda: FakePressed({pygame.K_f}))
            monkeypatch.setattr(pygame.mouse, "get_pressed", lambda: (False, False, False))
            monkeypatch.setattr(pygame.mouse, "get_pos", lambda: (0, 0))

            Input.update(accumulate=False)
            InputMap.update(accumulate=False, events=Input._last_polled_events)

            # Substep 0
            assert InputMap.is_pressed("fire") is True
            assert InputMap.is_just_pressed("fire") is True
            Input.consume_step()
            InputMap.consume_step()

            # Substep 1 within the same render frame (key still held)
            assert InputMap.is_pressed("fire") is True
            assert InputMap.is_just_pressed("fire") is False
            assert Input.get_events() == []
        finally:
            Input.consume_step()
            InputMap.clear()
            Input.clear_provider()
