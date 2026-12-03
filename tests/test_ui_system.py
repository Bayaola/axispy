import pytest
from unittest.mock import MagicMock, patch, PropertyMock
from core.ecs import World, Entity
from core.components.transform import Transform
from core.components.ui import (
    ButtonComponent, TextInputComponent, SliderComponent,
    CheckBoxComponent, UIComponent, HBoxContainerComponent,
    VBoxContainerComponent, GridBoxContainerComponent,
    TextRenderer, ProgressBarComponent,
)


# ---------------------------------------------------------------------------
# UI Component unit tests
# ---------------------------------------------------------------------------

class TestButtonComponent:
    def test_defaults(self):
        b = ButtonComponent()
        assert b.text == "Button"
        assert b.width == 100.0
        assert b.height == 40.0
        assert b.is_hovered is False
        assert b.is_pressed is False

    def test_custom_colors(self):
        b = ButtonComponent(
            normal_color=(10, 20, 30),
            hover_color=(40, 50, 60),
            pressed_color=(70, 80, 90),
        )
        assert b.normal_color == (10, 20, 30)
        assert b.hover_color == (40, 50, 60)
        assert b.pressed_color == (70, 80, 90)


class TestTextInputComponent:
    def test_defaults(self):
        t = TextInputComponent()
        assert t.text == ""
        assert t.placeholder == "Enter text..."
        assert t.is_focused is False
        assert t.cursor_visible is False

    def test_custom_text(self):
        t = TextInputComponent(text="hello", placeholder="type here")
        assert t.text == "hello"
        assert t.placeholder == "type here"


class TestSliderComponent:
    def test_defaults(self):
        s = SliderComponent()
        assert s.value == 0.0
        assert s.min_value == 0.0
        assert s.max_value == 1.0
        assert s.is_dragging is False

    def test_custom_range(self):
        s = SliderComponent(value=5, min_value=0, max_value=10)
        assert s.value == 5
        assert s.max_value == 10


class TestCheckBoxComponent:
    def test_defaults(self):
        c = CheckBoxComponent()
        assert c.checked is False
        assert c.size == 20.0

    def test_checked_true(self):
        c = CheckBoxComponent(checked=True)
        assert c.checked is True


class TestProgressBarComponent:
    def test_defaults(self):
        p = ProgressBarComponent()
        assert p.value == 0.5
        assert p.min_value == 0.0
        assert p.max_value == 1.0

    def test_custom_value(self):
        p = ProgressBarComponent(value=0.75)
        assert p.value == 0.75


class TestTextRenderer:
    def test_defaults(self):
        t = TextRenderer()
        assert t.text == "Text"
        assert t.font_size == 24


class TestHBoxContainerComponent:
    def test_defaults(self):
        h = HBoxContainerComponent()
        assert h.spacing == 5.0


class TestVBoxContainerComponent:
    def test_defaults(self):
        v = VBoxContainerComponent()
        assert v.spacing == 5.0


class TestGridBoxContainerComponent:
    def test_defaults(self):
        g = GridBoxContainerComponent()
        assert g.columns == 2


# ---------------------------------------------------------------------------
# UISystem tests (requires pygame)
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _init_pygame():
    import pygame
    if not pygame.get_init():
        pygame.init()
    if not pygame.font.get_init():
        pygame.font.init()
    yield


@pytest.fixture
def ui_world():
    from core.systems.ui_system import UISystem
    world = World()
    world.add_system(UISystem())
    return world


class TestUISystemCreation:
    def test_required_components(self):
        from core.systems.ui_system import UISystem
        s = UISystem()
        assert ButtonComponent in s.required_components
        assert TextInputComponent in s.required_components
        assert SliderComponent in s.required_components
        assert CheckBoxComponent in s.required_components

    def test_initial_state(self):
        from core.systems.ui_system import UISystem
        s = UISystem()
        assert s.focused_entity is None
        assert s.dragging_entity is None


