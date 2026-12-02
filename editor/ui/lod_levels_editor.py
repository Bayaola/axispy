"""Structured editor for LODGroupComponent.levels in the Inspector."""
from __future__ import annotations

import copy
import math

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.components.lod import LODGroupComponent, LODLevel
from editor.undo_manager import PropertyChangeCommand


class _TriStateCombo(QComboBox):
    """Combo mapping inherit/true/false to None/True/False."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.addItem("Inherit", None)
        self.addItem("On", True)
        self.addItem("Off", False)

    def value(self):
        return self.itemData(self.currentIndex())

    def set_value(self, v):
        idx = {None: 0, True: 1, False: 2}.get(v, 0)
        self.setCurrentIndex(idx)


class LODLevelsEditor(QWidget):
    """List + detail form for editing LOD levels on one or more components."""

    def __init__(self, components, owner_widget=None, parent=None):
        super().__init__(parent)
        self.components = list(components) if isinstance(components, list) else [components]
        self.owner = owner_widget
        self._loading = False
        self._selected = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        top = QHBoxLayout()
        self.list_widget = QListWidget()
        self.list_widget.setMaximumHeight(140)
        self.list_widget.currentRowChanged.connect(self._on_select)
        top.addWidget(self.list_widget, 1)

        btn_col = QVBoxLayout()
        for label, fn in (
            ("Add", self._add_level),
            ("Remove", self._remove_level),
            ("Up", lambda: self._move(-1)),
            ("Down", lambda: self._move(1)),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(fn)
            btn_col.addWidget(btn)
        btn_col.addStretch()
        top.addLayout(btn_col)
        layout.addLayout(top)

        self.form = QFormLayout()
        self.inf_chk = QCheckBox("Infinite")
        self.dist_spin = QDoubleSpinBox()
        self.dist_spin.setRange(0.0, 1.0e7)
        self.dist_spin.setDecimals(2)
        dist_row = QWidget()
        dr = QHBoxLayout(dist_row)
        dr.setContentsMargins(0, 0, 0, 0)
        dr.addWidget(self.dist_spin)
        dr.addWidget(self.inf_chk)
        self.form.addRow("Max Distance", dist_row)

        self.visible_chk = QCheckBox()
        self.visible_chk.setChecked(True)
        self.form.addRow("Visible", self.visible_chk)
        self.impostor_chk = QCheckBox()
        self.form.addRow("Impostor Billboard", self.impostor_chk)

        self.mesh_edit = QLineEdit()
        self.mesh_edit.setPlaceholderText("3D mesh path (empty = base)")
        self.form.addRow("Mesh Path", self.mesh_edit)
        self.tex_edit = QLineEdit()
        self.tex_edit.setPlaceholderText("Texture path (empty = base)")
        self.form.addRow("Texture Path", self.tex_edit)
        self.img_edit = QLineEdit()
        self.img_edit.setPlaceholderText("2D image path (empty = base)")
        self.form.addRow("Image Path", self.img_edit)
        self.color_edit = QLineEdit()
        self.color_edit.setPlaceholderText("r,g,b[,a] 0-255 (empty = base)")
        self.form.addRow("Color", self.color_edit)

        self.cast_combo = _TriStateCombo()
        self.recv_combo = _TriStateCombo()
        self.ds_combo = _TriStateCombo()
        self.anim_combo = _TriStateCombo()
        self.form.addRow("Cast Shadows", self.cast_combo)
        self.form.addRow("Receive Shadows", self.recv_combo)
        self.form.addRow("Double Sided", self.ds_combo)
        self.form.addRow("Animation Enabled", self.anim_combo)

        self.width_spin = QDoubleSpinBox()
        self.height_spin = QDoubleSpinBox()
        for spin in (self.width_spin, self.height_spin):
            spin.setRange(-1.0, 1.0e6)
            spin.setDecimals(2)
            spin.setSpecialValueText("inherit")
        self.form.addRow("Width Override", self.width_spin)
        self.form.addRow("Height Override", self.height_spin)

        layout.addLayout(self.form)
        note = QLabel("Levels apply near → far; empty fields inherit the base renderer.")
        note.setWordWrap(True)
        layout.addWidget(note)

        self._connect_signals()
        self.refresh()

    # -- data helpers -------------------------------------------------------

    def _first(self):
        return self.components[0] if self.components else None

    def _levels(self):
        comp = self._first()
        return list(getattr(comp, "levels", None) or []) if comp is not None else []

    def _apply(self):
        """Write the edited levels to every component and push an undo command."""
        comp = self._first()
        if comp is None:
            return
        new_levels = copy.deepcopy(self._levels_source)
        old_levels = [copy.deepcopy(getattr(c, "levels", [])) for c in self.components]
        for c in self.components:
            c.levels = copy.deepcopy(new_levels)
            c._current_level = -1
        win = self.window()
        undo = getattr(self.owner, "undo_manager", None) or getattr(win, "undo_manager", None)
        if undo is not None:
            undo.push(PropertyChangeCommand(
                [c.entity for c in self.components if getattr(c, "entity", None) is not None],
                LODGroupComponent, "levels", old_levels, copy.deepcopy(new_levels),
            ))
        self.refresh()
        vp = getattr(win, "viewport", None)
        if vp is not None and hasattr(vp, "mark_dirty"):
            vp.mark_dirty()

    def _sync_source(self):
        self._levels_source = copy.deepcopy(self._levels())

    # -- UI plumbing --------------------------------------------------------

    def _connect_signals(self):
        widgets = [
            self.dist_spin, self.inf_chk, self.visible_chk, self.impostor_chk,
            self.mesh_edit, self.tex_edit, self.img_edit, self.color_edit,
            self.cast_combo, self.recv_combo, self.ds_combo, self.anim_combo,
            self.width_spin, self.height_spin,
        ]
        for w in widgets:
            if isinstance(w, QLineEdit):
                w.textChanged.connect(self._on_field_changed)
            elif isinstance(w, QCheckBox):
                w.toggled.connect(self._on_field_changed)
            elif isinstance(w, QComboBox):
                w.currentIndexChanged.connect(self._on_field_changed)
            else:
                w.valueChanged.connect(self._on_field_changed)

    def refresh(self):
        self._loading = True
        try:
            self._sync_source()
            self.list_widget.clear()
            for i, lvl in enumerate(self._levels_source):
                md = lvl.max_distance
                md_s = "inf" if math.isinf(md) else f"{md:g}"
                flags = []
                if not lvl.visible:
                    flags.append("hidden")
                if lvl.impostor:
                    flags.append("impostor")
                if lvl.mesh_path:
                    flags.append("mesh")
                if lvl.texture_path:
                    flags.append("tex")
                if lvl.image_path:
                    flags.append("img")
                suffix = f" ({', '.join(flags)})" if flags else ""
                self.list_widget.addItem(QListWidgetItem(f"{i}: ≤{md_s}{suffix}"))
            if self._levels_source:
                self._selected = max(0, min(self._selected, len(self._levels_source) - 1))
                self.list_widget.setCurrentRow(self._selected)
            else:
                self._selected = -1
                self._clear_form()
        finally:
            self._loading = False

    def _clear_form(self):
        self.dist_spin.setValue(0.0)
        self.inf_chk.setChecked(True)
        self.visible_chk.setChecked(True)
        self.impostor_chk.setChecked(False)
        for w in (self.mesh_edit, self.tex_edit, self.img_edit, self.color_edit):
            w.clear()
        for c in (self.cast_combo, self.recv_combo, self.ds_combo, self.anim_combo):
            c.set_value(None)
        self.width_spin.setValue(-1.0)
        self.height_spin.setValue(-1.0)

    def _on_select(self, row):
        if self._loading:
            return
        self._selected = row
        self._load_form()

    def _load_form(self):
        self._loading = True
        try:
            levels = self._levels_source
            if not levels or self._selected < 0 or self._selected >= len(levels):
                self._clear_form()
                return
            lvl = levels[self._selected]
            md = lvl.max_distance
            if math.isinf(md):
                self.inf_chk.setChecked(True)
                self.dist_spin.setValue(0.0)
            else:
                self.inf_chk.setChecked(False)
                self.dist_spin.setValue(float(md))
            self.visible_chk.setChecked(bool(lvl.visible))
            self.impostor_chk.setChecked(bool(lvl.impostor))
            self.mesh_edit.setText(lvl.mesh_path or "")
            self.tex_edit.setText(lvl.texture_path or "")
            self.img_edit.setText(lvl.image_path or "")
            self.color_edit.setText(",".join(str(int(c)) for c in lvl.color) if lvl.color else "")
            self.cast_combo.set_value(lvl.cast_shadows)
            self.recv_combo.set_value(lvl.receive_shadows)
            self.ds_combo.set_value(lvl.double_sided)
            self.anim_combo.set_value(lvl.animation_enabled)
            self.width_spin.setValue(float(lvl.width) if lvl.width is not None else -1.0)
            self.height_spin.setValue(float(lvl.height) if lvl.height is not None else -1.0)
        finally:
            self._loading = False

    def _read_color(self):
        text = self.color_edit.text().strip()
        if not text:
            return None
        try:
            parts = [float(p.strip()) for p in text.split(",") if p.strip()]
        except ValueError:
            return None
        if len(parts) < 3:
            return None
        vals = [int(max(0.0, min(255.0, p))) for p in parts[:4]]
        while len(vals) < 3:
            vals.append(255)
        return tuple(vals)

    def _on_field_changed(self, *_args):
        if self._loading:
            return
        levels = self._levels_source
        if not levels or self._selected < 0 or self._selected >= len(levels):
            return
        lvl = levels[self._selected]
        lvl.max_distance = math.inf if self.inf_chk.isChecked() else float(self.dist_spin.value())
        lvl.visible = self.visible_chk.isChecked()
        lvl.impostor = self.impostor_chk.isChecked()
        lvl.mesh_path = self.mesh_edit.text().strip() or None
        lvl.texture_path = self.tex_edit.text().strip() or None
        lvl.image_path = self.img_edit.text().strip() or None
        lvl.color = self._read_color()
        lvl.cast_shadows = self.cast_combo.value()
        lvl.receive_shadows = self.recv_combo.value()
        lvl.double_sided = self.ds_combo.value()
        lvl.animation_enabled = self.anim_combo.value()
        w = float(self.width_spin.value())
        h = float(self.height_spin.value())
        lvl.width = None if w < 0 else w
        lvl.height = None if h < 0 else h
        self._apply()

    # -- list operations ----------------------------------------------------

    def _add_level(self):
        self._levels_source.append(LODLevel(max_distance=math.inf))
        self._selected = len(self._levels_source) - 1
        self._apply()
        self.list_widget.setCurrentRow(self._selected)

    def _remove_level(self):
        levels = self._levels_source
        if not levels or self._selected < 0 or self._selected >= len(levels):
            return
        del levels[self._selected]
        self._selected = min(self._selected, len(levels) - 1)
        self._apply()

    def _move(self, delta):
        levels = self._levels_source
        i = self._selected
        j = i + delta
        if i < 0 or j < 0 or j >= len(levels):
            return
        levels[i], levels[j] = levels[j], levels[i]
        self._selected = j
        self._apply()
