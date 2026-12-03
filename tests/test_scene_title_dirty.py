import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
from PyQt6.QtCore import Qt


def _app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_ctrl_s_saves_scene_and_title_shows_state(tmp_path):
    from editor.ui.main_window import MainWindow
    from editor.undo_manager import CreateEntitiesCommand
    from core.components import Transform

    app = _app()
    win = MainWindow()
    win.show()
    win.activateWindow()
    app.processEvents()

    win.project_path = str(tmp_path)
    scene_path = str(tmp_path / "ctrls_scene.scn")
    win.current_scene_path = scene_path

    # Saved state: clean title, no asterisk
    assert win.save_scene()
    assert os.path.exists(scene_path)
    assert not win._scene_dirty
    assert "*" not in win.windowTitle()
    assert "ctrls_scene" in win.windowTitle()

    # Undo-tracked modification -> dirty
    e = win.scene.world.create_entity("CtrlSTestEntity")
    e.add_component(Transform(x=1, y=2))
    win.undo_manager.push(CreateEntitiesCommand(win.scene.world, [e]))
    app.processEvents()

    assert win._scene_dirty
    assert "*" in win.windowTitle()

    # Sentinel-corrupt the file; Ctrl+S must rewrite it with the entity
    with open(scene_path, "w") as f:
        f.write('{"sentinel": true}')

    win.viewport.setFocus()
    QTest.keyClick(win.viewport, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()

    with open(scene_path, "r") as f:
        content = f.read()

    assert "CtrlSTestEntity" in content, "Ctrl+S did not save the scene"
    assert not win._scene_dirty
    assert "*" not in win.windowTitle()
    win.close()
