import pytest
import math
from unittest.mock import MagicMock, patch
from core.ecs import World
from core.components.transform import Transform
from core.components.camera import CameraComponent


# We need pygame stubs for RenderSystem
@pytest.fixture(autouse=True)
def _init_pygame():
    import pygame
    if not pygame.get_init():
        pygame.init()
    if not pygame.font.get_init():
        pygame.font.init()
    yield


@pytest.fixture
def surface():
    import pygame
    return pygame.Surface((800, 600))


@pytest.fixture
def render_world(surface):
    from core.systems.render_system import RenderSystem
    world = World()
    rs = RenderSystem(surface)
    world.add_system(rs)
    return world, rs


class TestRenderSystemCreation:
    def test_render_phase(self, render_world):
        _, rs = render_world
        assert rs.update_phase == "render"

    def test_default_camera_values(self, render_world):
        _, rs = render_world
        assert rs.camera_x == 0.0
        assert rs.camera_y == 0.0
        assert rs.camera_zoom == 1.0
        assert rs.camera_rotation == 0.0

    def test_surface_size(self, render_world):
        _, rs = render_world
        w, h = rs._surface_size()
        assert w == 800
        assert h == 600


class TestCameraViews:
    def test_fallback_camera_when_no_components(self, render_world):
        world, rs = render_world
        views = rs.get_camera_views([])
        assert len(views) == 1
        assert views[0]["entity"] is None

    def test_camera_component_view(self, render_world):
        world, rs = render_world
        entity = world.create_entity("Cam")
        entity.add_component(Transform(x=100, y=200))
        cam = CameraComponent()
        cam.active = True
        cam.zoom = 2.0
        entity.add_component(cam)
        views = rs.get_camera_views(world.entities)
        assert len(views) >= 1
        assert views[0]["zoom"] == 2.0

    def test_inactive_camera_ignored(self, render_world):
        world, rs = render_world
        entity = world.create_entity("Cam")
        entity.add_component(Transform(x=0, y=0))
        cam = CameraComponent()
        cam.active = False
        entity.add_component(cam)
        views = rs.get_camera_views(world.entities)
        # Should fall back to default
        assert views[0]["entity"] is None

    def test_primary_camera_view(self, render_world):
        world, rs = render_world
        view = rs.get_primary_camera_view([])
        assert view is not None
        assert "x" in view
        assert "zoom" in view


class TestWorldScreenConversion:
    def test_world_to_screen_center(self, render_world):
        world, rs = render_world
        sx, sy = rs.world_to_screen(0, 0, [])
        assert sx == pytest.approx(400.0)
        assert sy == pytest.approx(300.0)

    def test_screen_to_world_center(self, render_world):
        world, rs = render_world
        wx, wy = rs.screen_to_world(400, 300, [])
        assert wx == pytest.approx(0.0, abs=1.0)
        assert wy == pytest.approx(0.0, abs=1.0)

    def test_roundtrip_conversion(self, render_world):
        world, rs = render_world
        wx, wy = 150.0, -75.0
        sx, sy = rs.world_to_screen(wx, wy, [])
        wx2, wy2 = rs.screen_to_world(sx, sy, [])
        assert wx2 == pytest.approx(wx, abs=0.1)
        assert wy2 == pytest.approx(wy, abs=0.1)

    def test_zoom_affects_conversion(self, render_world):
        world, rs = render_world
        rs.camera_zoom = 2.0
        rs.use_camera_components = False
        sx1, _ = rs.world_to_screen(100, 0, [])
        rs.camera_zoom = 1.0
        sx2, _ = rs.world_to_screen(100, 0, [])
        # At higher zoom, same world point is further from center in screen space
        assert abs(sx1 - 400) > abs(sx2 - 400)