class TestUISystemButtonHandling:
    @patch("core.systems.ui_system.Input")
    def test_button_hover(self, mock_input, ui_world):
        entity = ui_world.create_entity("Btn")
        entity.add_component(Transform(x=100, y=100))
        btn = ButtonComponent(width=100, height=40)
        entity.add_component(btn)
        mock_input.get_game_mouse_position.return_value = (100, 100)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert btn.is_hovered is True

    @patch("core.systems.ui_system.Input")
    def test_button_not_hovered_when_far(self, mock_input, ui_world):
        entity = ui_world.create_entity("Btn")
        entity.add_component(Transform(x=100, y=100))
        btn = ButtonComponent(width=100, height=40)
        entity.add_component(btn)
        mock_input.get_game_mouse_position.return_value = (999, 999)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert btn.is_hovered is False

    @patch("core.systems.ui_system.Input")
    def test_button_press(self, mock_input, ui_world):
        entity = ui_world.create_entity("Btn")
        entity.add_component(Transform(x=100, y=100))
        btn = ButtonComponent(width=100, height=40)
        entity.add_component(btn)
        mock_input.get_game_mouse_position.return_value = (100, 100)
        mock_input.get_mouse_button.return_value = True
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert btn.is_pressed is True


class TestUISystemCheckboxHandling:
    @patch("core.systems.ui_system.Input")
    def test_checkbox_toggle(self, mock_input, ui_world):
        entity = ui_world.create_entity("Chk")
        entity.add_component(Transform(x=100, y=100))
        chk = CheckBoxComponent(size=20)
        entity.add_component(chk)
        assert chk.checked is False
        # Simulate click: mouse pressed this frame, not last frame
        ui_sys = ui_world.get_system(type(ui_world.systems[-1]))
        ui_sys.last_mouse_pressed = False
        mock_input.get_game_mouse_position.return_value = (100, 100)
        mock_input.get_mouse_button.return_value = True
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert chk.checked is True


class TestUISystemSliderHandling:
    @patch("core.systems.ui_system.Input")
    def test_slider_drag(self, mock_input, ui_world):
        entity = ui_world.create_entity("Slider")
        entity.add_component(Transform(x=100, y=100))
        slider = SliderComponent(value=0.0, width=200, height=20)
        entity.add_component(slider)
        ui_sys = ui_world.get_system(type(ui_world.systems[-1]))
        ui_sys.last_mouse_pressed = False
        # Click on slider track midpoint
        mock_input.get_game_mouse_position.return_value = (200, 100)
        mock_input.get_mouse_button.return_value = True
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        # Value should have changed from initial 0.0
        assert slider.value != 0.0 or slider.is_dragging is True


class TestUISystemLayoutHBox:
    @patch("core.systems.ui_system.Input")
    def test_hbox_layout(self, mock_input, ui_world):
        container = ui_world.create_entity("HBox")
        container.add_component(Transform(x=0, y=0))
        hbox = HBoxContainerComponent(spacing=10)
        container.add_component(hbox)

        child1 = ui_world.create_entity("C1")
        child1.add_component(Transform(x=0, y=0))
        child1.add_component(ButtonComponent(width=50, height=30))
        container.add_child(child1)

        child2 = ui_world.create_entity("C2")
        child2.add_component(Transform(x=0, y=0))
        child2.add_component(ButtonComponent(width=50, height=30))
        container.add_child(child2)

        mock_input.get_game_mouse_position.return_value = (0, 0)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        ui_world.update(0.016)

        t1 = child1.get_component(Transform)
        t2 = child2.get_component(Transform)
        # Children should be laid out horizontally with spacing
        assert t2.x > t1.x


class TestUISystemLayoutVBox:
    @patch("core.systems.ui_system.Input")
    def test_vbox_layout(self, mock_input, ui_world):
        container = ui_world.create_entity("VBox")
        container.add_component(Transform(x=0, y=0))
        vbox = VBoxContainerComponent(spacing=10)
        container.add_component(vbox)

        child1 = ui_world.create_entity("C1")
        child1.add_component(Transform(x=0, y=0))
        child1.add_component(ButtonComponent(width=50, height=30))
        container.add_child(child1)

        child2 = ui_world.create_entity("C2")
        child2.add_component(Transform(x=0, y=0))
        child2.add_component(ButtonComponent(width=50, height=30))
        container.add_child(child2)

        mock_input.get_game_mouse_position.return_value = (0, 0)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        ui_world.update(0.016)

        t1 = child1.get_component(Transform)
        t2 = child2.get_component(Transform)
        # Children should be laid out vertically with spacing
        assert t2.y > t1.y


