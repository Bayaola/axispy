from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton, QHBoxLayout, QScrollArea, QSizePolicy
from PyQt6.QtGui import QPixmap, QIcon, QImage, QImageReader, QPainter
from PyQt6.QtCore import Qt, QSize, QTimer, QPointF
import pygame
import os
import json
from core.resources import ResourceManager


def _compose_scaled(pixmap, size, pan):
    """Center ``pixmap`` in a ``size`` canvas, offset by ``pan`` (QPointF)."""
    canvas = QPixmap(size)
    canvas.fill(Qt.GlobalColor.transparent)
    if pixmap is not None and not pixmap.isNull() and size.width() > 1 and size.height() > 1:
        x = (size.width() - pixmap.width()) // 2 + int(round(pan.x()))
        y = (size.height() - pixmap.height()) // 2 + int(round(pan.y()))
        painter = QPainter(canvas)
        painter.drawPixmap(x, y, pixmap)
        painter.end()
    return canvas


def _pan_clamp(pan, size):
    """Clamp a pan offset so the preview cannot be dragged fully off-view."""
    limit = max(size.width(), size.height())
    return QPointF(
        max(-limit, min(limit, pan.x())),
        max(-limit, min(limit, pan.y())),
    )

class PreviewPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.setMinimumWidth(300)
        
        # Header
        self.header_label = QLabel("Preview")
        self.header_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.header_label.setStyleSheet("font-weight: bold; padding: 5px; background-color: #333; color: white;")
        self.layout.addWidget(self.header_label)
        
        # Container for preview widgets
        self.preview_container = QWidget()
        self.preview_layout = QVBoxLayout(self.preview_container)
        self.preview_layout.setContentsMargins(0, 0, 0, 0)
        self.layout.addWidget(self.preview_container)
        
        # Current active preview widget
        self.current_preview = None
        
        # Supported extensions
        self.image_extensions = ['.png', '.jpg', '.jpeg', '.bmp', '.gif']
        self.sound_extensions = ['.wav', '.ogg', '.mp3']
        self.anim_extensions = ['.anim']
        self.model3d_extensions = ['.glb', '.gltf', '.obj']

    def set_file(self, file_path):
        self.clear()
        
        if not file_path or not os.path.isfile(file_path):
            self.header_label.setText("No Selection")
            return
            
        _, ext = os.path.splitext(file_path)
        ext = ext.lower()
        
        self.header_label.setText(os.path.basename(file_path))
        
        if ext in self.image_extensions:
            self.current_preview = ImagePreview(self)
            self.current_preview.load(file_path)
            self.preview_layout.addWidget(self.current_preview)
        elif ext in self.sound_extensions:
            self.current_preview = SoundPreview(self)
            self.current_preview.load(file_path)
            self.preview_layout.addWidget(self.current_preview)
        elif ext in self.anim_extensions:
            self.current_preview = AnimationClipPreview(self)
            self.current_preview.load(file_path)
            self.preview_layout.addWidget(self.current_preview)
        elif ext in self.model3d_extensions:
            self.current_preview = Model3DPreview(self)
            self.current_preview.load(file_path)
            self.preview_layout.addWidget(self.current_preview)
        else:
            label = QLabel("No preview available")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.preview_layout.addWidget(label)
            self.current_preview = label

    def clear(self):
        # Remove current preview widget
        if self.current_preview:
            # If it has a cleanup method (like stopping sound), call it
            if hasattr(self.current_preview, 'cleanup'):
                self.current_preview.cleanup()
            
            self.preview_layout.removeWidget(self.current_preview)
            self.current_preview.deleteLater()
            self.current_preview = None
        
        self.header_label.setText("Preview")