class TestRenderSystemUpdate:
    def test_update_does_not_crash_empty_world(self, render_world):
        world, rs = render_world
        world.update(0.016)  # Should not crash

    def test_update_with_entity(self, render_world):
        import pygame
        world, rs = render_world
        entity = world.create_entity("Sprite")
        entity.add_component(Transform(x=0, y=0))
        # Manually add a mock sprite
        from core.components.sprite_renderer import SpriteRenderer
        sprite = MagicMock(spec=SpriteRenderer)
        sprite.image = pygame.Surface((32, 32))
        sprite.width = 32
        sprite.height = 32
        entity.components[SpriteRenderer] = sprite
        sprite.entity = entity
        world._component_cache.setdefault(SpriteRenderer, set()).add(entity)
        world.update(0.016)  # Should render without crash

    def test_skip_ui_render_flag(self, render_world):
        world, rs = render_world
        rs.skip_ui_render = True
        rs.render_ui = MagicMock()
        world.update(0.016)
        rs.render_ui.assert_not_called()


class TestLayerSortingCache:
    def test_set_layer_invalidates_sort_cache(self, render_world):
        world, rs = render_world
        world.layers = ["Default", "Foreground"]
        back = world.create_entity("Back")
        front = world.create_entity("Front")

        rs._get_sorted_entities(world.entities)
        assert rs._sorted_entities_cache is not None

        front.set_layer("Foreground")
        assert rs._sorted_entities_cache is None

        sorted_entities = rs._get_sorted_entities(world.entities)
        assert [e.name for e in sorted_entities] == ["Back", "Front"]

        back.set_layer("Foreground")
        front.set_layer("Default")
        resorted = rs._get_sorted_entities(world.entities)
        assert [e.name for e in resorted] == ["Front", "Back"]

    def test_inplace_layers_mutation_invalidates_sort_cache(self, render_world):
        world, rs = render_world
        world.layers = ["Default", "LayerA", "LayerB"]
        a = world.create_entity("A")
        b = world.create_entity("B")
        a.set_layer("LayerA")
        b.set_layer("LayerB")

        first = rs._get_sorted_entities(world.entities)
        assert [e.name for e in first] == ["A", "B"]

        # Mutate world.layers list in-place (as Inspector layer dialog does)
        world.layers[:] = ["Default", "LayerB", "LayerA"]
        second = rs._get_sorted_entities(world.entities)
        assert [e.name for e in second] == ["B", "A"]


class TestTilemapSpriteLayerOrder:
    def _make_solid_tilemap(self, world, layer_name: str, rgb: tuple[int, int, int]):
        import pygame
        from core.components.tilemap import TilemapComponent, Tileset, TileLayer

        tile_surf = pygame.Surface((32, 32))
        tile_surf.fill(rgb)

        ent = world.create_entity(f"Tilemap_{layer_name}")
        ent.set_layer(layer_name)
        # Top-left at (-16, -16) places tile (0, 0) center directly at world (0, 0) -> screen (400, 300)
        ent.add_component(Transform(x=-16.0, y=-16.0))
        tm = TilemapComponent(
            tileset=Tileset(tile_width=32, tile_height=32),
            layers=[TileLayer(name="L0", width=1, height=1)],
        )
        tm.layers[0].set_world(0, 0, 1)
        tm.get_tileset_frames = lambda: [tile_surf]
        ent.add_component(tm)
        return ent

    def _make_solid_sprite(self, world, layer_name: str, rgb: tuple[int, int, int]):
        import pygame
        from core.components.sprite_renderer import SpriteRenderer

        ent = world.create_entity(f"Sprite_{layer_name}")
        ent.set_layer(layer_name)
        ent.add_component(Transform(x=0.0, y=0.0))
        sr = SpriteRenderer(color=rgb, width=32, height=32)
        sr.image = pygame.Surface((32, 32))
        sr.image.fill(rgb)
        ent.add_component(sr)
        return ent

    def test_sprite_below_foreground_tilemap_is_occluded_by_tilemap(self, render_world):
        world, rs = render_world
        world.layers = ["Default", "Background", "Middle", "Foreground"]

        self._make_solid_tilemap(world, "Background", (10, 200, 10))
        self._make_solid_sprite(world, "Middle", (200, 10, 10))
        self._make_solid_tilemap(world, "Foreground", (10, 10, 220))

        rs.surface.fill((0, 0, 0))
        rs.update(0.016, world.entities)
        assert rs.surface.get_at((400, 300))[:3] == (10, 10, 220)

    def test_foreground_sprite_draws_above_background_tilemap(self, render_world):
        world, rs = render_world
        world.layers = ["Default", "Background", "Foreground"]

        self._make_solid_tilemap(world, "Background", (10, 200, 10))
        self._make_solid_sprite(world, "Foreground", (220, 20, 20))

        rs.surface.fill((0, 0, 0))
        rs.update(0.016, world.entities)
        assert rs.surface.get_at((400, 300))[:3] == (220, 20, 20)