class TestUISystemTextInput:
    @patch("core.systems.ui_system.Input")
    def test_focus_on_click(self, mock_input, ui_world):
        entity = ui_world.create_entity("TI")
        entity.add_component(Transform(x=100, y=100))
        ti = TextInputComponent(width=200, height=30)
        entity.add_component(ti)
        ui_sys = ui_world.get_system(type(ui_world.systems[-1]))
        ui_sys.last_mouse_pressed = False
        mock_input.get_game_mouse_position.return_value = (100, 100)
        mock_input.get_mouse_button.return_value = True
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert ti.is_focused is True

    @patch("core.systems.ui_system.Input")
    def test_unfocus_on_click_outside(self, mock_input, ui_world):
        entity = ui_world.create_entity("TI")
        entity.add_component(Transform(x=100, y=100))
        ti = TextInputComponent(width=200, height=30)
        entity.add_component(ti)
        ti.is_focused = True
        ui_sys = ui_world.get_system(type(ui_world.systems[-1]))
        ui_sys.focused_entity = entity
        ui_sys.last_mouse_pressed = False
        mock_input.get_game_mouse_position.return_value = (999, 999)
        mock_input.get_mouse_button.return_value = True
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert ti.is_focused is False


class TestUISystemEmptyWorld:
    @patch("core.systems.ui_system.Input")
    def test_no_crash_empty_entities(self, mock_input, ui_world):
        mock_input.get_game_mouse_position.return_value = (0, 0)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        ui_world.update(0.016)  # Should not crash


# ---------------------------------------------------------------------------
# UICanvasComponent / dual-mode UI tests
# ---------------------------------------------------------------------------

from core.components.transform3d import Transform3D
from core.components.ui import UICanvasComponent, resolve_ui_mode, resolve_pixels_per_unit


class TestUICanvasComponent:
    def test_defaults(self):
        c = UICanvasComponent()
        assert c.mode == "screen"
        assert c.pixels_per_unit == 100.0
        assert c.sort_order == 0

    def test_world_mode(self):
        c = UICanvasComponent(mode="world", pixels_per_unit=50.0, sort_order=3)
        assert c.mode == "world"
        assert c.pixels_per_unit == 50.0
        assert c.sort_order == 3

    def test_invalid_mode_falls_back_to_screen(self):
        assert UICanvasComponent(mode="bogus").mode == "screen"

    def test_pixels_per_unit_minimum(self):
        assert UICanvasComponent(pixels_per_unit=0).pixels_per_unit == 1.0


class TestResolveUIMode:
    def test_default_is_screen(self, ui_world):
        e = ui_world.create_entity("E")
        assert resolve_ui_mode(e) == "screen"
        assert resolve_pixels_per_unit(e) == 100.0

    def test_own_canvas_wins(self, ui_world):
        e = ui_world.create_entity("E")
        e.add_component(UICanvasComponent(mode="world", pixels_per_unit=200.0))
        assert resolve_ui_mode(e) == "world"
        assert resolve_pixels_per_unit(e) == 200.0

    def test_inherited_from_parent(self, ui_world):
        parent = ui_world.create_entity("Canvas")
        parent.add_component(UICanvasComponent(mode="world", pixels_per_unit=64.0))
        child = ui_world.create_entity("Child")
        parent.add_child(child)
        assert resolve_ui_mode(child) == "world"
        assert resolve_pixels_per_unit(child) == 64.0


class TestUISystemScreenSpace3D:
    @patch("core.systems.ui_system.Input")
    def test_transform3d_screen_ui_hover(self, mock_input, ui_world):
        entity = ui_world.create_entity("Btn3D")
        entity.add_component(Transform3D(x=100, y=100))
        entity.add_component(UICanvasComponent(mode="screen"))
        btn = ButtonComponent(width=100, height=40)
        entity.add_component(btn)
        mock_input.get_game_mouse_position.return_value = (120, 110)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert btn.is_hovered is True

    @patch("core.systems.ui_system.Input")
    def test_world_ui_not_hovered_without_camera(self, mock_input, ui_world):
        entity = ui_world.create_entity("WorldBtn")
        entity.add_component(Transform3D(x=0, y=0, z=0))
        entity.add_component(UICanvasComponent(mode="world"))
        btn = ButtonComponent(width=100, height=40)
        entity.add_component(btn)
        mock_input.get_game_mouse_position.return_value = (120, 110)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        ui_world.update(0.016)
        assert btn.is_hovered is False


