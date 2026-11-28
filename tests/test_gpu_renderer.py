import asyncio
import json
import os
import pygame
import pytest

from core.components import CameraComponent, SpriteRenderer, Transform
from core.ecs import World
from core.gpu_renderer import GPURenderer
from core.input import Input
from core.player import RuntimePlayer
from core.resources import ResourceManager
from core.scene import Scene
from core.serializer import SceneSerializer
from core.systems.render_system import RenderSystem


@pytest.fixture
def gpu_dummy_env(monkeypatch):
    snap = ResourceManager.snapshot()
    orig_cwd = os.getcwd()
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    ResourceManager.set_headless(True)
    yield
    os.chdir(orig_cwd)
    if pygame.display.get_init():
        pygame.display.quit()
    ResourceManager.restore(snap)
    Input.set_mouse_mapper(None)


class TestGPURenderer:
    def test_gpu_renderer_create_present_sprite_cache_and_lru_eviction(self, gpu_dummy_env):
        assert GPURenderer.is_available() is True
        gpu = GPURenderer.create(
            width=640,
            height=360,
            title="GPU Test",
            resizable=True,
            smooth=True,
            hidden=True,
        )
        try:
            gpu.max_textures = 3
            assert gpu.window_size == (640, 360)

            # Virtual resolution streaming presentation without CPU smoothscale
            frame = pygame.Surface((320, 180))
            frame.fill((20, 40, 60))
            gpu.present_surface(frame, pygame.Rect(0, 0, 640, 360), smooth=True)
            assert gpu._frame_texture is not None
            assert gpu._frame_size == (320, 180)

            # Flip smooth quality cleanly rebuilds filter mode
            gpu.present_surface(frame, pygame.Rect(0, 0, 640, 360), smooth=False)
            assert gpu.smooth is False

            # Sprite texture cache + hardware quad drawing + LRU bound
            surfaces = []
            for idx in range(4):
                s = pygame.Surface((16, 16), pygame.SRCALPHA, 32)
                s.fill((idx * 50, 100, 150, 255))
                surfaces.append(s)
                assert gpu.draw_sprite(s, pygame.Rect(idx * 20, 0, 32, 32), angle=15.0 * idx, flip_x=bool(idx % 2)) is True
            assert len(gpu._texture_cache) == 3

            # Cached texture hit does not re-upload
            t1 = gpu.get_texture(surfaces[-1])
            t2 = gpu.get_texture(surfaces[-1])
            assert t1 is t2
        finally:
            gpu.close()
            pygame.quit()

    def test_render_system_render_sprites_gpu(self, gpu_dummy_env):
        gpu = GPURenderer.create(width=320, height=240, hidden=True)
        try:
            world = World()
            cam = world.create_entity("Cam")
            cam.add_component(Transform(0.0, 0.0))
            cam.add_component(CameraComponent(active=True))

            sprite_img = pygame.Surface((16, 16), pygame.SRCALPHA, 32)
            sprite_img.fill((255, 255, 255, 255))

            on_screen = world.create_entity("OnScreen")
            on_screen.add_component(Transform(10.0, -20.0, rotation=45.0, scale_x=-2.0, scale_y=1.5))
            sr = SpriteRenderer(width=16, height=16)
            sr.image = sprite_img
            on_screen.add_component(sr)

            off_screen = world.create_entity("OffScreen")
            off_screen.add_component(Transform(5000.0, 5000.0))
            sr2 = SpriteRenderer(width=16, height=16)
            sr2.image = sprite_img
            off_screen.add_component(sr2)

            rs = RenderSystem(pygame.Surface((320, 240)))
            rs.world = world
            rs.set_gpu_renderer(gpu)

            views = rs.get_camera_views(world.entities)
            gpu.begin_frame((0, 0, 0, 255))
            drawn = rs.render_sprites_gpu(views[0], world.entities)
            gpu.end_frame()
            assert drawn == 1
        finally:
            gpu.close()
            pygame.quit()

    def test_runtime_player_gpu_mode_and_fallback(self, tmp_path, gpu_dummy_env, monkeypatch):
        proj = tmp_path / "gpu_game"
        scenes = proj / "scenes"
        scenes.mkdir(parents=True)
        scn = Scene("Main")
        scn.world.create_entity("Cam").add_component(Transform()).entity.add_component(CameraComponent(active=True))
        scene_path = scenes / "main.scn"
        scene_path.write_text(SceneSerializer.to_json(scn), encoding="utf-8")
        (proj / "project.config").write_text(
            json.dumps({
                "display": {
                    "virtual_resolution": {"width": 320, "height": 180},
                    "window": {"width": 640, "height": 360, "resizable": True},
                    "gpu_acceleration": True,
                }
            }),
            encoding="utf-8",
        )

        player = RuntimePlayer(str(scene_path), web_mode=False)
        frames = {"n": 0}
        orig_update = Input.update

        def stop_soon(*args, **kwargs):
            frames["n"] += 1
            if frames["n"] >= 2:
                player.running = False
            return orig_update(*args, **kwargs)

        monkeypatch.setattr(Input, "update", stop_soon)
        with pytest.raises(SystemExit):
            asyncio.run(player.run())
        assert frames["n"] >= 2
        assert player.gpu_renderer is None  # Cleanly closed on exit
        assert player.render_system.gpu_renderer is not None

        # Verify graceful software fallback if GPURenderer.create raises
        monkeypatch.setattr(GPURenderer, "create", classmethod(lambda cls, **kw: (_ for _ in ()).throw(RuntimeError("No GPU"))))
        fb_player = RuntimePlayer(str(scene_path), web_mode=False, gpu_acceleration=True)
        fb_player._resolve_project_dir()
        fb_player._read_config()
        fb_player._init_display()
        assert fb_player.gpu_renderer is None
        assert fb_player.screen is not None

    def test_render_frame_gpu_tilemap_ui_cache_and_lighting_fallback(self, gpu_dummy_env):
        from core.components import ButtonComponent, PointLight2D, TextRenderer, TileLayer, TilemapComponent, Tileset
        from core.systems.lighting_system import LightingSystem

        gpu = GPURenderer.create(width=640, height=360, hidden=True)
        try:
            world = World()
            cam = world.create_entity("Cam")
            cam.add_component(Transform(0.0, 0.0))
            cam.add_component(CameraComponent(active=True))

            tile_surf = pygame.Surface((32, 32), pygame.SRCALPHA, 32)
            tile_surf.fill((40, 120, 200, 255))
            tm_ent = world.create_entity("Map")
            tm_ent.add_component(Transform(-32.0, -32.0))
            tm = TilemapComponent(
                map_width=2,
                map_height=2,
                tileset=Tileset(tile_width=32, tile_height=32),
                layers=[TileLayer(name="Base", width=2, height=2, tiles=[1, 1, 1, 0])],
            )
            tm._tileset_cache_key = ("", 32, 32, 0, 0)
            tm._tileset_frames = [tile_surf]
            tm_ent.add_component(tm)

            sp_ent = world.create_entity("Hero")
            sp_ent.add_component(Transform(0.0, 0.0))
            sr = SpriteRenderer(width=16, height=16)
            sr.image = tile_surf
            sp_ent.add_component(sr)

            txt_ent = world.create_entity("Score")
            txt_ent.add_component(Transform(12.0, 10.0))
            txt_ent.add_component(TextRenderer(text="SCORE: 10", font_size=24))

            btn_ent = world.create_entity("Btn")
            btn_ent.add_component(Transform(20.0, 50.0))
            btn_ent.add_component(ButtonComponent(width=100, height=30, text="Go"))

            rs = RenderSystem(pygame.Surface((320, 180), pygame.SRCALPHA))
            rs.design_size = (320, 180)
            rs.set_gpu_renderer(gpu)
            world.add_system(rs)

            pres = pygame.Rect(0, 0, 640, 360)
            gpu.begin_frame((0, 0, 0, 255))
            gpu.fill_rect(pres, (20, 30, 40, 255))
            rs.render_frame_gpu(world.entities, dt=0.016, presentation_rect=pres)
            gpu.end_frame()

            cached_text = rs._get_text_surface(None, 48, "SCORE: 10", (255, 255, 255))
            assert cached_text is rs._get_text_surface(None, 48, "SCORE: 10", (255, 255, 255))

            # Direct GPU guard disables itself when an active light is present
            player = RuntimePlayer(web_mode=False)
            player.gpu_renderer = gpu
            player.render_system = rs
            player.lighting_system = LightingSystem(rs.surface)
            player.scene = Scene("S")
            player.scene.world = world
            assert player._can_render_direct_gpu() is True

            light_ent = world.create_entity("Lamp")
            light_ent.add_component(Transform(0.0, 0.0))
            light_ent.add_component(PointLight2D(radius=120.0))
            assert player._can_render_direct_gpu() is False
        finally:
            gpu.close()
            pygame.quit()