class ImagePreview(QWidget):
    _ZOOM_MIN = 0.05
    _ZOOM_MAX = 100.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)

        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Let mouse events reach this widget so drag-to-pan works
        self.image_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        # Use Ignored policy to prevent the image from forcing the widget size
        self.image_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.layout.addWidget(self.image_label, 1) # Give it all available space

        controls = QHBoxLayout()
        self.zoom_out_btn = QPushButton("-")
        self.zoom_out_btn.setFixedWidth(28)
        self.zoom_out_btn.clicked.connect(lambda: self.set_zoom(self.zoom / 1.25))
        controls.addWidget(self.zoom_out_btn)

        self.zoom_label = QLabel("Fit")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setMinimumWidth(48)
        controls.addWidget(self.zoom_label)

        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setFixedWidth(28)
        self.zoom_in_btn.clicked.connect(lambda: self.set_zoom(self.zoom * 1.25))
        controls.addWidget(self.zoom_in_btn)

        self.reset_btn = QPushButton("Reset")
        self.reset_btn.clicked.connect(self.reset_zoom)
        controls.addWidget(self.reset_btn)
        controls.addStretch(1)
        self.layout.addLayout(controls)

        self.info_label = QLabel()
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.layout.addWidget(self.info_label, 0) # No stretch

        self.original_pixmap = None
        self.zoom = 1.0  # 1.0 = fit to widget
        self._pan = QPointF(0.0, 0.0)
        self._drag_pos = None

    def load(self, path):
        self.original_pixmap = QPixmap(path)
        if not self.original_pixmap.isNull():
            self.reset_zoom()
            self.info_label.setText(f"{self.original_pixmap.width()}x{self.original_pixmap.height()}")
        else:
            self.image_label.setText("Failed to load image")
            self.image_label.setPixmap(QPixmap())
            self.info_label.setText("")

    def resizeEvent(self, event):
        self.update_preview()
        super().resizeEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None:
            self._pan = _pan_clamp(self._pan + event.position() - self._drag_pos, self.image_label.size())
            self._drag_pos = event.position()
            self.update_preview()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self._drag_pos = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if event.angleDelta().y() > 0:
            self.set_zoom(self.zoom * 1.15)
        elif event.angleDelta().y() < 0:
            self.set_zoom(self.zoom / 1.15)
        else:
            super().wheelEvent(event)
            return
        event.accept()

    def set_zoom(self, value):
        self.zoom = max(self._ZOOM_MIN, min(self._ZOOM_MAX, value))
        self.zoom_label.setText("Fit" if self.zoom == 1.0 else f"{self.zoom * 100:.0f}%")
        self.update_preview()

    def reset_zoom(self):
        self._pan = QPointF(0.0, 0.0)
        self.set_zoom(1.0)

    def update_preview(self):
        if self.original_pixmap and not self.original_pixmap.isNull():
            size = self.image_label.size()
            if size.width() > 1 and size.height() > 1:
                ow, oh = self.original_pixmap.width(), self.original_pixmap.height()
                fit = min(size.width() / ow, size.height() / oh)
                target_w = max(1, int(ow * fit * self.zoom))
                target_h = max(1, int(oh * fit * self.zoom))
                scaled = self.original_pixmap.scaled(
                    QSize(target_w, target_h),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                )
                self.image_label.setPixmap(_compose_scaled(scaled, size, self._pan))

    def cleanup(self):
        pass

class SoundPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        
        self.status_label = QLabel("Ready")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.layout.addWidget(self.status_label)
        
        controls = QHBoxLayout()
        
        self.play_btn = QPushButton("Play")
        self.play_btn.clicked.connect(self.play)
        controls.addWidget(self.play_btn)
        
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        controls.addWidget(self.stop_btn)
        
        self.layout.addLayout(controls)
        
        self.sound = None
        self.channel = None

    def load(self, path):
        if not pygame.mixer.get_init():
            try:
                pygame.mixer.init()
            except Exception as e:
                self.status_label.setText(f"Audio Error: {e}")
                self.play_btn.setEnabled(False)
                return

        try:
            self.sound = pygame.mixer.Sound(path)
            self.status_label.setText("Loaded")
        except Exception as e:
            self.status_label.setText("Error loading sound")
            print(f"Error loading sound {path}: {e}")
            self.play_btn.setEnabled(False)

    def play(self):
        if self.sound:
            self.channel = self.sound.play()
            self.status_label.setText("Playing...")

    def stop(self):
        if self.channel:
            self.channel.stop()
            self.status_label.setText("Stopped")

    def cleanup(self):
        self.stop()