class TestWorldUIQuad:
    def test_build_quad_model_and_extents(self, ui_world):
        from core.ui_raster import build_world_ui_quad
        from core.math3d import Vector3
        entity = ui_world.create_entity("W")
        entity.add_component(Transform3D(x=1.0, y=2.0, z=3.0))
        entity.add_component(UICanvasComponent(mode="world", pixels_per_unit=100.0))
        entity.add_component(ButtonComponent(width=100, height=50))
        quad = build_world_ui_quad(entity)
        assert quad is not None
        model, wu, hu = quad
        # 100px @ 100px/unit = 1.0 world unit wide, 50px = 0.5 high
        assert wu == pytest.approx(1.0)
        assert hu == pytest.approx(0.5)
        # Default pivot is center: the unit-quad center (0.5, 0.5) sits at the
        # transform position.
        center = model.transform_point(Vector3(0.5, 0.5, 0.0))
        assert center.x == pytest.approx(1.0)
        assert center.y == pytest.approx(2.0)
        assert center.z == pytest.approx(3.0)

    def test_ray_hit_ui_quad_front(self, ui_world):
        from core.math3d import Vector3
        from core.ui_raster import build_world_ui_quad
        from core.systems.ui_system import UISystem
        entity = ui_world.create_entity("W")
        entity.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
        entity.add_component(UICanvasComponent(mode="world", pixels_per_unit=100.0))
        entity.add_component(ButtonComponent(width=100, height=50))
        model, wu, hu = build_world_ui_quad(entity)
        sys = UISystem()
        # Ray along -Z... quad faces +Z? Model has no rotation; quad plane is XY.
        # Cast from (0.25, 0.25, -5) toward +Z hits the quad center-ish.
        hit = sys._ray_hit_ui_quad(entity, Vector3(0.25, 0.25, -5.0), Vector3(0.0, 0.0, 1.0))
        assert hit is not None
        lx, ly, hit_wu, hit_hu, dist = hit
        assert 0.0 <= lx <= wu and 0.0 <= ly <= hu
        assert dist == pytest.approx(5.0, abs=0.01)
        # Miss: ray far outside the quad
        miss = sys._ray_hit_ui_quad(entity, Vector3(5.0, 5.0, -5.0), Vector3(0.0, 0.0, 1.0))
        assert miss is None

    def test_screen_mode_entity_is_not_world_ui(self, ui_world):
        from core.systems.ui_system import UISystem
        entity = ui_world.create_entity("S")
        entity.add_component(Transform3D(x=10, y=10))
        entity.add_component(ButtonComponent(width=10, height=10))
        sys = UISystem()
        assert sys._is_world_ui(entity) is False
        entity.add_component(UICanvasComponent(mode="world"))
        assert sys._is_world_ui(entity) is True


class TestWorldUIPicking:
    """Integration test: world-mode UI picked through Render3DSystem camera."""

    def _make_world_with_camera(self):
        from core.systems.ui_system import UISystem
        from core.systems.render3d_system import Render3DSystem
        from core.components.camera3d import Camera3D
        world = World()
        world.add_system(UISystem())
        world.add_system(Render3DSystem())
        cam_ent = world.create_entity("Cam")
        cam_ent.add_component(Transform3D(x=0.0, y=0.0, z=5.0))
        cam_ent.add_component(Camera3D(fov=60.0, near=0.1, far=100.0))
        return world

    @patch("core.systems.ui_system.Input")
    def test_world_ui_hover_via_camera_ray(self, mock_input):
        from core.math3d import Vector3
        world = self._make_world_with_camera()
        ui_sys = [s for s in world.systems if type(s).__name__ == "UISystem"][0]
        ui_sys.viewport_size = (800, 600)

        btn_ent = world.create_entity("WorldBtn")
        btn_ent.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
        btn_ent.add_component(UICanvasComponent(mode="world", pixels_per_unit=100.0))
        btn = ButtonComponent(width=100, height=50)
        btn_ent.add_component(btn)

        # Project the quad centre to screen pixels using the same view/proj
        # the picker will use, then feed that as the mouse position.
        view = ui_sys._get_primary_3d_view()
        assert view is not None
        pv = view["proj"] * view["view"]
        clip = pv.transform_point(Vector3(0.0, 0.0, 0.0))
        vx, vy, vw, vh = view["viewport"]
        px = vx + ((clip.x + 1.0) * 0.5) * vw
        # clip.y is NDC (y-up); screen y is flipped
        py = vy + (1.0 - ((clip.y + 1.0) * 0.5)) * vh

        mock_input.get_game_mouse_position.return_value = (px, py)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        world.update(0.016)
        assert btn.is_hovered is True

    @patch("core.systems.ui_system.Input")
    def test_world_ui_no_hover_when_off_quad(self, mock_input):
        world = self._make_world_with_camera()
        ui_sys = [s for s in world.systems if type(s).__name__ == "UISystem"][0]
        ui_sys.viewport_size = (800, 600)

        btn_ent = world.create_entity("WorldBtn")
        btn_ent.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
        btn_ent.add_component(UICanvasComponent(mode="world", pixels_per_unit=100.0))
        btn = ButtonComponent(width=100, height=50)
        btn_ent.add_component(btn)

        mock_input.get_game_mouse_position.return_value = (5.0, 5.0)
        mock_input.get_mouse_button.return_value = False
        mock_input.get_events.return_value = []
        world.update(0.016)
        assert btn.is_hovered is False

    def test_primary_3d_view_none_without_render3d_system(self):
        from core.systems.ui_system import UISystem
        world = World()
        world.add_system(UISystem())
        sys = world.systems[0]
        sys.viewport_size = (800, 600)
        assert sys._get_primary_3d_view() is None


