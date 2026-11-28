import os
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMainWindow, QCheckBox, QPushButton

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.ecs import World
from core.components import Rigidbody2D, PointLight2D
from editor.undo_manager import UndoManager
from editor.ui.component_editor import (
    BoolField,
    ColorField,
    ComboField,
    ComponentEditor,
    FloatField,
    IntField,
    TextField,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _UndoMainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.undo_manager = UndoManager()


class TestComponentEditor:
    def test_builds_all_field_types_with_undo_and_multi_select(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))

        world = World()
        e1 = world.create_entity("A")
        e2 = world.create_entity("B")
        rb1 = e1.add_component(Rigidbody2D(mass=2.0, body_type=Rigidbody2D.BODY_TYPE_DYNAMIC, use_gravity=True))
        rb2 = e2.add_component(Rigidbody2D(mass=5.0, body_type=Rigidbody2D.BODY_TYPE_DYNAMIC, use_gravity=False))
        rb1.tag_label = "alpha"
        rb2.tag_label = "alpha"
        rb1.ports = 8000
        rb2.ports = 8000

        win = _UndoMainWindow()
        changes = []
        editor = ComponentEditor(
            [rb1, rb2],
            Rigidbody2D,
            owner_widget=win,
            on_change=lambda: changes.append(True),
        )
        win.setCentralWidget(editor.group)

        mass_spin = editor.add_field(FloatField("mass", "Mass", 0.1, 100.0, 0.5))
        port_spin = editor.add_field(IntField("ports", "Ports", 1, 65535))
        grav_chk = editor.add_field(BoolField("use_gravity", "Use Gravity"))
        txt_edit = editor.add_field(TextField("tag_label", "Tag"))
        combo = editor.add_field(ComboField("body_type", "Body Type", [
            ("Dynamic", Rigidbody2D.BODY_TYPE_DYNAMIC),
            ("Kinematic", Rigidbody2D.BODY_TYPE_KINEMATIC),
            ("Static", Rigidbody2D.BODY_TYPE_STATIC),
        ]))

        # Mixed values highlight / tristate
        assert "#4d4d33" in mass_spin.styleSheet()
        assert grav_chk.isTristate() is True
        assert grav_chk.checkState() == Qt.CheckState.PartiallyChecked

        # Float spin: focus + edit + commit pushes undo
        mass_spin.focused.emit()
        mass_spin.setValue(9.5)
        mass_spin.editingFinished.emit()
        assert rb1.mass == pytest.approx(9.5)
        assert rb2.mass == pytest.approx(9.5)
        assert len(win.undo_manager.undo_stack) >= 1

        # Int spin: edit + commit
        port_spin.focused.emit()
        port_spin.setValue(9090)
        port_spin.editingFinished.emit()
        assert rb1.ports == 9090 and rb2.ports == 9090

        # Text field
        txt_edit.focused.emit()
        txt_edit.setText("beta")
        txt_edit.editingFinished.emit()
        assert rb1.tag_label == "beta" and rb2.tag_label == "beta"

        # Combo field
        combo.setCurrentIndex(2)
        assert rb1.body_type == Rigidbody2D.BODY_TYPE_STATIC

        # Checkbox resolves tristate & records undo
        grav_chk.setCheckState(Qt.CheckState.Checked)
        assert rb1.use_gravity is True and rb2.use_gravity is True
        assert grav_chk.isTristate() is False

        assert len(changes) >= 4
        win.undo_manager.undo()
        assert rb1.use_gravity is True and rb2.use_gravity is False
        win.undo_manager.undo()
        assert rb1.body_type == Rigidbody2D.BODY_TYPE_DYNAMIC
        win.close()

    def test_inspector_uses_declarative_editors_for_components(self, qapp, tmp_path, monkeypatch):
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        from editor.ui.inspector import InspectorDock

        world = World()
        ent = world.create_entity("Lit")
        ent.add_component(Rigidbody2D())
        ent.add_component(PointLight2D(radius=120.0, intensity=1.5))

        win = _UndoMainWindow()
        inspector = InspectorDock(win)
        inspector.set_entities([ent])

        checkboxes = inspector.container_widget.findChildren(QCheckBox)
        buttons = inspector.container_widget.findChildren(QPushButton)
        assert len(checkboxes) >= 2
        assert len(buttons) >= 1
        win.close()
