"""Tests for Milestone 2 3D integration: lights, shadows, gizmo, undo, and ray-picking."""
from __future__ import annotations

import os
import pygame
import pytest
from PyQt6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.components import Camera3D, MeshRenderer, Transform3D
from core.components.light3d import DirectionalLight3D, PointLight3D, SpotLight3D
from core.ecs import World
from core.gpu_3d_renderer import Renderer3D
from core.math3d import Matrix4, Quaternion, Vector3
from core.scene import Scene
from core.serializer import SceneSerializer
from core.systems import Render3DSystem


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture(autouse=True)
def _ensure_pygame():
    if not pygame.get_init():
        pygame.init()
    yield


class TestLight3DSerializer:
    def test_roundtrip_directional_light3d(self):
        scene = Scene("Lights3D")
        sun = scene.world.create_entity("Sun")
        sun.add_component(Transform3D(x=0.0, y=5.0, z=0.0, rotation_x=-55.0, rotation_y=30.0))
        sun.add_component(
            DirectionalLight3D(
                color=(255, 240, 200),
                intensity=1.3,
                ambient_intensity=0.15,
                cast_shadows=True,
                shadow_distance=25.0,
                shadow_bias=0.004,
                active=True,
            )
        )

        loaded = SceneSerializer.from_json(SceneSerializer.to_json(scene))
        ent = loaded.world.get_entity_by_name("Sun")
        assert ent is not None
        dl = ent.get_component(DirectionalLight3D)
        assert dl is not None
        assert dl.color == (255, 240, 200)
        assert dl.intensity == pytest.approx(1.3)
        assert dl.ambient_intensity == pytest.approx(0.15)
        assert dl.cast_shadows is True
        assert dl.shadow_distance == pytest.approx(25.0)
        assert dl.shadow_bias == pytest.approx(0.004)
        tr = ent.get_component(Transform3D)
        assert tr.rotation_x == pytest.approx(-55.0, abs=1e-4)
        assert tr.rotation_y == pytest.approx(30.0, abs=1e-4)

    def test_roundtrip_point_and_spot_lights(self):
        scene = Scene("PointSpot")
        pt = scene.world.create_entity("Lamp")
        pt.add_component(Transform3D(x=1.0, y=2.0, z=3.0))
        pt.add_component(PointLight3D(color=(255, 180, 90), intensity=2.0, range=7.5))

        spot = scene.world.create_entity("Spot")
        spot.add_component(Transform3D(x=-1.0, y=3.0, z=0.0, rotation_x=-30.0))
        spot.add_component(
            SpotLight3D(
                color=(200, 220, 255),
                intensity=2.5,
                range=14.0,
                inner_angle=15.0,
                outer_angle=40.0,
            )
        )

        loaded = SceneSerializer.from_json(SceneSerializer.to_json(scene))
        lamp = loaded.world.get_entity_by_name("Lamp")
        pl = lamp.get_component(PointLight3D)
        assert pl.color == (255, 180, 90)
        assert pl.intensity == pytest.approx(2.0)
        assert pl.range == pytest.approx(7.5)

        sp = loaded.world.get_entity_by_name("Spot")
        sl = sp.get_component(SpotLight3D)
        assert sl.color == (200, 220, 255)
        assert sl.inner_angle == pytest.approx(15.0)
        assert sl.outer_angle == pytest.approx(40.0)

    def test_mesh_renderer_shadow_flags_roundtrip(self):
        scene = Scene("ShadowFlags")
        ent = scene.world.create_entity("Prop")
        ent.add_component(Transform3D())
        ent.add_component(
            MeshRenderer(
                primitive="cube",
                color=(10, 20, 30),
                cast_shadows=False,
                receive_shadows=True,
            )
        )
        loaded = SceneSerializer.from_json(SceneSerializer.to_json(scene))
        mr = loaded.world.get_entity_by_name("Prop").get_component(MeshRenderer)
        assert mr.cast_shadows is False
        assert mr.receive_shadows is True


def _build_shadow_world(cast_shadows: bool) -> tuple[World, Render3DSystem]:
    surface = pygame.Surface((320, 240))
    world = World()
    r3d_sys = Render3DSystem(target_surface=surface, use_fbo=True)
    world.add_system(r3d_sys)

    cam = world.create_entity("Camera")
    cam_tr = cam.add_component(Transform3D(x=0.0, y=1.2, z=4.0))
    cam_tr.look_at(Vector3(0.0, -0.2, 0.0))
    cam.add_component(Camera3D(clear_color=(15, 18, 26, 255)))

    floor = world.create_entity("Floor")
    floor.add_component(Transform3D(x=0.0, y=-0.6, z=0.0, scale_x=12.0, scale_z=12.0))
    floor.add_component(
        MeshRenderer(primitive="plane", color=(90, 95, 110), cast_shadows=False, receive_shadows=True)
    )

    sun = world.create_entity("Sun")
    sun_tr = sun.add_component(Transform3D(x=0.0, y=5.0, z=0.0, rotation_x=-55.0, rotation_y=30.0))
    sun_tr.look_at(Vector3(0.0, 0.0, 0.0), up=Vector3(0.0, 0.0, -1.0))
    sun.add_component(DirectionalLight3D(intensity=1.2, ambient_intensity=0.2, cast_shadows=True))

    cube = world.create_entity("Cube")
    cube.add_component(Transform3D(x=0.0, y=0.0, z=0.0, rotation_y=25.0))
    cube.add_component(
        MeshRenderer(primitive="cube", color=(220, 200, 180), cast_shadows=cast_shadows)
    )
    return world, r3d_sys


