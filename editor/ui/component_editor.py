"""Declarative schema-driven component editor widgets for the AxisPy Inspector."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from editor.undo_manager import PropertyChangeCommand

_MIXED_STYLE = "background-color: #4d4d33; color: #ffff99;"


class UndoableDoubleSpinBox(QDoubleSpinBox):
    focused = pyqtSignal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def focusInEvent(self, event):
        self.focused.emit()
        super().focusInEvent(event)

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clearFocus()


class UndoableLineEdit(QLineEdit):
    focused = pyqtSignal()

    def focusInEvent(self, event):
        self.focused.emit()
        super().focusInEvent(event)


class NoScrollSpinBox(QSpinBox):
    """QSpinBox that ignores wheel events when not focused."""

    focused = pyqtSignal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def focusInEvent(self, event):
        self.focused.emit()
        super().focusInEvent(event)

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clearFocus()


class NoScrollComboBox(QComboBox):
    """QComboBox that ignores wheel events when not focused."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)


@dataclass(frozen=True)
class FieldSpec:
    """Base descriptor for a component property editor row."""

    attr: str
    label: str


@dataclass(frozen=True)
class FloatField(FieldSpec):
    min_val: float = -100000.0
    max_val: float = 100000.0
    step: float = 1.0
    decimals: int | None = None
    tolerance: float = 1e-4
    as_int: bool = False


@dataclass(frozen=True)
class IntField(FieldSpec):
    min_val: int = -100000
    max_val: int = 100000
    step: int = 1
    special_value_text: str = ""


@dataclass(frozen=True)
class BoolField(FieldSpec):
    pass


@dataclass(frozen=True)
class TextField(FieldSpec):
    placeholder: str = ""


@dataclass(frozen=True)
class ComboField(FieldSpec):
    options: tuple[Any, ...] | list[Any] = ()


@dataclass(frozen=True)
class ColorField(FieldSpec):
    pass