class TestUIRenderSystemOrdering:
    """Regression: UIRenderSystem must run in the render phase AFTER lighting.

    System.__init__ assigns update_phase/priority as instance attributes, so
    declaring them as class attributes on a subclass silently does nothing —
    the system ran in the simulation phase and LightingSystem multiplied the
    already-drawn UI to near-black.
    """

    def test_phase_and_priority_are_instance_attributes(self):
        from core.systems.ui_render_system import UIRenderSystem
        from core.systems.render_system import RenderSystem
        import pygame
        rs = RenderSystem(pygame.Surface((64, 64)))
        urs = UIRenderSystem(rs)
        assert urs.update_phase == "render"
        assert urs.priority == 200

    def test_ui_survives_lighting_multiply(self):
        import pygame
        from core.components.light import PointLight2D
        from core.systems.lighting_system import LightingSystem
        from core.systems.render_system import RenderSystem
        from core.systems.ui_render_system import UIRenderSystem

        surf = pygame.Surface((400, 300))
        world = World()
        rs = RenderSystem(surf)
        rs.design_size = (400, 300)
        ls = LightingSystem(surf, {})
        urs = UIRenderSystem(rs)
        for s in (rs, ls, urs):
            world.add_system(s)

        btn_ent = world.create_entity("Btn")
        btn_ent.add_component(Transform(x=50, y=50))
        btn_ent.add_component(ButtonComponent(
            width=100, height=40, normal_color=(200, 30, 30)))
        light_ent = world.create_entity("L")
        light_ent.add_component(Transform(x=200, y=150))
        light_ent.add_component(PointLight2D(radius=500))

        world.update(0.016)
        r, g, b, _ = surf.get_at((50, 50))
        assert r > 150 and g < 100 and b < 100


class TestScreenUIMapping:
    def test_design_to_surface_scaling_when_flag_set(self):
        import pygame
        from core.systems.render_system import RenderSystem
        from core.components.ui import ButtonComponent
        surf = pygame.Surface((1600, 1200))
        rs = RenderSystem(surf)
        rs.design_size = (800, 600)
        rs.ui_map_design_to_surface = True
        world = World()
        world.add_system(rs)
        e = world.create_entity("B")
        e.add_component(Transform(x=100, y=100))
        e.add_component(ButtonComponent(width=10, height=10))
        # render_ui should not crash and should scale 2x
        rs.render_ui(world.entities)

    def test_no_scaling_when_flag_unset(self):
        import pygame
        from core.systems.render_system import RenderSystem
        from core.components.ui import ButtonComponent
        surf = pygame.Surface((1600, 1200))
        rs = RenderSystem(surf)
        rs.design_size = (800, 600)
        world = World()
        world.add_system(rs)
        e = world.create_entity("B")
        e.add_component(Transform(x=100, y=100))
        e.add_component(ButtonComponent(width=10, height=10))
        rs.render_ui(world.entities)


class TestUICanvasSerialization:
    def test_roundtrip(self):
        from core.serializer import SceneSerializer
        from core.ecs import World
        SceneSerializer._ensure_default_component_codecs()
        world = World()
        e = world.create_entity("C")
        e.add_component(UICanvasComponent(mode="world", pixels_per_unit=64.0, sort_order=2))
        raw = SceneSerializer.entity_to_json(e)
        target = World()
        spawned = SceneSerializer.entity_from_json(raw, target)
        assert spawned is not None
        c = spawned.get_component(UICanvasComponent)
        assert c is not None
        assert c.mode == "world"
        assert c.pixels_per_unit == pytest.approx(64.0)
        assert c.sort_order == 2


