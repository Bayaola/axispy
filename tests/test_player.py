import json
import os
import pygame
import pytest

from core.components import CameraComponent, SpriteRenderer, Transform
from core.input import Input
from core.player import RuntimePlayer
from core.resources import ResourceManager
from core.scene import Scene
from core.serializer import SceneSerializer


@pytest.fixture
def isolated_runtime_env(monkeypatch):
    snap = ResourceManager.snapshot()
    orig_cwd = os.getcwd()
    old_driver = os.environ.get("SDL_VIDEODRIVER")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    ResourceManager.set_headless(True)
    yield
    os.chdir(orig_cwd)
    if pygame.display.get_init():
        pygame.display.quit()
    ResourceManager.restore(snap)
    Input.set_mouse_mapper(None)


def _create_sample_project(tmp_path, config_data=None):
    project = tmp_path / "sample_game"
    scenes = project / "scenes"
    scenes.mkdir(parents=True)

    scene = Scene("MainScene")
    cam = scene.world.create_entity("MainCamera")
    cam.add_component(Transform(0.0, 0.0))
    cam.add_component(CameraComponent(active=True))

    player_ent = scene.world.create_entity("Player")
    player_ent.add_group("Players")
    player_ent.add_component(Transform(100.0, 150.0))
    player_ent.add_component(SpriteRenderer(width=32, height=32, color=(255, 0, 0)))

    scene_path = scenes / "main.scn"
    scene_path.write_text(SceneSerializer.to_json(scene), encoding="utf-8")

    cfg = config_data if config_data is not None else {
        "game_name": "Test Game",
        "layers": ["Gameplay", "UI", "Default"],
        "groups": ["Players", "Enemies"],
        "physics_collision_matrix": {
            "Players": ["Enemies"],
            "Enemies": [],
        },
        "display": {
            "virtual_resolution": {"width": 640, "height": 360},
            "window": {"width": 1280, "height": 720, "resizable": True, "fullscreen": False},
            "stretch": {"mode": "fit", "aspect": "keep", "scale": "integer"},
        },
        "web": {"resolution_scale": 0.5, "target_fps": 45},
    }
    (project / "project.config").write_text(json.dumps(cfg), encoding="utf-8")
    return project, scene_path


