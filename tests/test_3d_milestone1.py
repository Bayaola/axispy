"""Tests for Milestone 1 3D integration: math, Transform3D, Camera3D, MeshRenderer, Renderer3D, RuntimePlayer, PygameViewport."""
from __future__ import annotations

import math
import os
import pytest
import pygame
from PyQt6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.components import Camera3D, MeshRenderer, Transform3D
from core.ecs import World
from core.gpu_3d_renderer import Renderer3D
from core.math3d import Matrix4, Quaternion, Vector3
from core.player import RuntimePlayer
from core.resources import ResourceManager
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


class TestMath3D:
    def test_vector3_operations(self):
        a = Vector3(1.0, 2.0, 3.0)
        b = Vector3(4.0, -1.0, 2.0)
        assert a + b == Vector3(5.0, 1.0, 5.0)
        assert a - b == Vector3(-3.0, 3.0, 1.0)
        assert a.dot(b) == pytest.approx(8.0)
        assert Vector3.right().cross(Vector3.up()) == Vector3.back()
        n = Vector3(3.0, 4.0, 0.0).normalize()
        assert n.magnitude() == pytest.approx(1.0)

    def test_quaternion_euler_and_rotate(self):
        q = Quaternion.from_euler(0.0, 90.0, 0.0)
        rotated = q * Vector3(0.0, 0.0, -1.0)
        assert rotated.x == pytest.approx(-1.0, abs=1e-6)
        assert rotated.y == pytest.approx(0.0, abs=1e-6)
        assert rotated.z == pytest.approx(0.0, abs=1e-6)

        pitch, yaw, roll = Quaternion.from_euler(20.0, 45.0, -10.0).to_euler()
        assert pitch == pytest.approx(20.0, abs=1e-4)
        assert yaw == pytest.approx(45.0, abs=1e-4)
        assert roll == pytest.approx(-10.0, abs=1e-4)

    def test_matrix4_trs_and_projection(self):
        m = Matrix4.from_trs(
            Vector3(1.0, 2.0, 3.0),
            Quaternion.identity(),
            Vector3(2.0, 2.0, 2.0),
        )
        p = m.transform_point(Vector3(1.0, 0.5, -1.0))
        assert p.x == pytest.approx(3.0)
        assert p.y == pytest.approx(3.0)
        assert p.z == pytest.approx(1.0)

        proj = Matrix4.perspective(60.0, 16.0 / 9.0, 0.1, 100.0)
        assert len(proj.to_gl_bytes()) == 64


class TestTransform3D:
    def test_parent_child_hierarchy(self):
        world = World()
        parent = world.create_entity("Parent")
        p_tr = parent.add_component(Transform3D(x=10.0, y=0.0, z=0.0, rotation_y=90.0))

        child = world.create_entity("Child")
        c_tr = child.add_component(Transform3D(x=0.0, y=0.0, z=-2.0))
        parent.add_child(child)

        wp = c_tr.world_position
        assert wp.x == pytest.approx(8.0, abs=1e-5)
        assert wp.y == pytest.approx(0.0, abs=1e-5)
        assert wp.z == pytest.approx(0.0, abs=1e-5)

        p_tr.x = 20.0
        wp2 = c_tr.world_position
        assert wp2.x == pytest.approx(18.0, abs=1e-5)

    def test_look_at(self):
        tr = Transform3D(x=0.0, y=0.0, z=5.0)
        tr.look_at(Vector3(0.0, 0.0, 0.0))
        fwd = tr.forward
        assert fwd.x == pytest.approx(0.0, abs=1e-5)
        assert fwd.y == pytest.approx(0.0, abs=1e-5)
        assert fwd.z == pytest.approx(-1.0, abs=1e-5)


class TestSerializer3D:
    def test_roundtrip_3d_components(self):
        scene = Scene("Test3D")
        cam_ent = scene.world.create_entity("Cam")
        cam_ent.add_component(Transform3D(x=0.0, y=2.0, z=5.0, rotation_x=-15.0))
        cam_ent.add_component(Camera3D(fov=75.0, near=0.2, far=500.0, clear_color=(10, 20, 30, 255), max_render_distance=320.0))

        cube_ent = scene.world.create_entity("Cube")
        cube_ent.add_component(Transform3D(x=1.0, y=2.0, z=-3.0, rotation_y=45.0, scale_x=2.0))
        cube_ent.add_component(MeshRenderer(primitive="cube", color=(200, 100, 50), double_sided=True))

        raw = SceneSerializer.to_json(scene)
        loaded = SceneSerializer.from_json(raw)

        loaded_cam = loaded.world.get_entity_by_name("Cam")
        assert loaded_cam is not None
        assert loaded_cam.get_component(Transform3D).z == pytest.approx(5.0)
        assert loaded_cam.get_component(Camera3D).fov == pytest.approx(75.0)
        assert loaded_cam.get_component(Camera3D).clear_color == (10, 20, 30, 255)
        assert loaded_cam.get_component(Camera3D).max_render_distance == pytest.approx(320.0)

        loaded_cube = loaded.world.get_entity_by_name("Cube")
        assert loaded_cube is not None
        assert loaded_cube.get_component(Transform3D).scale_x == pytest.approx(2.0)
        mr = loaded_cube.get_component(MeshRenderer)
        assert mr.primitive == "cube"
        assert mr.color == (200, 100, 50)
        assert mr.double_sided is True