class ComponentEditor:
    """Builds multi-select, undo-aware QFormLayout widgets from FieldSpec lists."""

    def __init__(
        self,
        components,
        component_type: type | None = None,
        owner_widget: QWidget | None = None,
        on_change: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ):
        self.components = list(components) if isinstance(components, (list, tuple)) else [components]
        self.component_type = component_type or (type(self.components[0]) if self.components else object)
        self.owner_widget = owner_widget
        self.on_change = on_change
        self.group = QWidget(parent)
        self.form = QFormLayout(self.group)

    def _push_undo(self, attr: str, old_values: list[Any], new_value: Any, widget: QWidget | None = None) -> None:
        ref = self.owner_widget or widget or self.group
        mw = ref.window() if ref is not None else None
        if mw is not None and hasattr(mw, "undo_manager"):
            entities = [getattr(c, "entity", None) for c in self.components]
            if all(e is not None for e in entities):
                cmd = PropertyChangeCommand(entities, self.component_type, attr, old_values, new_value)
                mw.undo_manager.push(cmd)

    def _notify_changed(self) -> None:
        if callable(self.on_change):
            self.on_change()

    def apply_value(
        self,
        attr: str,
        value: Any,
        old_values: list[Any] | None = None,
        record_undo: bool = True,
        widget: QWidget | None = None,
    ) -> None:
        if old_values is None:
            old_values = [getattr(c, attr) for c in self.components]
        for c in self.components:
            setattr(c, attr, value)
        if record_undo:
            self._push_undo(attr, old_values, value, widget=widget)
        self._notify_changed()

    def create_float_spin(
        self,
        attr: str,
        min_val: float = -100000.0,
        max_val: float = 100000.0,
        step: float = 1.0,
        decimals: int | None = None,
        tolerance: float = 1e-4,
        as_int: bool = False,
    ) -> UndoableDoubleSpinBox:
        values = [float(getattr(c, attr)) for c in self.components]
        first = values[0]
        mixed = any(abs(v - first) > tolerance for v in values)

        spin = UndoableDoubleSpinBox()
        spin.setRange(min_val, max_val)
        spin.setSingleStep(step)
        if decimals is not None:
            spin.setDecimals(int(decimals))
        spin.setValue(int(first) if as_int else first)
        if mixed:
            spin.setStyleSheet(_MIXED_STYLE)

        old_values: list[Any] = []

        def _capture_old():
            nonlocal old_values
            if not old_values:
                old_values = [getattr(c, attr) for c in self.components]

        def on_focus():
            nonlocal old_values
            old_values = [getattr(c, attr) for c in self.components]

        def on_val_change(val):
            _capture_old()
            spin.setStyleSheet("")
            target_val = int(val) if as_int else val
            for c in self.components:
                setattr(c, attr, target_val)
            self._notify_changed()

        def on_commit():
            nonlocal old_values
            if not old_values:
                return
            val = int(spin.value()) if as_int else spin.value()
            if any(v != val for v in old_values):
                self._push_undo(attr, old_values, val, widget=spin)
            old_values = []

        spin.focused.connect(on_focus)
        spin.valueChanged.connect(on_val_change)
        spin.editingFinished.connect(on_commit)
        return spin

    def create_int_spin(
        self,
        attr: str,
        min_val: int = -100000,
        max_val: int = 100000,
        step: int = 1,
        special_value_text: str = "",
    ) -> NoScrollSpinBox:
        values = [int(getattr(c, attr)) for c in self.components]
        first = values[0]
        mixed = any(v != first for v in values)

        spin = NoScrollSpinBox()
        spin.setRange(int(min_val), int(max_val))
        spin.setSingleStep(int(step))
        if special_value_text:
            spin.setSpecialValueText(special_value_text)
        spin.setValue(first)
        if mixed:
            spin.setStyleSheet(_MIXED_STYLE)

        old_values: list[int] = []

        def on_focus():
            nonlocal old_values
            old_values = [int(getattr(c, attr)) for c in self.components]

        def on_val_change(val):
            nonlocal old_values
            if not old_values:
                old_values = [int(getattr(c, attr)) for c in self.components]
            spin.setStyleSheet("")
            int_val = int(val)
            for c in self.components:
                setattr(c, attr, int_val)
            self._notify_changed()

        def on_commit():
            nonlocal old_values
            if not old_values:
                return
            val = int(spin.value())
            if any(v != val for v in old_values):
                self._push_undo(attr, old_values, val, widget=spin)
            old_values = []

        spin.focused.connect(on_focus)
        spin.valueChanged.connect(on_val_change)
        spin.editingFinished.connect(on_commit)
        return spin

    def create_check(self, attr: str) -> QCheckBox:
        values = [bool(getattr(c, attr)) for c in self.components]
        first = values[0]
        mixed = any(v != first for v in values)

        chk = QCheckBox()
        if mixed:
            chk.setTristate(True)
            chk.setCheckState(Qt.CheckState.PartiallyChecked)
        else:
            chk.setChecked(first)

        def on_change(state):
            is_checked = state == Qt.CheckState.Checked.value or state == 2
            chk.setTristate(False)
            self.apply_value(attr, is_checked, widget=chk)

        chk.stateChanged.connect(on_change)
        return chk

    def create_text(self, attr: str, placeholder: str = "") -> UndoableLineEdit:
        values = [str(getattr(c, attr)) for c in self.components]
        first = values[0]
        mixed = any(v != first for v in values)

        edit = UndoableLineEdit()
        edit.setText(first)
        if placeholder:
            edit.setPlaceholderText(placeholder)
        if mixed:
            edit.setStyleSheet(_MIXED_STYLE)

        old_values: list[str] = []

        def on_focus():
            nonlocal old_values
            old_values = [str(getattr(c, attr)) for c in self.components]

        def on_edit_finished():
            nonlocal old_values
            edit.setStyleSheet("")
            new_val = edit.text()
            prev = old_values if old_values else [str(getattr(c, attr)) for c in self.components]
            if any(v != new_val for v in prev):
                self.apply_value(attr, new_val, old_values=prev, widget=edit)
            else:
                for c in self.components:
                    setattr(c, attr, new_val)
            old_values = []

        edit.focused.connect(on_focus)
        edit.editingFinished.connect(on_edit_finished)
        return edit

    def create_combo(self, attr: str, options: Sequence[Any]) -> NoScrollComboBox:
        values = [getattr(c, attr) for c in self.components]
        first = values[0]
        mixed = any(v != first for v in values)

        combo = NoScrollComboBox()
        uses_pair_data = bool(options) and isinstance(options[0], (tuple, list))
        if uses_pair_data:
            for item_label, item_val in options:
                combo.addItem(str(item_label), item_val)
            idx = combo.findData(first)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        else:
            combo.addItems([str(o) for o in options])
            if first in options or str(first) in [str(o) for o in options]:
                combo.setCurrentText(str(first))

        if mixed:
            combo.setStyleSheet(_MIXED_STYLE)

        def on_changed(_index):
            combo.setStyleSheet("")
            new_val = combo.currentData() if uses_pair_data else combo.currentText()
            self.apply_value(attr, new_val, widget=combo)

        combo.currentIndexChanged.connect(on_changed)
        return combo

    def create_color_edit(self, attr: str) -> QPushButton:
        values = [getattr(c, attr) for c in self.components]
        first = values[0]

        def to_qcolor(c) -> QColor:
            if len(c) >= 3:
                return QColor(int(c[0]), int(c[1]), int(c[2]), int(c[3]) if len(c) > 3 else 255)
            return QColor(255, 255, 255)

        btn = QPushButton()
        btn.setFlat(True)
        btn.setAutoFillBackground(True)

        def update_btn_style(color_tuple):
            c = to_qcolor(color_tuple)
            luminance = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
            text_color = "black" if luminance > 0.5 else "white"
            btn.setStyleSheet(
                f"background-color: {c.name()}; border: 1px solid #555; color: {text_color};"
            )
            btn.setText(c.name())

        update_btn_style(first)

        def on_click():
            initial = to_qcolor(getattr(self.components[0], attr))
            color = QColorDialog.getColor(
                initial,
                self.owner_widget or self.group,
                "Select Color",
                QColorDialog.ColorDialogOption.ShowAlphaChannel,
            )
            if color.isValid():
                new_val = (color.red(), color.green(), color.blue(), color.alpha())
                self.apply_value(attr, new_val, widget=btn)
                update_btn_style(new_val)

        btn.clicked.connect(on_click)
        return btn

    def create_widget(self, field: FieldSpec) -> QWidget:
        if isinstance(field, FloatField):
            return self.create_float_spin(
                field.attr,
                field.min_val,
                field.max_val,
                field.step,
                decimals=field.decimals,
                tolerance=field.tolerance,
                as_int=field.as_int,
            )
        if isinstance(field, IntField):
            return self.create_int_spin(
                field.attr,
                field.min_val,
                field.max_val,
                field.step,
                special_value_text=field.special_value_text,
            )
        if isinstance(field, BoolField):
            return self.create_check(field.attr)
        if isinstance(field, TextField):
            return self.create_text(field.attr, placeholder=field.placeholder)
        if isinstance(field, ComboField):
            return self.create_combo(field.attr, field.options)
        if isinstance(field, ColorField):
            return self.create_color_edit(field.attr)
        raise TypeError(f"Unsupported FieldSpec type: {type(field)!r}")

    def add_field(self, field: FieldSpec) -> QWidget:
        widget = self.create_widget(field)
        self.form.addRow(field.label, widget)
        return widget

    def build(self, fields: Sequence[FieldSpec]) -> QWidget:
        for field in fields:
            self.add_field(field)
        return self.group
