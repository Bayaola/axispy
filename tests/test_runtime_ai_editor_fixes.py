import os
import sys
import subprocess
import warnings
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestDebugOverlayUnits:
    def test_draw_converts_seconds_to_milliseconds(self):
        import pygame
        from core.ecs import World
        from core.debug_overlay import DebugOverlay

        if not pygame.get_init():
            pygame.init()
        if not pygame.font.get_init():
            pygame.font.init()

        DebugOverlay.reset()
        try:
            world = World()
            world._system_timings["PhysicsSystem"] = 0.0125  # 12.50 ms in seconds
            DebugOverlay.enabled = True
            DebugOverlay.show_fps = False
            DebugOverlay.show_entity_count = False
            DebugOverlay.show_system_timings = True

            DebugOverlay.update(0.016, world)
            assert DebugOverlay._system_timings["PhysicsSystem"] == pytest.approx(0.0125)

            rendered_texts = []
            dummy_surf = pygame.Surface((200, 20))

            class SpyFont:
                def render(self, text, aa, color):
                    rendered_texts.append(text)
                    return dummy_surf

            DebugOverlay._font = SpyFont()
            DebugOverlay.draw(pygame.Surface((320, 240)))

            assert any("PhysicsSystem: 12.50ms" in t for t in rendered_texts)
        finally:
            DebugOverlay.reset()
            DebugOverlay.enabled = False
            DebugOverlay.show_fps = True
            DebugOverlay.show_entity_count = True
            DebugOverlay.show_system_timings = True


class TestLoggerUtcTimestamp:
    def test_emit_uses_timezone_aware_utc_without_deprecation(self):
        from core import logger as engine_logger

        records = []

        def sink(rec):
            records.append(rec)

        engine_logger.add_sink(sink)
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", DeprecationWarning)
                engine_logger.emit(engine_logger.LogLevels.INFO, "test", "hello")
            assert not [w for w in caught if issubclass(w.category, DeprecationWarning)]
            assert len(records) == 1
            assert records[0].timestamp.endswith("Z")
        finally:
            engine_logger.remove_sink(sink)


class TestAIToolsSceneDiscovery:
    def test_list_scenes_discovers_scn_files(self, tmp_path):
        from core.ai.tools import ToolExecutor
        from core.ai.context_builder import ContextBuilder

        scenes_dir = tmp_path / "scenes"
        scenes_dir.mkdir()
        (scenes_dir / "main.scn").write_text("{}", encoding="utf-8")
        (scenes_dir / "legacy.scene").write_text("{}", encoding="utf-8")
        hidden_dir = tmp_path / ".axispy"
        hidden_dir.mkdir()
        (hidden_dir / "ignored.scn").write_text("{}", encoding="utf-8")
        prefabs_dir = tmp_path / "prefabs"
        prefabs_dir.mkdir()
        (prefabs_dir / "player.pfb").write_text("{}", encoding="utf-8")

        executor = ToolExecutor()
        executor.set_project_path(str(tmp_path))
        result = executor._tool_list_scenes()
        assert result == {"scenes": ["scenes/main.scn"]}

        cb = ContextBuilder()
        cb.set_project_path(str(tmp_path))
        structure = cb._scan_project_structure()
        assert "scenes/main.scn" in structure
        assert "prefabs/player.pfb" in structure
        assert "legacy.scene" not in structure