class TestViewportCulling:
    def test_offscreen_ui_entity_is_culled(self, render_world):
        import pygame
        from core.components.ui import ButtonComponent
        world, rs = render_world
        e = world.create_entity("Btn")
        e.add_component(Transform(x=5000.0, y=5000.0))
        e.add_component(ButtonComponent(width=50, height=50, normal_color=(255, 0, 0)))
        rs.overlay_dirty = False
        rs.render_ui(world.entities)
        assert rs.overlay_dirty is False

    def test_onscreen_ui_entity_draws(self, render_world):
        from core.components.ui import ButtonComponent
        world, rs = render_world
        e = world.create_entity("Btn")
        e.add_component(Transform(x=100.0, y=100.0))
        e.add_component(ButtonComponent(width=50, height=50, normal_color=(255, 0, 0)))
        rs.surface.fill((0, 0, 0))
        rs.overlay_dirty = False
        rs.render_ui(world.entities)
        assert rs.overlay_dirty is True
        r, g, b, _ = rs.surface.get_at((110, 110))
        assert r > 200 and g < 50 and b < 50

    def _make_particle_emitter(self, world, x: float):
        from core.components.particle_emitter import ParticleEmitterComponent
        e = world.create_entity(f"FX_{x}")
        e.add_component(Transform(x=x, y=0.0))
        e.add_component(ParticleEmitterComponent(
            one_shot=True,
            burst_count=4,
            emission_rate=0.0,
            lifetime_min=10.0,
            lifetime_max=10.0,
            speed_min=0.0,
            speed_max=0.0,
            start_size_min=8.0,
            start_size_max=8.0,
            end_size_min=8.0,
            end_size_max=8.0,
            start_color=(255, 0, 0, 255),
            end_color=(255, 0, 0, 255),
            shape=ParticleEmitterComponent.SHAPE_PIXEL,
        ))
        return e

    def test_offscreen_particle_emitter_is_culled(self, render_world):
        from core.components.particle_emitter import ParticleEmitterComponent
        from core.systems.particle_system import ParticleSystem
        world, rs = render_world
        world.add_system(ParticleSystem())
        e = self._make_particle_emitter(world, 5000.0)
        world.update(0.016)
        emitter = e.get_component(ParticleEmitterComponent)
        assert emitter._particle_state["alive"] > 0
        assert rs.overlay_dirty is False

    def test_onscreen_particle_emitter_draws(self, render_world):
        from core.systems.particle_system import ParticleSystem
        world, rs = render_world
        world.add_system(ParticleSystem())
        e = self._make_particle_emitter(world, 0.0)
        world.update(0.016)
        assert rs.overlay_dirty is True

    def test_particle_emitter_screen_bounds(self, render_world):
        import numpy as np
        import pygame
        from core.components.particle_emitter import ParticleEmitterComponent
        _, rs = render_world
        state = {
            "alive": 2,
            "x": np.array([0.0, 100.0], dtype=np.float32),
            "y": np.array([0.0, 0.0], dtype=np.float32),
            "size0": np.array([10.0, 10.0], dtype=np.float32),
            "size1": np.array([10.0, 10.0], dtype=np.float32),
        }
        emitter = ParticleEmitterComponent(local_space=False)
        camera_view = {
            "x": 0.0, "y": 0.0, "zoom": 1.0, "rotation": 0.0,
            "viewport": pygame.Rect(0, 0, 800, 600),
        }
        bounds = rs._particle_emitter_screen_bounds(state, (0, 0, 0, 1, 1), emitter, camera_view)
        assert bounds is not None
        sx, sy, radius = bounds[:3]
        assert sx == pytest.approx(450.0)
        assert sy == pytest.approx(300.0)
        assert radius == pytest.approx(62.0)
        # World-space center/radius are also returned for distance culling.
        assert bounds[3] == pytest.approx(50.0)
        assert bounds[4] == pytest.approx(0.0)
        assert bounds[5] == pytest.approx(60.0)

    def _make_camera(self, world, max_render_distance: float):
        from core.components.camera import CameraComponent
        cam = world.create_entity("Cam")
        cam.add_component(Transform(x=0.0, y=0.0))
        cam.add_component(CameraComponent(max_render_distance=max_render_distance))
        return cam

    def _make_sprite(self, world, name: str, x: float, rgb=(255, 0, 0)):
        import pygame
        from core.components.sprite_renderer import SpriteRenderer
        e = world.create_entity(name)
        e.add_component(Transform(x=x, y=0.0))
        sr = SpriteRenderer(color=rgb, width=32, height=32)
        sr.image = pygame.Surface((32, 32))
        sr.image.fill(rgb)
        e.add_component(sr)
        return e

    def test_sprite_beyond_max_render_distance_culled(self, render_world):
        world, rs = render_world
        self._make_camera(world, 100.0)
        self._make_sprite(world, "Near", 50.0)
        self._make_sprite(world, "Far", 300.0)
        rs.surface.fill((0, 0, 0))
        world.update(0.016)
        # Near sprite at world x=50 -> screen x=450; far at x=300 -> screen x=700
        # is inside the viewport but beyond max_render_distance=100.
        assert rs.surface.get_at((450, 300))[:3] == (255, 0, 0)
        assert rs.surface.get_at((700, 300))[:3] == (0, 0, 0)

    def test_particle_emitter_beyond_max_render_distance_culled(self, render_world):
        from core.systems.particle_system import ParticleSystem
        world, rs = render_world
        world.add_system(ParticleSystem())
        self._make_camera(world, 100.0)
        # Emitter at x=300 is inside the 800px viewport (screen x=700) but
        # beyond the 100-unit render distance.
        self._make_particle_emitter(world, 300.0)
        world.update(0.016)
        assert rs.overlay_dirty is False

    def test_particle_emitter_within_max_render_distance_draws(self, render_world):
        from core.systems.particle_system import ParticleSystem
        world, rs = render_world
        world.add_system(ParticleSystem())
        self._make_camera(world, 100.0)
        self._make_particle_emitter(world, 50.0)
        world.update(0.016)
        assert rs.overlay_dirty is True

    def test_live_transform_edits_render_without_simulate(self, render_world):
        world, rs = render_world
        rs.use_camera_components = False
        sprite = self._make_sprite(world, "Movable", 100.0, rgb=(0, 255, 0))
        tr = sprite.get_component(Transform)
        tr.y = 300.0

        # Initial render at (100, 300) -> screen (500, 600) with default camera at (0, 0)
        # Put camera at (400, 300) so (100, 300) maps to (100, 300) on 800x600 surface.
        rs.camera_x = 400.0
        rs.camera_y = 300.0
        rs.surface.fill((0, 0, 0))
        world.render(1.0 / 60.0, 1.0)
        assert rs.surface.get_at((100, 300))[:3] == (0, 255, 0)

        # Mutate Transform directly (as 2D Gizmo does in edit mode) without simulate()
        tr.translate(150.0, 50.0)
        tr.rotate(45.0)
        tr.scale(1.5, -2.0)

        values = rs._get_entity_transform_values(sprite, tr)
        assert values == pytest.approx((250.0, 350.0, 45.0, 2.5, -1.0))

        rs.surface.fill((0, 0, 0))
        world.render(1.0 / 60.0, 1.0)
        assert rs.surface.get_at((100, 300))[:3] == (0, 0, 0)
        assert rs.surface.get_at((250, 350))[:3] == (0, 255, 0)

    def test_substep_interpolation_still_used_below_one(self, render_world):
        world, rs = render_world
        sprite = self._make_sprite(world, "Interp", 0.0)
        tr = sprite.get_component(Transform)
        world.sync_interpolation_state()
        tr.x = 100.0
        world.simulate(1.0 / 60.0)

        rs.interpolation_alpha = 0.5
        values = rs._get_entity_transform_values(sprite, tr)
        assert values[0] == pytest.approx(50.0)
