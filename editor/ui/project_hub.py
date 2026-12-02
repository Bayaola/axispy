import os
import json
import hashlib
from core.resources import ResourceManager
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                             QLabel, QListWidget, QListWidgetItem, QFileDialog,
                             QMessageBox, QLineEdit, QListView, QDialog,
                             QAbstractItemView, QStyledItemDelegate, QMenu,
                             QApplication, QStyle)
from PyQt6.QtCore import Qt, pyqtSignal, QSize, QUrl, QRectF, QRect
from PyQt6.QtGui import (QPixmap, QIcon, QPainter, QColor, QFont, QFontMetrics,
                         QDesktopServices, QShortcut, QKeySequence, QPen)
from editor.ui.engine_settings import load_saved_theme_mode, get_user_config_dir
from editor.ui.dimension_dialog import choose_dimension, template_source_dir
from editor.ui.new_project_dialog import NewProjectDialog

CARD_WIDTH = 208
CARD_HEIGHT = 186
ICON_SIZE = 46

ROLE_PATH = Qt.ItemDataRole.UserRole
ROLE_NAME = Qt.ItemDataRole.UserRole + 1
ROLE_DIMENSION = Qt.ItemDataRole.UserRole + 2
ROLE_VERSION = Qt.ItemDataRole.UserRole + 3

STANDARD_PROJECT_SUBDIRS = (
    "assets/images", "assets/sounds", "assets/musics",
    "assets/fonts", "scenes", "scripts", "prefabs", "animations",
)