class TestCanvasNesting:
    """Canvases must not nest: an entity with a canvas cannot sit under
    another canvas, and no entity above a canvas may become one."""

    def test_descendants_inherit_parent_mode(self, ui_world):
        parent = ui_world.create_entity("Canvas")
        parent.add_component(UICanvasComponent(mode="world", pixels_per_unit=64.0))
        child = ui_world.create_entity("Child")  # no canvas of its own
        parent.add_child(child)
        assert resolve_ui_mode(child) == "world"
        assert resolve_pixels_per_unit(child) == 64.0

    def test_nearest_canvas_wins(self, ui_world):
        # Nested canvases are invalid, but resolution still uses the nearest
        # one if a scene file contains them.
        grandparent = ui_world.create_entity("Root")
        grandparent.add_component(UICanvasComponent(mode="world"))
        parent = ui_world.create_entity("Mid")
        parent.add_component(UICanvasComponent(mode="screen"))
        child = ui_world.create_entity("Leaf")
        grandparent.add_child(parent)
        parent.add_child(child)
        assert resolve_ui_mode(child) == "screen"

    def test_canvas_would_conflict_below_canvas(self, ui_world):
        from core.components.ui import canvas_would_conflict, has_canvas_ancestor
        canvas = ui_world.create_entity("Canvas")
        canvas.add_component(UICanvasComponent(mode="world"))
        widget = ui_world.create_entity("Widget")
        canvas.add_child(widget)
        assert has_canvas_ancestor(widget) is True
        assert canvas_would_conflict(widget) is True

    def test_canvas_would_conflict_above_canvas(self, ui_world):
        from core.components.ui import canvas_would_conflict, subtree_has_canvas
        group = ui_world.create_entity("Group")
        canvas = ui_world.create_entity("Canvas")
        canvas.add_component(UICanvasComponent())
        group.add_child(canvas)
        assert subtree_has_canvas(group) is True
        assert canvas_would_conflict(group) is True

    def test_canvas_would_conflict_clean_subtree(self, ui_world):
        from core.components.ui import canvas_would_conflict
        group = ui_world.create_entity("Group")
        child = ui_world.create_entity("Child")
        group.add_child(child)
        assert canvas_would_conflict(group) is False
        assert canvas_would_conflict(child) is False


class TestWorldModeFallback:
    """World-mode UI without Transform3D must render as screen UI, not vanish."""

    def test_render_ui_falls_back_for_world_without_t3d(self):
        import pygame
        from core.systems.render_system import RenderSystem
        from core.components.ui import ButtonComponent
        from core.components.transform3d import Transform3D
        surf = pygame.Surface((800, 600))
        rs = RenderSystem(surf)
        rs.design_size = (800, 600)
        world = World()
        world.add_system(rs)

        # 2D Transform only + world mode -> screen-rendered
        e2d = world.create_entity("Btn2D")
        e2d.add_component(Transform(x=100, y=100))
        e2d.add_component(UICanvasComponent(mode="world"))
        e2d.add_component(ButtonComponent(width=10, height=10))

        # Transform3D + world mode -> skipped (world quad path)
        e3d = world.create_entity("Btn3D")
        e3d.add_component(Transform3D(x=50, y=50))
        e3d.add_component(UICanvasComponent(mode="world"))
        e3d.add_component(ButtonComponent(width=10, height=10))

        rs.render_ui(world.entities)
        # 2D entity's button color drawn near (100,100) (center, default pivot);
        # 3D entity skipped (world quad path)
        assert surf.get_at((100, 100)) == (100, 100, 100, 255)  # ButtonComponent default

    def test_get_ui_transform_consistent_with_render(self):
        from core.systems.ui_system import UISystem
        from core.components.transform3d import Transform3D
        world = World()
        # world mode + Transform only -> screen transform (input works)
        e = world.create_entity("A")
        e.add_component(Transform(x=1, y=2))
        e.add_component(UICanvasComponent(mode="world"))
        assert UISystem._get_ui_transform(e) is not None
        # world mode + Transform3D -> None (world picking)
        e2 = world.create_entity("B")
        e2.add_component(Transform3D(x=1, y=2))
        e2.add_component(UICanvasComponent(mode="world"))
        assert UISystem._get_ui_transform(e2) is None
        # world mode + both transforms -> None (world picking wins)
        e3 = world.create_entity("C")
        e3.add_component(Transform(x=1, y=2))
        e3.add_component(Transform3D(x=1, y=2))
        e3.add_component(UICanvasComponent(mode="world"))
        assert UISystem._get_ui_transform(e3) is None