class AnimationClipPreview(QWidget):
    _ZOOM_MIN = 0.05
    _ZOOM_MAX = 100.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.preview_label = QLabel("No Preview")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.preview_label.setMinimumSize(220, 180)
        self.layout.addWidget(self.preview_label)

        controls = QHBoxLayout()
        self.play_btn = QPushButton("Play")
        self.pause_btn = QPushButton("Pause")
        self.stop_btn = QPushButton("Stop")
        self.play_btn.clicked.connect(self.play)
        self.pause_btn.clicked.connect(self.pause)
        self.stop_btn.clicked.connect(self.stop)
        controls.addWidget(self.play_btn)
        controls.addWidget(self.pause_btn)
        controls.addWidget(self.stop_btn)
        controls.addStretch(1)
        self.layout.addLayout(controls)

        zoom_controls = QHBoxLayout()
        self.zoom_out_btn = QPushButton("-")
        self.zoom_out_btn.setFixedWidth(28)
        self.zoom_out_btn.clicked.connect(lambda: self.set_zoom(self.zoom / 1.25))
        zoom_controls.addWidget(self.zoom_out_btn)

        self.zoom_label = QLabel("Fit")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setMinimumWidth(48)
        zoom_controls.addWidget(self.zoom_label)

        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setFixedWidth(28)
        self.zoom_in_btn.clicked.connect(lambda: self.set_zoom(self.zoom * 1.25))
        zoom_controls.addWidget(self.zoom_in_btn)

        self.reset_btn = QPushButton("Reset")
        self.reset_btn.clicked.connect(self.reset_zoom)
        zoom_controls.addWidget(self.reset_btn)
        zoom_controls.addStretch(1)
        self.layout.addLayout(zoom_controls)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance_frame)
        self.frames = []
        self.index = 0
        self.loop = True
        self.fps = 12.0
        self.anim_path = ""
        self.zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._drag_pos = None

    def load(self, path):
        self.stop()
        self.frames = []
        self.index = 0
        self.anim_path = path
        self.reset_zoom()
        self.preview_label.setText("No Preview")
        try:
            with open(path, "r") as f:
                data = json.load(f)
        except Exception:
            self.preview_label.setText("Invalid .anim file")
            return

        clip_type = data.get("type", "spritesheet")
        self.loop = bool(data.get("loop", True))
        self.fps = max(0.1, float(data.get("fps", 12.0)))
        base_dir = os.path.dirname(path)

        if clip_type == "spritesheet":
            sheet_path = self._resolve_path(base_dir, data.get("sheet_path", ""))
            if sheet_path:
                sheet = QPixmap(sheet_path)
                if not sheet.isNull():
                    frame_w = int(max(1, data.get("frame_width", 32)))
                    frame_h = int(max(1, data.get("frame_height", 32)))
                    margin = int(max(0, data.get("margin", 0)))
                    spacing = int(max(0, data.get("spacing", 0)))
                    all_frames = []
                    y = margin
                    while y + frame_h <= sheet.height():
                        x = margin
                        while x + frame_w <= sheet.width():
                            all_frames.append(sheet.copy(x, y, frame_w, frame_h))
                            x += frame_w + spacing
                        y += frame_h + spacing
                    start = int(max(0, data.get("start_frame", 0)))
                    count = int(max(0, data.get("frame_count", 0)))
                    if count > 0:
                        self.frames = all_frames[start:start + count]
                    else:
                        self.frames = all_frames[start:]
        elif clip_type == "images":
            for image_path in data.get("image_paths", []):
                resolved = self._resolve_path(base_dir, image_path)
                if not resolved:
                    continue
                frame = QPixmap(resolved)
                if not frame.isNull():
                    self.frames.append(frame)

        if not self.frames:
            self.preview_label.setText("No Preview")
            return
        self.show_frame()
        self.play()

    def _resolve_path(self, base_dir, asset_path):
        if not asset_path:
            return ""
        normalized = ResourceManager.to_os_path(asset_path)
        if os.path.isabs(normalized) and os.path.exists(normalized):
            return normalized
        candidate = os.path.normpath(os.path.join(base_dir, normalized))
        if os.path.exists(candidate):
            return candidate
        project_root = os.environ.get("AXISPY_PROJECT_PATH", "")
        if project_root:
            candidate = os.path.normpath(os.path.join(project_root, normalized))
            if os.path.exists(candidate):
                return candidate
        candidate = os.path.normpath(os.path.join(os.getcwd(), normalized))
        if os.path.exists(candidate):
            return candidate
        return ""

    def resizeEvent(self, event):
        self.show_frame()
        super().resizeEvent(event)

    def show_frame(self):
        if not self.frames:
            self.preview_label.setText("No Preview")
            return
        if self.index >= len(self.frames):
            self.index = 0
        frame = self.frames[self.index]
        size = self.preview_label.size()
        if size.width() > 1 and size.height() > 1:
            fw, fh = frame.width(), frame.height()
            fit = min(size.width() / fw, size.height() / fh)
            scaled = frame.scaled(
                QSize(max(1, int(fw * fit * self.zoom)), max(1, int(fh * fit * self.zoom))),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            self.preview_label.setPixmap(_compose_scaled(scaled, size, self._pan))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None:
            self._pan = _pan_clamp(self._pan + event.position() - self._drag_pos, self.preview_label.size())
            self._drag_pos = event.position()
            self.show_frame()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self._drag_pos = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if event.angleDelta().y() > 0:
            self.set_zoom(self.zoom * 1.15)
        elif event.angleDelta().y() < 0:
            self.set_zoom(self.zoom / 1.15)
        else:
            super().wheelEvent(event)
            return
        event.accept()

    def set_zoom(self, value):
        self.zoom = max(self._ZOOM_MIN, min(self._ZOOM_MAX, value))
        self.zoom_label.setText("Fit" if self.zoom == 1.0 else f"{self.zoom * 100:.0f}%")
        self.show_frame()

    def reset_zoom(self):
        self._pan = QPointF(0.0, 0.0)
        self.set_zoom(1.0)

    def advance_frame(self):
        if not self.frames:
            self.stop()
            return
        self.index += 1
        if self.index >= len(self.frames):
            if self.loop:
                self.index = 0
            else:
                self.index = len(self.frames) - 1
                self.timer.stop()
        self.show_frame()

    def play(self):
        if not self.frames:
            return
        if not self.loop and self.index >= len(self.frames) - 1:
            self.index = 0
            self.show_frame()
        self.timer.start(int(1000.0 / self.fps))

    def pause(self):
        self.timer.stop()

    def stop(self):
        self.timer.stop()
        self.index = 0
        self.show_frame()

    def cleanup(self):
        self.timer.stop()

class Model3DPreview(QWidget):
    """Renders a .glb/.gltf/.obj model through Render3DSystem into a QLabel."""

    _PREVIEW_SIZE = (320, 220)
    _ZOOM_MIN = 0.05
    _ZOOM_MAX = 100.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)

        self.preview_label = QLabel("Loading 3D preview...")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.preview_label.setMinimumSize(*self._PREVIEW_SIZE)
        self.layout.addWidget(self.preview_label)

        controls = QHBoxLayout()
        self.rotate_chk = QPushButton("Auto-Rotate")
        self.rotate_chk.setCheckable(True)
        self.rotate_chk.setChecked(False)
        controls.addWidget(self.rotate_chk)
        controls.addStretch(1)
        self.layout.addLayout(controls)

        zoom_controls = QHBoxLayout()
        self.zoom_out_btn = QPushButton("-")
        self.zoom_out_btn.setFixedWidth(28)
        self.zoom_out_btn.clicked.connect(lambda: self.set_zoom(self.zoom / 1.25))
        zoom_controls.addWidget(self.zoom_out_btn)

        self.zoom_label = QLabel("1.0x")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setMinimumWidth(48)
        zoom_controls.addWidget(self.zoom_label)

        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setFixedWidth(28)
        self.zoom_in_btn.clicked.connect(lambda: self.set_zoom(self.zoom * 1.25))
        zoom_controls.addWidget(self.zoom_in_btn)

        self.reset_btn = QPushButton("Reset")
        self.reset_btn.clicked.connect(self.reset_zoom)
        zoom_controls.addWidget(self.reset_btn)
        zoom_controls.addStretch(1)
        self.layout.addLayout(zoom_controls)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

        self._r3d = None
        self._anim = None
        self._entities = []
        self._model_tr = None
        self._surface = None
        self._angle = 0.0
        self._vec3 = None
        self._cam_tr = None
        self._cam_base_z = 4.0
        self.zoom = 1.0
        self._yaw = 0.0
        self._pitch = 0.0
        self._drag_pos = None

    def load(self, path):
        self.cleanup()
        ext = os.path.splitext(path)[1].lower()

        try:
            from core.gpu_3d_renderer import Renderer3D
            if not Renderer3D.is_available():
                raise RuntimeError("moderngl/OpenGL is not available")

            if not pygame.get_init():
                pygame.init()

            from core.components import (
                Animator3D, Camera3D, MeshRenderer, SkinnedMeshRenderer,
                Transform3D,
            )
            from core.components.light3d import DirectionalLight3D
            from core.ecs import World
            from core.math3d import Vector3
            from core.systems import Animation3DSystem, Render3DSystem
        except Exception as e:
            self.preview_label.setText(f"3D preview unavailable: {e}")
            return

        self._vec3 = Vector3

        w, h = self._PREVIEW_SIZE
        surface = pygame.Surface((w, h))
        self._surface = surface
        self._r3d = Render3DSystem(target_surface=surface, use_fbo=True)
        self._anim = Animation3DSystem()

        world = World()
        entities = []

        cam_ent = world.create_entity("PreviewCamera")
        cam_tr = cam_ent.add_component(Transform3D(x=0.0, y=0.8, z=self._cam_base_z))
        cam_tr.look_at(Vector3(0.0, 0.0, 0.0))
        self._cam_tr = cam_tr
        cam_ent.add_component(Camera3D(clear_color=(24, 28, 38, 255), fov=45.0))
        entities.append(cam_ent)

        light_ent = world.create_entity("PreviewLight")
        light_ent.add_component(Transform3D())
        light_ent.add_component(DirectionalLight3D(intensity=1.2, ambient_intensity=0.35))
        entities.append(light_ent)

        model_ent = world.create_entity("PreviewModel")
        model_tr = model_ent.add_component(Transform3D())
        self._model_tr = model_tr
        if ext in (".glb", ".gltf"):
            model_ent.add_component(SkinnedMeshRenderer(mesh_path=path))
            model_ent.add_component(Animator3D())
        else:
            model_ent.add_component(MeshRenderer(mesh_path=path))
        entities.append(model_ent)

        self._entities = entities
        if self._anim is not None:
            self._anim.update(0.0, entities)
        self._r3d.update(0.0, entities)
        self._render_frame()
        self._timer.start(50)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None:
            delta = event.position() - self._drag_pos
            self._drag_pos = event.position()
            self._yaw = (self._yaw - delta.x() * 0.5) % 360.0
            self._pitch = max(-80.0, min(80.0, self._pitch + delta.y() * 0.5))
            self._apply_model_rotation()
            self._render_now()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self._drag_pos = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _apply_model_rotation(self):
        if self._model_tr is not None and self._vec3 is not None:
            self._model_tr.euler_angles = self._vec3(self._pitch, self._yaw, 0.0)

    def _render_now(self):
        if self._anim is not None:
            self._anim.update(0.016, self._entities)
        if self._r3d is not None:
            self._r3d.update(0.016, self._entities)
        self._render_frame()

    def wheelEvent(self, event):
        if event.angleDelta().y() > 0:
            self.set_zoom(self.zoom * 1.15)
        elif event.angleDelta().y() < 0:
            self.set_zoom(self.zoom / 1.15)
        else:
            super().wheelEvent(event)
            return
        event.accept()

    def set_zoom(self, value):
        self.zoom = max(self._ZOOM_MIN, min(self._ZOOM_MAX, value))
        self.zoom_label.setText(f"{self.zoom:.2f}x")
        self._apply_zoom()
        self._render_frame()

    def reset_zoom(self):
        self.set_zoom(1.0)

    def _apply_zoom(self):
        if self._cam_tr is None or self._vec3 is None:
            return
        dist = self._cam_base_z / self.zoom
        self._cam_tr.position = self._vec3(0.0, 0.8, dist)
        self._cam_tr.look_at(self._vec3(0.0, 0.0, 0.0))

    def _tick(self):
        dt = 0.05
        if self.rotate_chk.isChecked() and self._vec3 is not None:
            self._yaw = (self._yaw + 45.0 * dt) % 360.0
            self._apply_model_rotation()
        if self._anim is not None:
            self._anim.update(dt, self._entities)
        if self._r3d is not None:
            self._r3d.update(dt, self._entities)
        self._render_frame()

    def _render_frame(self):
        if self._surface is None:
            return
        try:
            data = pygame.image.tobytes(self._surface, "RGB")
        except Exception:
            return
        w, h = self._surface.get_size()
        image = QImage(data, w, h, w * 3, QImage.Format.Format_RGB888)
        pixmap = QPixmap.fromImage(image)
        scaled = pixmap.scaled(
            self.preview_label.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview_label.setPixmap(scaled)
        self.preview_label.setText("")

    def cleanup(self):
        self._timer.stop()
        if self._r3d is not None:
            try:
                self._r3d.release()
            except Exception:
                pass
            self._r3d = None
        self._anim = None
        self._entities = []
        self._model_tr = None
        self._surface = None
        self._angle = 0.0
        self._yaw = 0.0
        self._pitch = 0.0
        self._drag_pos = None
        self._vec3 = None
        self._cam_tr = None
        self.zoom = 1.0
        if hasattr(self, "zoom_label"):
            self.zoom_label.setText("1.0x")

    def resizeEvent(self, event):
        self._render_frame()
        super().resizeEvent(event)