class ProjectCardDelegate(QStyledItemDelegate):
    """Paints each recent project as a modern rounded card."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._colors = {}

    def set_colors(self, colors: dict):
        self._colors = colors

    def sizeHint(self, option, index):
        return QSize(CARD_WIDTH, CARD_HEIGHT)

    def _rounded_rect(self, painter, rect, radius=10):
        painter.setPen(QPen(QColor(self._colors["border"]), 1))
        painter.setBrush(QColor(self._colors["card_bg"]))
        painter.drawRoundedRect(QRectF(rect), radius, radius)

    def _chip(self, painter, text, x, y, bg, fg):
        font = painter.font()
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
        painter.setFont(font)
        fm = QFontMetrics(font)
        w = fm.horizontalAdvance(text) + 14
        h = 20
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
        painter.setPen(QColor(fg))
        painter.drawText(QRectF(x, y, w, h), Qt.AlignmentFlag.AlignCenter, text)
        return w

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        state = option.state
        colors = self._colors
        rect = option.rect

        bg = colors["card_bg"]
        border = colors["border"]
        if state & QStyle.StateFlag.State_Selected:
            bg = colors["card_selected"]
            border = colors["accent"]
        elif state & QStyle.StateFlag.State_MouseOver:
            bg = colors["card_hover"]

        painter.setPen(QPen(QColor(border), 1))
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(QRectF(rect), 10, 10)

        content = rect.adjusted(12, 10, -12, 8)

        # Icon, centered near the top
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            pixmap = icon.pixmap(QSize(ICON_SIZE, ICON_SIZE))
            if not pixmap.isNull():
                icon_rect = QRect(
                    content.center().x() - ICON_SIZE // 2,
                    content.top() + 2,
                    ICON_SIZE, ICON_SIZE,
                )
                painter.drawPixmap(icon_rect, pixmap)

        text_top = content.top() + 2 + ICON_SIZE + 8
        text_width = content.width()

        # Project name (bold, elided)
        name = str(index.data(ROLE_NAME) or index.data(Qt.ItemDataRole.DisplayRole) or "")
        name_font = option.font
        name_font.setBold(True)
        name_font.setPointSizeF(name_font.pointSizeF() + 0.5)
        painter.setFont(name_font)
        fm = QFontMetrics(name_font)
        elided_name = fm.elidedText(name, Qt.TextElideMode.ElideRight, text_width)
        name_rect = QRect(content.left(), text_top, text_width, fm.height() + 2)
        painter.setPen(QColor(colors["text"]))
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, elided_name)

        # Path (small, dimmed, elided)
        path_text = str(index.data(ROLE_PATH) or "")
        small_font = option.font
        small_font.setPointSizeF(max(7.0, small_font.pointSizeF() - 1.5))
        painter.setFont(small_font)
        fm_small = QFontMetrics(small_font)
        elided_path = fm_small.elidedText(path_text, Qt.TextElideMode.ElideMiddle, text_width)
        path_rect = QRect(content.left(), name_rect.bottom() + 1, text_width, fm_small.height() + 2)
        painter.setPen(QColor(colors["sub_text"]))
        painter.drawText(path_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, elided_path)

        # Badge row pinned to the bottom of the card
        chips = []
        dimension = str(index.data(ROLE_DIMENSION) or "")
        if dimension:
            chips.append((dimension, colors["chip_accent_bg"], colors["chip_accent_text"]))
        version = str(index.data(ROLE_VERSION) or "")
        if version:
            chips.append((f"v{version}", colors["chip_bg"], colors["chip_text"]))

        if chips:
            chip_font = small_font
            chip_fm = QFontMetrics(chip_font)
            chip_h = 20
            gap = 6
            widths = [chip_fm.horizontalAdvance(t) + 14 for t, _, _ in chips]
            total = sum(widths) + gap * (len(chips) - 1)
            x = content.center().x() - total / 2
            y = content.bottom() - chip_h
            for (text, bg_c, fg_c), w in zip(chips, widths):
                self._chip(painter, text, x, y, bg_c, fg_c)
                x += w + gap

        painter.restore()


class ProjectHub(QWidget):
    project_selected = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AxisPy Engine - Project Hub")
        self.resize(820, 620)

        self.recent_projects = []
        self.config_path = os.path.join(get_user_config_dir(), "hub_config.json")
        self.filter_text = ""
        self._theme_colors = {}

        self.load_config()
        self.setup_ui()

    def load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r") as f:
                    data = json.load(f)
                    items = data.get("recent_projects", [])
                    normalized = []
                    for item in items:
                        if isinstance(item, dict):
                            path = item.get("path", "")
                        else:
                            path = item
                        if not path:
                            continue
                        norm = os.path.normpath(path)
                        if os.path.exists(norm):
                            normalized.append(norm)
                    self.recent_projects = normalized
            except Exception as e:
                print(f"Failed to load hub config: {e}")

    def save_config(self):
        try:
            with open(self.config_path, "w") as f:
                json.dump({"recent_projects": self.recent_projects}, f, indent=4)
        except Exception as e:
            print(f"Failed to save hub config: {e}")

    def add_recent_project(self, path):
        normalized = os.path.normpath(path)
        if normalized in self.recent_projects:
            self.recent_projects.remove(normalized)
        self.recent_projects.insert(0, normalized)
        self.recent_projects = self.recent_projects[:10]
        self.save_config()
        self.refresh_list()

    def setup_ui(self):
        self.apply_theme_style(load_saved_theme_mode())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        # Header
        header_layout = QHBoxLayout()
        header_text = QVBoxLayout()
        header_text.setSpacing(4)
        title = QLabel("Project Hub")
        title_font = title.font()
        title_font.setPointSize(20)
        title_font.setBold(True)
        title.setFont(title_font)
        subtitle = QLabel("Open a recent project or create a new one.")
        subtitle.setObjectName("subtitleLabel")
        header_text.addWidget(title)
        header_text.addWidget(subtitle)
        header_layout.addLayout(header_text)
        header_layout.addStretch(1)

        self.count_label = QLabel("")
        self.count_label.setObjectName("countLabel")
        header_layout.addWidget(self.count_label, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header_layout)

        # Toolbar: primary actions + search
        toolbar_layout = QHBoxLayout()
        toolbar_layout.setSpacing(10)

        self.new_btn = QPushButton("New Project")
        self.new_btn.setObjectName("primaryButton")
        self.new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_btn.clicked.connect(self.new_project)
        toolbar_layout.addWidget(self.new_btn)

        self.open_btn = QPushButton("Open Existing…")
        self.open_btn.setObjectName("secondaryButton")
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.clicked.connect(self.open_project_dialog)
        toolbar_layout.addWidget(self.open_btn)

        toolbar_layout.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("searchEdit")
        self.search_edit.setPlaceholderText("Search projects…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(260)
        self.search_edit.textChanged.connect(self.on_search_changed)
        toolbar_layout.addWidget(self.search_edit)
        layout.addLayout(toolbar_layout)

        # Project card grid
        self.card_delegate = ProjectCardDelegate(self)
        self.card_delegate.set_colors(self._theme_colors)
        self.project_list = QListWidget()
        self.project_list.setItemDelegate(self.card_delegate)
        self.project_list.setViewMode(QListView.ViewMode.IconMode)
        self.project_list.setFlow(QListView.Flow.LeftToRight)
        self.project_list.setWrapping(True)
        self.project_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.project_list.setMovement(QListView.Movement.Static)
        self.project_list.setSpacing(14)
        self.project_list.setUniformItemSizes(True)
        self.project_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.project_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.project_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.project_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.project_list.itemDoubleClicked.connect(self.on_item_double_clicked)
        self.project_list.itemSelectionChanged.connect(self.on_selection_changed)
        self.project_list.customContextMenuRequested.connect(self.show_context_menu)
        layout.addWidget(self.project_list, 1)

        # Empty state
        self.empty_widget = QWidget()
        empty_layout = QVBoxLayout(self.empty_widget)
        empty_layout.setContentsMargins(0, 0, 0, 0)
        empty_layout.setSpacing(10)
        empty_layout.addStretch(1)

        self.empty_title = QLabel("No projects yet")
        empty_title_font = self.empty_title.font()
        empty_title_font.setPointSize(14)
        empty_title_font.setBold(True)
        self.empty_title.setFont(empty_title_font)
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setObjectName("emptyTitle")
        empty_layout.addWidget(self.empty_title)

        self.empty_subtitle = QLabel("Create a new project or open an existing folder to get started.")
        self.empty_subtitle.setObjectName("subtitleLabel")
        self.empty_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_subtitle)

        self.empty_new_btn = QPushButton("Create your first project")
        self.empty_new_btn.setObjectName("primaryButton")
        self.empty_new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_new_btn.setFixedWidth(220)
        self.empty_new_btn.clicked.connect(self.new_project)
        empty_btn_row = QHBoxLayout()
        empty_btn_row.addStretch(1)
        empty_btn_row.addWidget(self.empty_new_btn)
        empty_btn_row.addStretch(1)
        empty_layout.addLayout(empty_btn_row)
        empty_layout.addStretch(1)
        self.empty_widget.setVisible(False)
        layout.addWidget(self.empty_widget, 1)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search_edit.setFocus)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.new_project)
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.open_project_dialog)
        QShortcut(QKeySequence("Return"), self, activated=self.open_selected_project)
        QShortcut(QKeySequence("Enter"), self, activated=self.open_selected_project)
        QShortcut(QKeySequence("Delete"), self, activated=self.delete_selected_project)

        self.refresh_list()

    def _theme_palette(self, mode: str) -> dict:
        if str(mode).strip().lower() == "light":
            return {
                "window_bg": "#f4f6f9",
                "card_bg": "#ffffff",
                "card_hover": "#eef3fa",
                "card_selected": "#dfe9ff",
                "border": "#d3dce9",
                "accent": "#2b6bff",
                "text": "#1c2330",
                "sub_text": "#6b7789",
                "chip_bg": "#e8edf5",
                "chip_text": "#55617a",
                "chip_accent_bg": "#2b6bff",
                "chip_accent_text": "#ffffff",
            }
        return {
            "window_bg": "#171b22",
            "card_bg": "#1c2432",
            "card_hover": "#242e42",
            "card_selected": "#22345c",
            "border": "#2c3a52",
            "accent": "#4c8dff",
            "text": "#e7edf6",
            "sub_text": "#8b98ad",
            "chip_bg": "#28324a",
            "chip_text": "#aeb9cc",
            "chip_accent_bg": "#2b6bff",
            "chip_accent_text": "#ffffff",
        }

    def apply_theme_style(self, mode: str):
        self._theme_colors = self._theme_palette(mode)
        c = self._theme_colors
        is_light = str(mode).strip().lower() == "light"
        self.setStyleSheet(f"""
            QWidget {{
                background-color: {c['window_bg']};
                color: {c['text']};
                font-size: 13px;
            }}
            #subtitleLabel, #countLabel {{
                color: {c['sub_text']};
            }}
            #countLabel {{
                font-size: 12px;
            }}
            #emptyTitle {{
                color: {c['text']};
            }}
            QLineEdit#searchEdit {{
                background-color: {'#ffffff' if is_light else '#10151c'};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 8px 10px;
            }}
            QLineEdit#searchEdit:focus {{
                border: 1px solid {c['accent']};
            }}
            QListWidget {{
                background-color: transparent;
                border: none;
                outline: none;
            }}
            QPushButton#primaryButton {{
                background-color: {c['chip_accent_bg']};
                border: none;
                border-radius: 8px;
                padding: 9px 18px;
                color: #ffffff;
                font-weight: 600;
            }}
            QPushButton#primaryButton:hover {{
                background-color: {'#3a78ff' if is_light else '#5b9bff'};
            }}
            QPushButton#primaryButton:pressed {{
                background-color: #2456d6;
            }}
            QPushButton#secondaryButton {{
                background-color: {'#e8edf5' if is_light else '#263145'};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 9px 16px;
                color: {c['text']};
            }}
            QPushButton#secondaryButton:hover {{
                background-color: {'#dbe4f1' if is_light else '#2f3c55'};
            }}
            QMenu {{
                background-color: {'#ffffff' if is_light else '#1c2432'};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 4px;
            }}
            QMenu::item {{
                border-radius: 6px;
                padding: 6px 20px;
            }}
            QMenu::item:selected {{
                background-color: {c['card_selected']};
            }}
            QMenu::separator {{
                height: 1px;
                background-color: {c['border']};
                margin: 4px 8px;
            }}
        """)
        delegate = getattr(self, "card_delegate", None)
        if delegate is not None:
            delegate.set_colors(c)

    # ---- Selection & actions ----

    def _selected_path(self):
        items = self.project_list.selectedItems()
        if not items:
            return None
        return items[0].data(ROLE_PATH)

    def on_selection_changed(self):
        pass

    def show_context_menu(self, pos):
        index = self.project_list.indexAt(pos)
        if not index.isValid():
            return
        self.project_list.setCurrentIndex(index)
        path = index.data(ROLE_PATH)
        if not path:
            return

        menu = QMenu(self)
        open_action = menu.addAction("Open Project")
        reveal_action = menu.addAction("Reveal in File Explorer")
        copy_action = menu.addAction("Copy Path")
        menu.addSeparator()
        remove_action = menu.addAction("Remove from List")

        chosen = menu.exec(self.project_list.viewport().mapToGlobal(pos))
        if chosen == open_action:
            self.open_project(path)
        elif chosen == reveal_action:
            if os.path.exists(path):
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        elif chosen == copy_action:
            QApplication.clipboard().setText(path)
        elif chosen == remove_action:
            self._remove_project(path)

    def _remove_project(self, path):
        if path in self.recent_projects:
            reply = QMessageBox.question(
                self, "Remove Project",
                f"Are you sure you want to remove '{os.path.basename(path)}' from the recent list?\n(This will NOT delete the project files)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.recent_projects.remove(path)
                self.save_config()
                self.refresh_list()

    def delete_selected_project(self):
        path = self._selected_path()
        if path:
            self._remove_project(path)

    def open_selected_project(self):
        path = self._selected_path()
        if path:
            self.open_project(path)

    def reveal_selected_project(self):
        path = self._selected_path()
        if path and os.path.exists(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ---- Search & list ----

    def on_search_changed(self, text):
        self.filter_text = text.strip().lower()
        self.refresh_list()

    def _read_project_config(self, project_path):
        config_path = os.path.join(project_path, "project.config")
        if not os.path.exists(config_path):
            return {}
        try:
            with open(config_path, "r") as f:
                return json.load(f)
        except Exception:
            return {}

    def _resolve_game_icon_path(self, project_path, game_icon_value):
        if not game_icon_value:
            return ""
        value = ResourceManager.to_os_path(str(game_icon_value))
        if os.path.isabs(value):
            return value if os.path.exists(value) else ""
        resolved = os.path.normpath(os.path.join(project_path, value))
        return resolved if os.path.exists(resolved) else ""

    def _project_color(self, key):
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        hue = int(digest[:2], 16) % 360
        return QColor.fromHsv(hue, 110, 190)

    def _create_fallback_icon(self, project_name, project_path, size=ICON_SIZE):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._project_color(project_path)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(0, 0, size, size, size * 0.18, size * 0.18)
        letter = (project_name or "?").strip()[:1].upper() or "?"
        font = QFont()
        font.setPointSize(int(size * 0.38))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#f3f6fb"))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, letter)
        painter.end()
        return QIcon(pixmap)

    def _create_project_icon(self, project_name, project_path, game_icon_value):
        icon_path = self._resolve_game_icon_path(project_path, game_icon_value)
        if icon_path:
            pixmap = QPixmap(icon_path)
            if not pixmap.isNull():
                scaled = pixmap.scaled(
                    ICON_SIZE, ICON_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                return QIcon(scaled)
        return self._create_fallback_icon(project_name, project_path)

    def refresh_list(self):
        selected_path = self._selected_path()
        self.project_list.clear()

        visible_count = 0
        for path in self.recent_projects:
            if not os.path.exists(path):
                continue
            config_data = self._read_project_config(path)
            name = os.path.basename(path)
            if "game_name" in config_data and str(config_data.get("game_name")).strip():
                name = str(config_data.get("game_name")).strip()
            if self.filter_text:
                searchable = f"{name} {path}".lower()
                if self.filter_text not in searchable:
                    continue
            visible_count += 1

            dimension = ""
            mode = str(config_data.get("mode", "")).strip().lower()
            if mode == "2d":
                dimension = "2D"
            elif mode == "3d":
                dimension = "3D"

            version = str(config_data.get("version", "")).strip()

            item = QListWidgetItem()
            item.setData(ROLE_PATH, path)
            item.setData(ROLE_NAME, name)
            item.setData(ROLE_DIMENSION, dimension)
            item.setData(ROLE_VERSION, version)
            item.setData(Qt.ItemDataRole.DisplayRole, name)
            item.setData(Qt.ItemDataRole.ToolTipRole, path)
            item.setSizeHint(QSize(CARD_WIDTH, CARD_HEIGHT))
            item.setIcon(self._create_project_icon(name, path, config_data.get("game_icon", "")))
            self.project_list.addItem(item)
            if selected_path and selected_path == path:
                item.setSelected(True)

        has_rows = visible_count > 0
        total = len([p for p in self.recent_projects if os.path.exists(p)])
        self.count_label.setText(f"{total} project{'s' if total != 1 else ''}" if total else "")

        if has_rows and not self.project_list.selectedItems():
            self.project_list.setCurrentRow(0)

        show_empty = not has_rows
        self.project_list.setVisible(not show_empty)
        self.empty_widget.setVisible(show_empty)
        if show_empty:
            if self.filter_text:
                self.empty_title.setText("No matching projects")
                self.empty_subtitle.setText("Try a different search term.")
                self.empty_new_btn.setVisible(False)
            else:
                self.empty_title.setText("No projects yet")
                self.empty_subtitle.setText("Create a new project or open an existing folder to get started.")
                self.empty_new_btn.setVisible(True)
        self.on_selection_changed()

    def on_item_double_clicked(self, item):
        path = item.data(ROLE_PATH)
        self.open_project(path)

    # ---- Project creation / opening ----

    def new_project(self):
        dialog = NewProjectDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        options = dialog.values()
        name = options["name"]
        dimension = options["dimension"]
        template = options.get("template")
        if options["create_subfolder"]:
            project_path = os.path.join(options["location"], name)
        else:
            project_path = options["location"]
        project_path = os.path.normpath(project_path)
        try:
            os.makedirs(project_path, exist_ok=True)
            dir_was_empty = not os.listdir(project_path)

            # Create standard project directories
            for sub in STANDARD_PROJECT_SUBDIRS:
                os.makedirs(os.path.join(project_path, *sub.split("/")), exist_ok=True)

            # Optionally seed from a template project (only into a fresh/empty folder)
            seed_template = template if (options["create_subfolder"] or dir_was_empty) else None
            src_dir = template_source_dir(seed_template)
            if src_dir:
                import shutil
                for item in os.listdir(src_dir):
                    if item == "__pycache__":
                        continue
                    s = os.path.join(src_dir, item)
                    d = os.path.join(project_path, item)
                    if os.path.isdir(s):
                        shutil.copytree(s, d, dirs_exist_ok=True,
                                        ignore=shutil.ignore_patterns("__pycache__"))
                    else:
                        shutil.copy2(s, d)

            # Create/patch default config
            config_path = os.path.join(project_path, "project.config")
            if os.path.exists(config_path):
                try:
                    with open(config_path, "r") as f:
                        default_config = json.load(f)
                except Exception:
                    default_config = {}
            else:
                default_config = {}
            default_config.setdefault("game_name", name)
            default_config["game_name"] = name
            default_config["mode"] = dimension
            default_config.setdefault("resolution", {"width": 800, "height": 600})
            default_config.setdefault("display", {
                "window": {"width": 800, "height": 600, "resizable": True, "fullscreen": False},
                "virtual_resolution": {"width": 800, "height": 600},
                "stretch": {"mode": "fit", "aspect": "keep", "scale": "fractional"}
            })
            default_config.setdefault("version", "1.0.0")
            with open(config_path, "w") as f:
                json.dump(default_config, f, indent=4)

            self.open_project(project_path)

        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to create project: {e}")

    def open_project_dialog(self):
        dir_path = QFileDialog.getExistingDirectory(self, "Open Project Directory")
        if dir_path:
            self.open_project(dir_path)

    def _ensure_project_ready(self, path):
        """Create any missing project folders and, for plain folders that were
        never initialized as an AxisPy project, ask for a dimension and write a
        default project.config. Returns True if the project can be opened."""
        for sub in STANDARD_PROJECT_SUBDIRS:
            os.makedirs(os.path.join(path, *sub.split("/")), exist_ok=True)

        config_path = os.path.join(path, "project.config")
        if os.path.exists(config_path):
            return True

        dimension = choose_dimension(self, "Open Folder as Project", default="2d")
        if not dimension:
            return False

        config = {
            "game_name": os.path.basename(path),
            "mode": dimension,
            "resolution": {"width": 800, "height": 600},
            "display": {
                "window": {"width": 800, "height": 600, "resizable": True, "fullscreen": False},
                "virtual_resolution": {"width": 800, "height": 600},
                "stretch": {"mode": "fit", "aspect": "keep", "scale": "fractional"}
            },
            "version": "1.0.0",
        }
        try:
            with open(config_path, "w") as f:
                json.dump(config, f, indent=4)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to initialize project: {e}")
            return False
        return True

    def open_project(self, path):
        if not self._ensure_project_ready(path):
            return
        self.add_recent_project(path)
        self.project_selected.emit(path)
        self.close()