_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestRender3DPipeline:
    def test_offscreen_fbo_renders_textured_spinning_cube(self):
        if not Renderer3D.is_available():
            pytest.skip("moderngl not installed")

        surface = pygame.Surface((320, 240))
        world = World()
        r3d_sys = Render3DSystem(target_surface=surface, use_fbo=True)
        world.add_system(r3d_sys)

        cam = world.create_entity("Camera")
        cam_tr = cam.add_component(Transform3D(x=0.0, y=1.0, z=3.0))
        cam_tr.look_at(Vector3(0.0, 0.0, 0.0))
        cam.add_component(Camera3D(clear_color=(10, 15, 25, 255)))

        tex = pygame.Surface((32, 32), pygame.SRCALPHA)
        tex.fill((220, 80, 40, 255))

        cube = world.create_entity("Cube")
        cube_tr = cube.add_component(Transform3D(x=0.0, y=0.0, z=0.0, rotation_y=20.0))
        mr = cube.add_component(MeshRenderer(primitive="cube"))
        mr._surface = tex

        try:
            world.render(1.0 / 60.0, 1.0)
            center_px = surface.get_at((160, 120))[:3]
            corner_px = surface.get_at((2, 2))[:3]
            assert corner_px == (10, 15, 25)
            assert center_px != (10, 15, 25)

            # Rotate cube and confirm pixel output changes
            frame_a = pygame.image.tobytes(surface, "RGB")
            cube_tr.rotate(pitch_deg=35.0, yaw_deg=55.0)
            world.render(1.0 / 60.0, 1.0)
            frame_b = pygame.image.tobytes(surface, "RGB")
            assert frame_a != frame_b
        finally:
            r3d_sys.release()

    def test_runtime_player_detects_3d_example_scene(self):
        project_dir = os.path.join(_REPO_ROOT, "examples", "spinning_cube_3d")
        scene_path = os.path.join(project_dir, "scenes", "main.scn")
        assert os.path.isfile(scene_path)
        prev_cwd = os.getcwd()
        prev_base = ResourceManager._base_path
        try:
            player = RuntimePlayer(scene_path=scene_path)
            player._resolve_project_dir()
            player._read_config()
            assert player._detect_3d_mode() is True
            loaded = player._load_scene(scene_path)
            assert loaded.world.get_entity_by_name("SpinningCube") is not None
        finally:
            os.chdir(prev_cwd)
            ResourceManager._base_path = prev_base

    def test_pygame_viewport_renders_3d_scene_and_pie(self, qapp, monkeypatch):
        from editor.ui.viewport import PygameViewport

        project_dir = os.path.join(_REPO_ROOT, "examples", "spinning_cube_3d")
        scene_path = os.path.join(project_dir, "scenes", "main.scn")
        prev_base = ResourceManager._base_path
        ResourceManager.set_base_path(project_dir)
        monkeypatch.setenv("AXISPY_PROJECT_PATH", project_dir)
        try:
            with open(scene_path, "r", encoding="utf-8") as f:
                scene = SceneSerializer.from_json(f.read())

            vp = PygameViewport(scene)
            vp.resize(320, 240)
            try:
                vp.update_frame(force=True)
                center_px = vp.surface.get_at((160, 120))[:3]
                corner_px = vp.surface.get_at((2, 2))[:3]
                assert center_px != corner_px

                # Verify Play-in-Editor (PIE) spins the cube
                cube = vp.scene.world.get_entity_by_name("SpinningCube")
                start_rot = cube.get_component(Transform3D).rotation
                vp.start_simulation()
                assert vp.render3d_system.use_camera_components is True
                for _ in range(10):
                    vp.update_frame(force=True)
                end_rot = cube.get_component(Transform3D).rotation
                assert end_rot != start_rot
                vp.stop_simulation()
                assert vp.render3d_system.use_camera_components is False
            finally:
                vp.timer.stop()
                vp.render3d_system.release()
        finally:
            ResourceManager._base_path = prev_base

    def test_runtime_player_runs_3d_scene_frames(self, monkeypatch):
        import asyncio

        project_dir = os.path.join(_REPO_ROOT, "examples", "spinning_cube_3d")
        scene_path = os.path.join(project_dir, "scenes", "main.scn")
        prev_cwd = os.getcwd()
        prev_base = ResourceManager._base_path
        monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")

        player = RuntimePlayer(scene_path=scene_path)
        orig_attach = player._attach_systems
        frames = {"count": 0}

        def _stop_after_two_frames(target_scene):
            orig_attach(target_scene)
            orig_render = player.render3d_system.update

            def _wrapped_render(dt, entities):
                orig_render(dt, entities)
                frames["count"] += 1
                if frames["count"] >= 2:
                    player.running = False

            player.render3d_system.update = _wrapped_render

        monkeypatch.setattr(player, "_attach_systems", _stop_after_two_frames)
        monkeypatch.setattr("core.player.sys.exit", lambda *args: None)
        try:
            asyncio.run(player.run())
            assert frames["count"] >= 2
        finally:
            os.chdir(prev_cwd)
            ResourceManager._base_path = prev_base
