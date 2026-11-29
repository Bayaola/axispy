"""Shared 2D/3D dimension picker dialog used by project and scene creation flows."""
from __future__ import annotations

import os

from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)


def choose_dimension(parent: QWidget | None, title: str = "Dimension", default: str = "2d") -> str | None:
    """Ask the user to pick a scene/project dimension.

    Returns ``"2d"``, ``"3d"``, or ``None`` if cancelled.
    """
    default = "3d" if str(default).lower() == "3d" else "2d"
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Choose the dimension for this project/scene:"))

    row = QHBoxLayout()
    radio_2d = QRadioButton("2D")
    radio_3d = QRadioButton("3D")
    radio_2d.setChecked(default == "2d")
    radio_3d.setChecked(default == "3d")
    row.addWidget(radio_2d)
    row.addWidget(radio_3d)
    row.addStretch(1)
    layout.addLayout(row)

    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return "3d" if radio_3d.isChecked() else "2d"


def _examples_dir() -> str:
    # editor/ui/dimension_dialog.py -> repo root -> examples/
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_root, "examples")


def available_templates() -> list[tuple[str, str]]:
    """Return (label, template_dir_name) pairs for existing 3D example projects."""
    templates = []
    examples = _examples_dir()
    for label, dirname in (
        ("3D - Spinning Cube", "spinning_cube_3d"),
        ("3D - Physics Demo", "physics_3d_demo"),
    ):
        path = os.path.join(examples, dirname)
        if os.path.isdir(path):
            templates.append((label, dirname))
    return templates


def choose_project_options(parent: QWidget | None, title: str = "New Project",
                           default: str = "2d") -> dict | None:
    """Ask for project dimension and (for 3D) an optional starter template.

    Returns ``{"dimension": "2d"|"3d", "template": str|None}`` or ``None``.
    """
    default = "3d" if str(default).lower() == "3d" else "2d"
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Choose the project dimension:"))

    row = QHBoxLayout()
    radio_2d = QRadioButton("2D")
    radio_3d = QRadioButton("3D")
    radio_2d.setChecked(default == "2d")
    radio_3d.setChecked(default == "3d")
    row.addWidget(radio_2d)
    row.addWidget(radio_3d)
    row.addStretch(1)
    layout.addLayout(row)

    template_label = QLabel("Starter template:")
    template_combo = QComboBox()
    template_combo.addItem("Blank", None)
    for label, dirname in available_templates():
        template_combo.addItem(label, dirname)
    template_label.setVisible(default == "3d")
    template_combo.setVisible(default == "3d")
    layout.addWidget(template_label)
    layout.addWidget(template_combo)

    def _sync_template_visibility():
        is_3d = radio_3d.isChecked()
        template_label.setVisible(is_3d)
        template_combo.setVisible(is_3d)

    radio_2d.toggled.connect(_sync_template_visibility)
    radio_3d.toggled.connect(_sync_template_visibility)

    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    dimension = "3d" if radio_3d.isChecked() else "2d"
    template = template_combo.currentData() if dimension == "3d" else None
    return {"dimension": dimension, "template": template}


def template_source_dir(template: str | None) -> str | None:
    """Resolve a template name to its source directory, or None."""
    if not template:
        return None
    path = os.path.join(_examples_dir(), str(template))
    return path if os.path.isdir(path) else None