class TestAutoCanvasParent:
    """UI elements must always have a UICanvas ancestor in the hierarchy."""

    def test_create_ui_element_wraps_in_canvas(self):
        from core import factories
        from core.components.ui import UICanvasComponent, find_ui_canvas
        world = World()
        btn = factories.create_ui_element(world, "button", dimension="2d")
        # widget itself must NOT carry the canvas
        assert btn.get_component(UICanvasComponent) is None
        # but it must have a canvas ancestor
        assert find_ui_canvas(btn) is not None
        assert find_ui_canvas(btn).mode == "screen"
        assert btn.parent is not None
        assert btn.parent.get_component(UICanvasComponent) is not None

    def test_second_element_shares_existing_canvas(self):
        from core import factories
        from core.components.ui import UICanvasComponent, find_ui_canvas
        world = World()
        b1 = factories.create_ui_element(world, "button", dimension="2d")
        canvas = b1.parent
        # create second button under the same canvas
        b2 = factories.create_ui_element(world, "text", dimension="2d", parent=canvas)
        assert b2.parent is canvas
        canvases = [e for e in world.entities
                    if e.get_component(UICanvasComponent) is not None]
        assert len(canvases) == 1

    def test_spawn_under_unrelated_parent_inserts_canvas_between(self):
        from core import factories
        from core.components.ui import UICanvasComponent, find_ui_canvas
        world = World()
        group = world.create_entity("Group")
        btn = factories.spawn_by_kind(world, "ui", "3d", args=("button", "world"),
                                      parent=group)
        # hierarchy: Group -> Canvas -> Button
        assert btn.parent is not group
        assert btn.parent.parent is group
        assert find_ui_canvas(btn).mode == "world"
        assert group.get_component(UICanvasComponent) is None

    def test_spawn_under_existing_canvas_parent(self):
        from core import factories
        from core.components.ui import UICanvasComponent
        world = World()
        first = factories.spawn_by_kind(world, "ui", "2d", args=("panel",))
        canvas = first.parent
        second = factories.spawn_by_kind(world, "ui", "2d", args=("button",),
                                         parent=canvas)
        assert second.parent is canvas
        n = sum(1 for e in world.entities
                if e.get_component(UICanvasComponent) is not None)
        assert n == 1

    def test_ensure_ui_canvas_noop_when_covered(self):
        from core import factories
        from core.components.ui import UICanvasComponent, find_ui_canvas
        world = World()
        parent = world.create_entity("P")
        parent.add_component(UICanvasComponent(mode="world"))
        child = world.create_entity("C")
        parent.add_child(child)
        assert factories.ensure_ui_canvas(world, child, ui_mode="screen") is None
        assert find_ui_canvas(child).mode == "world"


class TestOffsetUiDescendants:
    def test_offsets_only_descendants_with_t3d(self):
        from core import factories
        from core.components import Transform3D
        world = World()
        canvas = factories.ensure_ui_canvas(world, world.create_entity("W"))
        child = canvas.children[0]
        child.add_component(Transform3D(x=640, y=360, z=5))
        plain = world.create_entity("Plain")
        plain.add_component(Transform3D(x=1, y=1))
        canvas.add_child(plain)
        n = factories.offset_ui_descendants(canvas, -640.0, -360.0)
        assert n == 2
        assert child.get_component(Transform3D).x == pytest.approx(0.0)
        assert child.get_component(Transform3D).y == pytest.approx(0.0)
        assert child.get_component(Transform3D).z == pytest.approx(5.0)
        assert plain.get_component(Transform3D).x == pytest.approx(-639.0)