class TestShadowRendering:
    def test_shadow_pass_changes_pixels(self):
        if not Renderer3D.is_available():
            pytest.skip("moderngl not installed")

        world_on, sys_on = _build_shadow_world(cast_shadows=True)
        world_off, sys_off = _build_shadow_world(cast_shadows=False)
        try:
            world_on.render(1.0 / 60.0, 1.0)
            world_off.render(1.0 / 60.0, 1.0)

            surf_on = sys_on.target_surface
            surf_off = sys_off.target_surface
            assert surf_on is not None and surf_off is not None

            # Both frames must have rendered geometry (not just clear color)
            center_on = surf_on.get_at((160, 130))[:3]
            center_off = surf_off.get_at((160, 130))[:3]
            assert center_on != (15, 18, 26)
            assert center_off != (15, 18, 26)

            # Shadow pass must produce a visibly different frame
            frame_on = pygame.image.tobytes(surf_on, "RGB")
            frame_off = pygame.image.tobytes(surf_off, "RGB")
            assert frame_on != frame_off
        finally:
            sys_on.release()
            sys_off.release()


class TestGizmo3D:
    def _make_view_proj(self, width=320, height=240):
        view = Matrix4.look_at(Vector3(0.0, 0.0, 5.0), Vector3.zero(), Vector3.up())
        proj = Matrix4.perspective(60.0, width / height, 0.1, 100.0)
        return view, proj, width, height

    def test_translate_drag_moves_transform3d(self):
        from editor.ui.gizmo3d import Gizmo3D

        world = World()
        ent = world.create_entity("Box")
        tr = ent.add_component(Transform3D(x=0.0, y=0.0, z=0.0))

        gizmo = Gizmo3D()
        gizmo.set_mode(Gizmo3D.MODE_TRANSLATE)
        gizmo.set_targets([ent])

        view, proj, w, h = self._make_view_proj()
        center = (w // 2, h // 2)

        # Click on the gizmo center (AXIS_ALL) and drag right
        assert gizmo.handle_event("MOUSEBUTTONDOWN", center, view, proj, w, h, Vector3(0.0, 0.0, 5.0)) is True
        gizmo.handle_event("MOUSEMOTION", (center[0] + 60, center[1]), view, proj, w, h, Vector3(0.0, 0.0, 5.0))
        gizmo.handle_event("MOUSEBUTTONUP", (center[0] + 60, center[1]), view, proj, w, h, Vector3(0.0, 0.0, 5.0))

        assert tr.x != pytest.approx(0.0)
        # Dragging purely horizontally on the view plane should not move along world Y
        assert tr.y == pytest.approx(0.0, abs=1e-6)

    def test_rotate_drag_changes_rotation(self):
        from editor.ui.gizmo3d import Gizmo3D

        world = World()
        ent = world.create_entity("Box")
        tr = ent.add_component(Transform3D())

        gizmo = Gizmo3D()
        gizmo.set_mode(Gizmo3D.MODE_ROTATE)
        gizmo.set_targets([ent])

        view, proj, w, h = self._make_view_proj()
        center = (w // 2, h // 2)

        # Rotation rings don't cover the exact center; click on the X ring (YZ plane)
        ring_world = Vector3(0.0, 0.81, 0.0)
        ring_screen = Matrix4.project_to_screen(ring_world, view, proj, w, h)
        assert ring_screen is not None
        click = (ring_screen[0], ring_screen[1])

        before = tr.rotation
        gizmo.handle_event("MOUSEBUTTONDOWN", click, view, proj, w, h, Vector3(0.0, 0.0, 5.0))
        assert gizmo.active_axis != Gizmo3D.AXIS_NONE
        gizmo.handle_event("MOUSEMOTION", (click[0] + 40, click[1] - 30), view, proj, w, h, Vector3(0.0, 0.0, 5.0))
        gizmo.handle_event("MOUSEBUTTONUP", (click[0] + 40, click[1] - 30), view, proj, w, h, Vector3(0.0, 0.0, 5.0))

        assert tr.rotation != before


class TestTransform3DCommand:
    def test_undo_redo_restores_state(self):
        from editor.undo_manager import Transform3DCommand

        world = World()
        ent = world.create_entity("Box")
        tr = ent.add_component(Transform3D(x=1.0, y=2.0, z=3.0, rotation_y=10.0, scale_x=1.0))

        def snapshot():
            return {
                "kind": "3d",
                "x": tr.x,
                "y": tr.y,
                "z": tr.z,
                "rotation": tr.rotation,
                "scale_x": tr.scale_x,
                "scale_y": tr.scale_y,
                "scale_z": tr.scale_z,
            }

        initial = snapshot()
        tr.set_position(5.0, 6.0, 7.0)
        tr.scale_x = 2.5
        final = snapshot()

        cmd = Transform3DCommand([ent], [initial], [final])
        cmd.undo()
        assert tr.x == pytest.approx(1.0)
        assert tr.y == pytest.approx(2.0)
        assert tr.z == pytest.approx(3.0)
        assert tr.scale_x == pytest.approx(1.0)

        cmd.redo()
        assert tr.x == pytest.approx(5.0)
        assert tr.y == pytest.approx(6.0)
        assert tr.z == pytest.approx(7.0)
        assert tr.scale_x == pytest.approx(2.5)


class TestRayPicking3D:
    def test_pick_entity_3d_hits_cube_and_misses_empty_space(self, qapp):
        from editor.ui.viewport import PygameViewport

        scene = Scene("PickScene")
        cube = scene.world.create_entity("PickCube")
        cube.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
        cube.add_component(MeshRenderer(primitive="cube"))

        vp = PygameViewport(scene)
        vp.resize(320, 240)
        try:
            picked = vp._pick_entity_3d((160, 120))
            assert picked is cube
            missed = vp._pick_entity_3d((5, 5))
            assert missed is None or missed is not cube
        finally:
            vp.timer.stop()
            vp.render3d_system.release()
