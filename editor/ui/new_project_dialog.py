"""Single-dialog project creation flow used by the Project Hub."""
from __future__ import annotations

import os

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtCore import Qt

from editor.ui.dimension_dialog import available_templates

_INVALID_FOLDER_CHARS = set('<>:"/\\|?*')


class NewProjectDialog(QDialog):
    """Collects everything needed to scaffold a new project in one dialog.

    ``values()`` returns ``{"name", "location", "create_subfolder",
    "dimension", "template"}`` after the dialog is accepted.
    """

    def __init__(self, parent: QWidget | None = None, default_dir: str = ""):
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.resize(480, 400)
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # --- Name ---
        layout.addWidget(QLabel("Project name:"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("My Awesome Game")
        layout.addWidget(self.name_edit)

        # --- Location ---
        layout.addWidget(QLabel("Location:"))
        loc_row = QHBoxLayout()
        loc_row.setSpacing(8)
        self.location_edit = QLineEdit(default_dir)
        self.location_edit.setPlaceholderText("Choose a folder…")
        browse_btn = QPushButton("Browse…")
        browse_btn.clicked.connect(self._browse_location)
        loc_row.addWidget(self.location_edit, 1)
        loc_row.addWidget(browse_btn)
        layout.addLayout(loc_row)

        self.subfolder_check = QCheckBox("Create a new folder named after the project")
        self.subfolder_check.setChecked(True)
        layout.addWidget(self.subfolder_check)

        self.resolved_label = QLabel("")
        self.resolved_label.setObjectName("resolvedLabel")
        self.resolved_label.setWordWrap(True)
        layout.addWidget(self.resolved_label)

        # --- Dimension ---
        layout.addWidget(QLabel("Dimension:"))
        dim_row = QHBoxLayout()
        self.radio_2d = QRadioButton("2D")
        self.radio_3d = QRadioButton("3D")
        self.radio_2d.setChecked(True)
        dim_row.addWidget(self.radio_2d)
        dim_row.addWidget(self.radio_3d)
        dim_row.addStretch(1)
        layout.addLayout(dim_row)

        # --- Template (3D only, same semantics as before) ---
        self.template_label = QLabel("Starter template:")
        self.template_combo = QComboBox()
        self.template_combo.addItem("Blank", None)
        for label, dirname in available_templates():
            self.template_combo.addItem(label, dirname)
        layout.addWidget(self.template_label)
        layout.addWidget(self.template_combo)

        def _sync_template_visibility():
            is_3d = self.radio_3d.isChecked()
            self.template_label.setVisible(is_3d)
            self.template_combo.setVisible(is_3d)

        self.radio_2d.toggled.connect(_sync_template_visibility)
        self.radio_3d.toggled.connect(_sync_template_visibility)
        _sync_template_visibility()

        layout.addStretch(1)

        # --- Buttons ---
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.create_btn = QPushButton("Create Project")
        self.create_btn.setDefault(True)
        self.create_btn.setAutoDefault(True)
        self.create_btn.clicked.connect(self._on_create_clicked)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.create_btn)
        layout.addLayout(btn_row)

        self.name_edit.textChanged.connect(self._update_resolved)
        self.location_edit.textChanged.connect(self._update_resolved)
        self.subfolder_check.toggled.connect(self._update_resolved)
        self._update_resolved()

    # ---- helpers ----

    def _browse_location(self):
        dir_path = QFileDialog.getExistingDirectory(
            self, "Select Project Location", self.location_edit.text().strip()
        )
        if dir_path:
            self.location_edit.setText(dir_path)

    def _project_path_preview(self) -> str:
        location = self.location_edit.text().strip()
        name = self.name_edit.text().strip()
        if self.subfolder_check.isChecked() and name:
            return os.path.join(location, name) if location else name
        return location

    def _update_resolved(self):
        target = self._project_path_preview()
        self.resolved_label.setText(f"Project folder: {target}" if target else "Project folder: —")

    def _is_valid_folder_name(self, name: str) -> bool:
        if not name or name != name.strip() or name in (".", ".."):
            return False
        if any(ch in _INVALID_FOLDER_CHARS for ch in name):
            return False
        return True

    def _validate(self) -> str | None:
        """Return an error message, or None if the input is valid."""
        name = self.name_edit.text().strip()
        location = self.location_edit.text().strip()
        create_sub = self.subfolder_check.isChecked()

        if not name:
            return "Please enter a project name."
        if not location:
            return "Please choose a project location."
        if not os.path.isdir(location):
            return f"Location does not exist or is not a folder:\n{location}"

        if create_sub:
            if not self._is_valid_folder_name(name):
                return (
                    f"'{name}' is not a valid folder name.\n"
                    "It cannot contain any of: < > : \" / \\ | ? *"
                )
            target = os.path.join(location, name)
            if os.path.exists(target):
                return f"A folder named '{name}' already exists in:\n{location}"
        else:
            config_path = os.path.join(location, "project.config")
            if os.path.exists(config_path):
                return (
                    "This folder already contains a project "
                    "(project.config found).\n"
                    "Choose a different location or enable "
                    "'Create a new folder named after the project'."
                )
        return None

    def _on_create_clicked(self):
        error = self._validate()
        if error:
            QMessageBox.warning(self, "New Project", error)
            return
        self.accept()

    def values(self) -> dict:
        dimension = "3d" if self.radio_3d.isChecked() else "2d"
        return {
            "name": self.name_edit.text().strip(),
            "location": os.path.normpath(self.location_edit.text().strip()),
            "create_subfolder": self.subfolder_check.isChecked(),
            "dimension": dimension,
            "template": self.template_combo.currentData() if dimension == "3d" else None,
        }