class TestScreenSpaceGizmo:
    """Screen-space gizmo for UI entities in the 3D editor viewport."""

    def _make_ui_entity(self, world, x=100.0, y=100.0):
        from core import factories
        from core.components import Transform3D
        from core.components.ui import UICanvasComponent
        e = world.create_entity("Btn")
        e.add_component(Transform3D(x=x, y=y))
        e.add_component(ButtonComponent(width=100, height=40))
        canvas = world.create_entity("Canvas")
        canvas.add_component(UICanvasComponent(mode="screen"))
        canvas.add_child(e)
        return e

    def test_translate_drag_moves_pixels(self):
        import pygame
        from editor.ui.gizmo import ScreenSpaceGizmo
        world = World()
        e = self._make_ui_entity(world)
        g = ScreenSpaceGizmo()
        g.set_targets([e])
        # anchor = pivot = (100, 100); sx=sy=1
        assert g.handle_event("MOUSEBUTTONDOWN", (140, 100), 1.0, 1.0) is True
        assert g.active_axis == ScreenSpaceGizmo.AXIS_X
        assert g.handle_event("MOUSEMOTION", (150, 100), 1.0, 1.0) is True
        t = e.get_component(__import__('core.components', fromlist=['Transform3D']).Transform3D)
        assert t.x == pytest.approx(110.0)
        assert t.y == pytest.approx(100.0)
        assert g.handle_event("MOUSEBUTTONUP", (150, 100), 1.0, 1.0) is True
        assert g.active_axis == ScreenSpaceGizmo.AXIS_NONE

    def test_render_draws_axes(self):
        import pygame
        from editor.ui.gizmo import ScreenSpaceGizmo
        world = World()
        e = self._make_ui_entity(world)
        g = ScreenSpaceGizmo()
        g.set_targets([e])
        surf = pygame.Surface((400, 300))
        surf.fill((0, 0, 0))
        g.render(surf, 1.0, 1.0)
        # axis line pixels near pivot (100,100) should be non-black
        assert surf.get_at((140, 100)) != (0, 0, 0)
        assert surf.get_at((100, 140)) != (0, 0, 0)

    def test_rotate_drag_changes_roll(self):
        import pygame
        from editor.ui.gizmo import ScreenSpaceGizmo
        world = World()
        e = self._make_ui_entity(world)
        g = ScreenSpaceGizmo()
        g.set_mode(ScreenSpaceGizmo.MODE_ROTATE)
        g.set_targets([e])
        # ring radius 60 around pivot (100,100): click at (160,100)
        assert g.handle_event("MOUSEBUTTONDOWN", (160, 100), 1.0, 1.0) is True
        # move to top of ring -> -90 degrees
        g.handle_event("MOUSEMOTION", (100, 40), 1.0, 1.0)
        from core.components import Transform3D
        t = e.get_component(Transform3D)
        assert abs(t.euler_angles.z - -90.0) < 1.0

    def test_scale_drag_scales_x_only(self):
        import pygame
        from editor.ui.gizmo import ScreenSpaceGizmo
        world = World()
        e = self._make_ui_entity(world)
        g = ScreenSpaceGizmo()
        g.set_mode(ScreenSpaceGizmo.MODE_SCALE)
        g.set_targets([e])
        # X handle at (cx+size, cy) = (160,100)
        assert g.handle_event("MOUSEBUTTONDOWN", (160, 100), 1.0, 1.0) is True
        g.handle_event("MOUSEMOTION", (170, 100), 1.0, 1.0)
        from core.components import Transform3D
        t = e.get_component(Transform3D)
        assert t.scale_x > 1.0
        assert t.scale_y == pytest.approx(1.0)


class TestUIRotationRendering:
    def test_rotated_button_renders_rotated(self):
        import pygame
        from core.systems.render_system import RenderSystem
        surf = pygame.Surface((400, 300))
        rs = RenderSystem(surf)
        rs.design_size = (400, 300)
        world = World()
        world.add_system(rs)
        e = world.create_entity("B")
        e.add_component(Transform(x=100, y=100, rotation=90))
        e.add_component(ButtonComponent(width=100, height=40))
        rs.render_ui(world.entities)
        # 90 deg about center (100, 100): pivot stays covered; far corner empty
        assert surf.get_at((100, 100)) == (100, 100, 100, 255)
        assert surf.get_at((140, 140)) == (0, 0, 0, 255)

    def test_unrotated_button_unchanged(self):
        import pygame
        from core.systems.render_system import RenderSystem
        surf = pygame.Surface((400, 300))
        rs = RenderSystem(surf)
        rs.design_size = (400, 300)
        world = World()
        world.add_system(rs)
        e = world.create_entity("B")
        e.add_component(Transform(x=100, y=100))
        e.add_component(ButtonComponent(width=100, height=40))
        rs.render_ui(world.entities)
        # Default pivot is center: button is centered on the transform position.
        assert surf.get_at((100, 100)) == (100, 100, 100, 255)


class TestUIQuadWireframe:
    def test_wireframe_matches_quad_bounds(self):
        from core.systems.render3d_system import _build_ui_quad_wireframe
        from core.math3d import Matrix4, Vector3
        # model: translate(10,20,5) * scale(2,1,1) maps unit quad to 2x1 rect
        model = Matrix4.translation(10, 20, 5) * Matrix4.scaling(2, 1, 1)
        rows = _build_ui_quad_wireframe(model)
        pts = [(r[0], r[1], r[2]) for r in rows[::2]]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        assert min(xs) == pytest.approx(9.0)   # -0.5*2 + 10
        assert max(xs) == pytest.approx(11.0)  # +0.5*2 + 10
        assert min(ys) == pytest.approx(19.5)
        assert max(ys) == pytest.approx(20.5)
        assert all(p[2] == pytest.approx(5.0) for p in pts)