class TestEditorQuickWins:
    @pytest.fixture
    def qapp(self):
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication([])
        return app

    def test_console_dock_drains_all_player_lines_per_tick(self, qapp):
        from editor.ui.console_dock import ConsoleDock

        dock = ConsoleDock()
        try:
            code = (
                "import sys; "
                "[print(f'out_{i}') for i in range(25)]; "
                "print('err_0', file=sys.stderr)"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            dock.set_player_process(proc)
            proc.wait(timeout=5)
            dock._read_player_output()

            combined = "".join(e["text"] for e in dock._log_entries if e["source"] == "player")
            for i in range(25):
                assert f"out_{i}" in combined
            assert "[PLAYER ERROR] err_0" in combined
        finally:
            dock.cleanup()
            dock.close()

    def test_inspector_rename_updates_hierarchy_in_place_without_refresh(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        from PyQt6.QtWidgets import QMainWindow
        from core.scene import Scene
        from editor.ui.hierarchy import HierarchyDock
        from editor.ui.inspector import InspectorDock

        win = QMainWindow()
        try:
            scene = Scene()
            e1 = scene.world.create_entity("Player")
            scene.world.create_entity("Enemy")

            win.hierarchy_dock = HierarchyDock(scene, win)
            win.inspector_dock = InspectorDock(win)
            win.hierarchy_dock.refresh = MagicMock(wraps=win.hierarchy_dock.refresh)

            win.inspector_dock.set_entities([e1])
            win.inspector_dock.name_edit.setText("Hero")

            # Model updates immediately while tree sync is debounced
            assert e1.name == "Hero"
            assert win.inspector_dock._rename_sync_timer.isActive() is True
            assert win.hierarchy_dock.refresh.call_count == 0

            # Flushing updates the single QTreeWidgetItem without full tree rebuild
            win.inspector_dock._flush_hierarchy_rename()
            assert win.inspector_dock._rename_sync_timer.isActive() is False
            assert win.hierarchy_dock.refresh.call_count == 0
            assert win.hierarchy_dock._item_map[e1.id].text(0) == "Hero"
        finally:
            win.close()

    def test_viewport_dirty_flag_skips_idle_frames_and_repaints_on_edits(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        from PyQt6.QtWidgets import QMainWindow
        from core.scene import Scene
        from core.components import Transform
        from editor.ui.viewport import PygameViewport
        from editor.ui.inspector import InspectorDock

        win = QMainWindow()
        scene = Scene()
        ent = scene.world.create_entity("Obj")
        ent.add_component(Transform(x=10.0, y=20.0))

        vp = PygameViewport(scene, win)
        vp.timer.stop()
        win.viewport = vp
        inspector = InspectorDock(win)
        win.inspector_dock = inspector

        render_calls = 0
        orig_render = vp.render_system.update

        def spy_render(*args, **kwargs):
            nonlocal render_calls
            render_calls += 1
            return orig_render(*args, **kwargs)

        monkeypatch.setattr(vp.render_system, "update", spy_render)

        try:
            # First frame renders once, subsequent idle updates skip work
            vp.update_frame()
            assert render_calls == 1
            for _ in range(5):
                vp.update_frame()
            assert render_calls == 1

            # Zoom/camera changes mark dirty and render once
            vp.apply_zoom(1.2)
            vp.update_frame()
            vp.update_frame()
            assert render_calls == 2

            # Inspector spinbox value change marks viewport dirty
            inspector.set_entities([ent])
            from PyQt6.QtWidgets import QDoubleSpinBox
            spins = inspector.container_widget.findChildren(QDoubleSpinBox)
            assert spins
            spins[0].setValue(55.0)
            vp.update_frame()
            vp.update_frame()
            assert render_calls == 3
        finally:
            vp.timer.stop()
            vp.close()
            win.close()

    def test_pie_attaches_runtime_systems_and_bridges_input(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        import pygame
        from PyQt6.QtCore import Qt, QEvent, QPointF
        from PyQt6.QtGui import QKeyEvent, QMouseEvent
        from core.scene import Scene
        from core.components import Transform
        from core.systems.physics_system import PhysicsSystem
        from core.systems.script_system import ScriptSystem
        from core.systems.audio_system import AudioSystem
        from core.systems.network_system import NetworkSystem
        from core.systems.steering_system import SteeringSystem
        from core.systems.timer_system import TimerSystem
        from core.systems.event_dispatch_system import EventDispatchSystem
        from core.systems import AnimationSystem, ParticleSystem, RenderSystem, LightingSystem
        from core.systems.ui_system import UISystem
        from core.input import Input
        from core.input_map import InputMap
        from editor.ui.viewport import PygameViewport

        Input.clear_provider()
        InputMap.clear()
        scene = Scene()
        ent = scene.world.create_entity("Actor")
        ent.add_component(Transform(x=0.0, y=0.0))

        vp = PygameViewport(scene, project_config={"input_actions": {"jump": [pygame.K_SPACE]}})
        vp.timer.stop()
        try:
            vp.start_simulation()
            assert vp.simulating is True
            sys_types = {type(s) for s in vp.scene.world.systems}
            for expected in (
                PhysicsSystem,
                ScriptSystem,
                AudioSystem,
                NetworkSystem,
                SteeringSystem,
                TimerSystem,
                EventDispatchSystem,
                AnimationSystem,
                ParticleSystem,
                UISystem,
                RenderSystem,
                LightingSystem,
            ):
                assert expected in sys_types

            press = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space.value, Qt.KeyboardModifier.NoModifier, " ")
            vp.keyPressEvent(press)
            mouse_down = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(40.0, 50.0),
                QPointF(40.0, 50.0),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            vp.mousePressEvent(mouse_down)

            vp.update_frame()
            assert Input.get_key(pygame.K_SPACE) is True
            assert Input.get_mouse_button(0) is True
            assert Input.get_mouse_position() == (40.0, 50.0)
            assert InputMap.is_pressed("jump") is True

            vp.stop_simulation()
            assert vp.simulating is False
            assert Input._provider is None
        finally:
            if vp.simulating:
                vp.stop_simulation()
            Input.clear_provider()
            InputMap.clear()
            vp.timer.stop()
            vp.close()


class TestAIApiReferenceAccuracy:
    def test_api_index_and_prompt_match_actual_engine_api(self):
        from core.ai.api_index import get_engine_api_reference
        from core.ai.chat_manager import _SYSTEM_PROMPT

        ref = get_engine_api_reference()

        # Broken/hallucinated APIs must not be recommended
        for forbidden in (
            "def on_fixed_update",
            "def on_trigger_enter",
            "def on_trigger_exit",
            "sound_path=",
            "tile_width=16",
            "get_cell(",
            "set_cell(",
            "world_to_tile(",
            "tile_to_world(",
            "emits 'pressed'",
            "list_slots(",
            "net_id='1234'",
            "is_local_player=",
            ".scene'",
            'Input.get_key("space")',
            "Input.get_key('right')",
            "from core.tween import Easing",
        ):
            assert forbidden not in ref

        # Real engine APIs must be documented
        for required in (
            "file_path=",
            "TileLayer",
            "Tileset",
            "on_click()",
            "pygame.K_SPACE",
            "Input.get_axis('Horizontal')",
            "InputMap.is_just_pressed",
            "SaveManager.save(",
            "scenes/level2.scn",
            "prefabs/enemy.pfb",
            "overlap_box(Vector2(",
            "network_id='1234'",
            "yield Wait(1.0)",
            "ease_in_out_quad",
        ):
            assert required in ref

        assert 'Input.get_key("space")' not in _SYSTEM_PROMPT
        assert "Do NOT use import statements" not in _SYSTEM_PROMPT
        assert "pygame.K_SPACE" in _SYSTEM_PROMPT