class TestRuntimePlayer:
    def test_config_web_overrides_and_world_settings_applied(self, tmp_path, isolated_runtime_env):
        project, scene_path = _create_sample_project(tmp_path)

        player = RuntimePlayer(str(scene_path), web_mode=True)
        player._resolve_project_dir()
        player._read_config()
        player._apply_web_overrides()

        assert player.project_dir == os.path.abspath(str(project))
        assert player.window_title == "Test Game"
        assert (player.design_width, player.design_height) == (320, 180)
        assert player.web_target_fps == 45
        assert player.stretch_scale == "integer"

        player._init_display()
        player._create_systems()
        loaded = player._load_scene(str(scene_path))
        player._attach_systems(loaded)

        # Default layer is normalized first without duplicates
        assert loaded.world.layers == ["Default", "Gameplay", "UI"]
        # Collision matrix is symmetrized
        assert "Players" in loaded.world.physics_collision_matrix["Enemies"]
        assert "Enemies" in loaded.world.physics_collision_matrix["Players"]
        # Systems attached cleanly
        assert player.physics_system in loaded.world.systems
        assert player.render_system in loaded.world.systems
        assert player.lighting_system in loaded.world.systems
        assert player.render_system.design_size == (320, 180)

    def test_stretch_presentation_and_coordinate_mapping(self, tmp_path, isolated_runtime_env):
        _, scene_path = _create_sample_project(tmp_path)
        player = RuntimePlayer(str(scene_path), web_mode=False)
        player._resolve_project_dir()
        player._read_config()
        player._init_display()
        player._create_systems()

        # Window is 1280x720, design is 640x360, integer fit => 2x scale filling cleanly
        player.update_presentation_rect()
        assert player.presentation_rect == pygame.Rect(0, 0, 1280, 720)
        rx, ry = player.window_to_render(640, 360)
        assert (rx, ry) == pytest.approx((320.0, 180.0))

        # Test letterboxed aspect fit on wider screen
        player.screen = pygame.display.set_mode((1600, 720), 0)
        player.stretch_scale = "fractional"
        player.update_presentation_rect()
        assert player.presentation_rect == pygame.Rect(160, 0, 1280, 720)
        assert player.window_to_render(50, 360) is None  # Left letterbox bar
        assert player.window_to_render(160, 0) == pytest.approx((0.0, 0.0))
        player.present_frame()

    def test_scene_path_resolution_and_main_loop_single_frame(self, tmp_path, isolated_runtime_env, monkeypatch):
        project, scene_path = _create_sample_project(tmp_path)
        second = project / "scenes" / "level2.scn"
        s2 = Scene("Level2")
        s2.world.create_entity("Cam").add_component(CameraComponent(active=True))
        second.write_text(SceneSerializer.to_json(s2), encoding="utf-8")

        player = RuntimePlayer(str(scene_path), web_mode=True)

        orig_poll = Input._poll_events if hasattr(Input, "_poll_events") else None
        frame_counter = {"n": 0}
        orig_update = Input.update

        def stop_after_two_frames(*args, **kwargs):
            frame_counter["n"] += 1
            if frame_counter["n"] >= 2:
                player.running = False
            return orig_update(*args, **kwargs)

        monkeypatch.setattr(Input, "update", stop_after_two_frames)
        import asyncio
        asyncio.run(player.run())

        assert frame_counter["n"] >= 2
        assert player._resolve_scene_change_path("level2") == os.path.abspath(str(second))
        assert player._resolve_scene_change_path("missing_scene") == ""

    def test_3d_viewport_resize_fullscreen_and_stretch_aspect(self, tmp_path, isolated_runtime_env, monkeypatch):
        from core.systems.render3d_system import Render3DSystem

        _, scene_path = _create_sample_project(tmp_path)
        player = RuntimePlayer(str(scene_path), web_mode=False)
        player._resolve_project_dir()
        player._read_config()
        player.use_3d_mode = True
        player.design_width = 1280
        player.design_height = 720
        player.stretch_mode = "fit"
        player.stretch_aspect = "keep"
        player.stretch_scale = "fractional"

        # 1. Direct OpenGL fullscreen 3D init (non-Windows) uses borderless desktop fullscreen
        monkeypatch.setattr("core.player.sys.platform", "linux")
        monkeypatch.setenv("SDL_VIDEODRIVER", "windows")
        set_mode_calls = []
        desktop_fs_calls = []
        fake_screen = pygame.Surface((1920, 1080))
        monkeypatch.setattr(
            pygame.display,
            "set_mode",
            lambda size, flags=0: set_mode_calls.append((size, flags)) or fake_screen,
        )
        from pygame._sdl2 import video as _sdl2_video
        class _FakeWindow:
            @staticmethod
            def from_display_module():
                return type(
                    "_FakeWindowInst",
                    (),
                    {"set_fullscreen": lambda self, desktop=False: desktop_fs_calls.append(desktop)},
                )()

        monkeypatch.setattr(_sdl2_video, "Window", _FakeWindow)
        monkeypatch.setattr(
            "core.player.Renderer3D.create_from_current_context",
            staticmethod(lambda: object()),
        )
        player.window_fullscreen = True
        player._init_display()
        assert desktop_fs_calls == [True]
        assert set_mode_calls[-1][1] & pygame.OPENGL
        assert not (set_mode_calls[-1][1] & pygame.FULLSCREEN)
        assert not (set_mode_calls[-1][1] & pygame.RESIZABLE)

        # 2. _sync_3d_viewport respects fit + keep on wider window (1600x720 -> 1280x720 centered)
        player._create_systems()
        monkeypatch.setattr(pygame.display, "get_window_size", lambda: (1600, 720))
        player._sync_3d_viewport()
        assert player.presentation_rect == pygame.Rect(160, 0, 1280, 720)
        assert player.render3d_system.viewport_size == (1600, 720)
        assert player.render3d_system.viewport_rect == (160, 0, 1280, 720)
        assert player.render_surface.get_size() == (1280, 720)
        assert player.window_to_render(50, 360) is None
        assert player.window_to_render(160, 0) == pytest.approx((0.0, 0.0))

        # 3. Render3DSystem.get_camera_views respects viewport_rect
        views = player.render3d_system.get_camera_views([], 1600, 720)
        assert views[0]["viewport"] == (160, 0, 1280, 720)

        # 4. stretch_mode="disabled" fills full drawable size
        player.stretch_mode = "disabled"
        player._sync_3d_viewport()
        assert player.presentation_rect == pygame.Rect(0, 0, 1600, 720)
        assert player.render3d_system.viewport_rect == (0, 0, 1600, 720)
        assert player.render_surface.get_size() == (1600, 720)

    def test_windows_3d_fullscreen_uses_gpu_renderer_and_fbo(self, tmp_path, isolated_runtime_env, monkeypatch):
        _, scene_path = _create_sample_project(tmp_path)
        player = RuntimePlayer(str(scene_path), web_mode=False)
        player._resolve_project_dir()
        player._read_config()
        player.use_3d_mode = True
        player.window_fullscreen = True
        player.design_width = 1280
        player.design_height = 720
        player.stretch_mode = "fit"

        monkeypatch.setattr("core.player.sys.platform", "win32")
        monkeypatch.setenv("SDL_VIDEODRIVER", "windows")

        gpu_calls = []

        class _FakeGPURenderer:
            window_size = (1920, 1080)

        monkeypatch.setattr("core.player.GPURenderer.is_available", staticmethod(lambda: True))
        monkeypatch.setattr(
            "core.player.GPURenderer.create",
            staticmethod(lambda **kwargs: gpu_calls.append(kwargs) or _FakeGPURenderer()),
        )
        monkeypatch.setattr(
            "core.player.Renderer3D.create_from_current_context",
            staticmethod(lambda: pytest.fail("Should not create fullscreen WGL window on Windows")),
        )

        player._init_display()
        assert player.renderer_3d is None
        assert player.gpu_renderer is not None
        assert gpu_calls and gpu_calls[-1]["fullscreen"] is True

        player._create_systems()
        player.scene = player._load_scene(str(scene_path))
        assert player.render3d_system.use_fbo is True
        assert player.render_surface.get_size() == (1280, 720)
        assert player._can_render_direct_gpu() is False
