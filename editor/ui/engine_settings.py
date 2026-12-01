import os
import sys
import json
import platform
import shutil
import threading
import urllib.request
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QComboBox, QLabel, QApplication, QPushButton,
    QHBoxLayout, QTabWidget, QWidget, QFormLayout, QGroupBox, QLineEdit,
    QSpinBox, QScrollArea, QMessageBox, QInputDialog, QCheckBox,
)
from PyQt6.QtGui import QPalette, QColor
from PyQt6.QtCore import Qt, QTimer

_APP_NAME = "AxisPyGameEngine"

DEFAULT_AI_CONFIG = {
    "provider": "openai",
    "api_key": "",
    "model": "gpt-4o-mini",
    "base_url": "https://api.openai.com/v1",
    "local_model": "llama3",
    "local_url": "http://localhost:11434/v1",
    "openrouter_api_key": "",
    "openrouter_model": "deepseek/deepseek-chat:free",
    "openrouter_url": "https://openrouter.ai/api/v1",
    "google_api_key": "",
    "google_model": "gemini-2.5-flash",
    "anthropic_api_key": "",
    "anthropic_model": "claude-3-5-sonnet-latest",
    "nvidia_api_key": "",
    "nvidia_model": "google/gemma-4-31b-it",
    "nvidia_url": "https://integrate.api.nvidia.com/v1",
    "asset_generation_enabled": False,
    "image_provider": "pollinations",
    "image_token": "",
    "image_api_key": "",
    "image_model": "gpt-image-1",
    "image_base_url": "https://api.openai.com/v1",
    "audio_provider": "procedural",
    "audio_api_key": "",
    "audio_model": "",
    "temperature": 0.7,
    "max_tokens": 4096,
}

def get_user_config_dir() -> str:
    """Return the OS-appropriate user config directory for the engine.
    
    Windows: ~/Documents/AxisPyGameEngine/
    macOS:   ~/Documents/AxisPyGameEngine/
    Linux:   ~/.config/AxisPyGameEngine/
    """
    system = platform.system()
    if system == "Windows":
        config_dir = os.path.join(os.path.expanduser("~"), "Documents", _APP_NAME)
    elif system == "Darwin":
        config_dir = os.path.join(os.path.expanduser("~"), "Documents", _APP_NAME)
    else:
        config_dir = os.path.join(os.path.expanduser("~"), ".config", _APP_NAME)
    try:
        os.makedirs(config_dir, exist_ok=True)
    except OSError:
        pass
    return config_dir

def _migrate_config_file(filename: str):
    """Migrate a config file from the old location (next to source) to the user config dir."""
    old_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
    new_path = os.path.join(get_user_config_dir(), filename)
    if os.path.exists(old_path) and not os.path.exists(new_path):
        try:
            shutil.copy2(old_path, new_path)
        except Exception:
            pass

_migrate_config_file("engine_config.json")
_migrate_config_file("hub_config.json")

SETTINGS_PATH = os.path.join(get_user_config_dir(), "engine_config.json")

def load_engine_config():
    if os.path.exists(SETTINGS_PATH):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as file:
                data = json.load(file)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}

def save_engine_config(data: dict):
    payload = data if isinstance(data, dict) else {}
    try:
        parent_dir = os.path.dirname(SETTINGS_PATH)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as file:
            json.dump(payload, file, indent=4)
    except Exception:
        pass


def get_default_ai_settings() -> dict:
    """Return a copy of the default engine-level AI settings."""
    return dict(DEFAULT_AI_CONFIG)


def load_ai_settings() -> dict:
    """Load engine-level AI settings merged with defaults."""
    settings = get_default_ai_settings()
    data = load_engine_config()
    ai_data = data.get("ai")
    if isinstance(ai_data, dict):
        for key, value in ai_data.items():
            settings[key] = value
    return settings


def save_ai_settings(ai_data: dict):
    """Persist engine-level AI settings into engine_config.json."""
    data = load_engine_config()
    data["ai"] = dict(ai_data) if isinstance(ai_data, dict) else {}
    save_engine_config(data)


def load_saved_theme_mode():
    data = load_engine_config()
    mode = str(data.get("theme_mode", "Dark")).strip().lower()
    if mode in {"dark", "light"}:
        return mode.capitalize()
    return "Dark"


def is_dark_mode():
    """Return True if the current theme is dark."""
    return load_saved_theme_mode() == "Dark"


def theme_icon_color():
    """Return an icon color suitable for the current theme (light text on dark, dark text on light)."""
    return "#c8c8c8" if is_dark_mode() else "#333333"


def theme_arrow_color():
    """Return an arrow/indicator color suitable for the current theme."""
    return "#aaaaaa" if is_dark_mode() else "#555555"


def save_theme_mode(mode: str):
    normalized_mode = "Dark" if str(mode).strip().lower() == "dark" else "Light"
    data = load_engine_config()
    data["theme_mode"] = normalized_mode
    save_engine_config(data)


def apply_theme_mode(app, mode: str):
    if str(mode).strip().lower() == "dark":
        apply_dark_theme(app)
    else:
        apply_light_theme(app)


class EngineSettings(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Engine Settings")
        self.setMinimumWidth(460)
        self.setMaximumHeight(700)
        self.resize(500, 580)

        layout = QVBoxLayout(self)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # General Tab
        general_tab = QWidget()
        general_layout = QFormLayout(general_tab)

        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Light", "Dark"])
        self.theme_combo.setCurrentText(load_saved_theme_mode())
        general_layout.addRow("Theme Mode:", self.theme_combo)

        self.tabs.addTab(self._make_scrollable(general_tab), "General")

        # AI Tab
        ai_tab = QWidget()
        ai_layout = QVBoxLayout(ai_tab)
        ai_data = load_ai_settings()

        provider_group = QGroupBox("AI Provider")
        provider_form = QFormLayout(provider_group)

        self.ai_provider_combo = QComboBox()
        self.ai_provider_combo.addItems(["openai", "openrouter", "local", "google", "anthropic", "nvidia"])
        self.ai_provider_combo.setCurrentText(ai_data.get("provider", "openai"))
        self.ai_provider_combo.currentTextChanged.connect(self._on_ai_provider_changed)
        provider_form.addRow("Provider:", self.ai_provider_combo)

        ai_layout.addWidget(provider_group)

        # OpenAI settings group
        self.ai_openai_group = QGroupBox("OpenAI Settings")
        openai_form = QFormLayout(self.ai_openai_group)

        self.ai_api_key_edit = QLineEdit(ai_data.get("api_key", ""))
        self.ai_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_api_key_edit.setPlaceholderText("sk-...")
        openai_form.addRow("API Key:", self.ai_api_key_edit)

        self.ai_model_edit = QLineEdit(ai_data.get("model", "gpt-4o-mini"))
        self.ai_model_edit.setPlaceholderText("gpt-4o-mini, gpt-4o, gpt-4-turbo, etc.")
        openai_form.addRow("Model:", self.ai_model_edit)

        self.ai_base_url_edit = QLineEdit(ai_data.get("base_url", "https://api.openai.com/v1"))
        self.ai_base_url_edit.setPlaceholderText("https://api.openai.com/v1")
        openai_form.addRow("Base URL:", self.ai_base_url_edit)

        self._fetch_openai_btn = QPushButton("Browse Models...")
        self._fetch_openai_btn.setToolTip("Fetch available models from OpenAI API")
        self._fetch_openai_btn.clicked.connect(self._on_fetch_openai_models)
        openai_form.addRow("", self._fetch_openai_btn)

        ai_layout.addWidget(self.ai_openai_group)

        # Local LLM settings group
        self.ai_local_group = QGroupBox("Local LLM Settings")
        local_form = QFormLayout(self.ai_local_group)

        self.ai_local_model_edit = QLineEdit(ai_data.get("local_model", "llama3"))
        self.ai_local_model_edit.setPlaceholderText("llama3, mistral, codellama, etc.")
        local_form.addRow("Model:", self.ai_local_model_edit)

        self.ai_local_url_edit = QLineEdit(ai_data.get("local_url", "http://localhost:11434/v1"))
        self.ai_local_url_edit.setPlaceholderText("http://localhost:11434/v1")
        local_form.addRow("Server URL:", self.ai_local_url_edit)

        ai_layout.addWidget(self.ai_local_group)

        # OpenRouter settings group (300+ models including DeepSeek, Claude, GPT, etc.)
        self.ai_openrouter_group = QGroupBox("OpenRouter Settings (300+ models, free tier)")
        openrouter_form = QFormLayout(self.ai_openrouter_group)

        self.ai_openrouter_key_edit = QLineEdit(ai_data.get("openrouter_api_key", ""))
        self.ai_openrouter_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_openrouter_key_edit.setPlaceholderText("sk-or-...")
        openrouter_form.addRow("API Key:", self.ai_openrouter_key_edit)

        self.ai_openrouter_model_edit = QLineEdit(ai_data.get("openrouter_model", "deepseek/deepseek-chat:free"))
        self.ai_openrouter_model_edit.setPlaceholderText("deepseek/deepseek-chat:free, openrouter/auto, anthropic/claude-3.5-sonnet, etc.")
        openrouter_form.addRow("Model:", self.ai_openrouter_model_edit)

        self.ai_openrouter_url_edit = QLineEdit(ai_data.get("openrouter_url", "https://openrouter.ai/api/v1"))
        self.ai_openrouter_url_edit.setPlaceholderText("https://openrouter.ai/api/v1")
        openrouter_form.addRow("Base URL:", self.ai_openrouter_url_edit)

        self._fetch_models_btn = QPushButton("Browse Free Models...")
        self._fetch_models_btn.setToolTip("Fetch available free models from OpenRouter")
        self._fetch_models_btn.clicked.connect(self._on_fetch_openrouter_models)
        openrouter_form.addRow("", self._fetch_models_btn)

        ai_layout.addWidget(self.ai_openrouter_group)

        # Google settings group
        self.ai_google_group = QGroupBox("Google Settings")
        google_form = QFormLayout(self.ai_google_group)

        self.ai_google_key_edit = QLineEdit(ai_data.get("google_api_key", ""))
        self.ai_google_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_google_key_edit.setPlaceholderText("AIza...")
        google_form.addRow("API Key:", self.ai_google_key_edit)

        self.ai_google_model_edit = QLineEdit(ai_data.get("google_model", "gemini-2.5-flash"))
        self.ai_google_model_edit.setPlaceholderText("gemini-2.5-flash, gemini-2.0-flash, etc.")
        google_form.addRow("Model:", self.ai_google_model_edit)

        self._fetch_google_btn = QPushButton("Browse Models...")
        self._fetch_google_btn.setToolTip("Fetch available models from Google API")
        self._fetch_google_btn.clicked.connect(self._on_fetch_google_models)
        google_form.addRow("", self._fetch_google_btn)

        ai_layout.addWidget(self.ai_google_group)

        # Anthropic settings group
        self.ai_anthropic_group = QGroupBox("Anthropic Settings")
        anthropic_form = QFormLayout(self.ai_anthropic_group)

        self.ai_anthropic_key_edit = QLineEdit(ai_data.get("anthropic_api_key", ""))
        self.ai_anthropic_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_anthropic_key_edit.setPlaceholderText("sk-ant-...")
        anthropic_form.addRow("API Key:", self.ai_anthropic_key_edit)

        self.ai_anthropic_model_edit = QLineEdit(ai_data.get("anthropic_model", "claude-3-5-sonnet-latest"))
        self.ai_anthropic_model_edit.setPlaceholderText("claude-3-5-sonnet-latest, claude-3-opus-latest, etc.")
        anthropic_form.addRow("Model:", self.ai_anthropic_model_edit)

        self._fetch_anthropic_btn = QPushButton("Browse Models...")
        self._fetch_anthropic_btn.setToolTip("Fetch available models from Anthropic API")
        self._fetch_anthropic_btn.clicked.connect(self._on_fetch_anthropic_models)
        anthropic_form.addRow("", self._fetch_anthropic_btn)

        ai_layout.addWidget(self.ai_anthropic_group)

        # NVIDIA settings group
        self.ai_nvidia_group = QGroupBox("NVIDIA Settings (Free tier via build.nvidia.com)")
        nvidia_form = QFormLayout(self.ai_nvidia_group)

        self.ai_nvidia_key_edit = QLineEdit(ai_data.get("nvidia_api_key", ""))
        self.ai_nvidia_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_nvidia_key_edit.setPlaceholderText("nvapi-...")
        nvidia_form.addRow("API Key:", self.ai_nvidia_key_edit)

        self.ai_nvidia_model_edit = QLineEdit(ai_data.get("nvidia_model", "google/gemma-4-31b-it"))
        self.ai_nvidia_model_edit.setPlaceholderText("google/gemma-4-31b-it, meta/llama-3.3-70b-instruct, etc.")
        nvidia_form.addRow("Model:", self.ai_nvidia_model_edit)

        self.ai_nvidia_url_edit = QLineEdit(ai_data.get("nvidia_url", "https://integrate.api.nvidia.com/v1"))
        self.ai_nvidia_url_edit.setPlaceholderText("https://integrate.api.nvidia.com/v1")
        nvidia_form.addRow("Base URL:", self.ai_nvidia_url_edit)

        ai_layout.addWidget(self.ai_nvidia_group)

        # AI Asset Generation group (sprites, spritesheets, sfx, music)
        asset_group = QGroupBox("AI Asset Generation")
        asset_vlayout = QVBoxLayout(asset_group)

        self.ai_asset_gen_enabled = QCheckBox(
            "Enable AI asset generation (images, spritesheets, SFX, music)"
        )
        self.ai_asset_gen_enabled.setChecked(
            bool(ai_data.get("asset_generation_enabled", False))
        )
        self.ai_asset_gen_enabled.toggled.connect(self._on_asset_generation_toggled)
        asset_vlayout.addWidget(self.ai_asset_gen_enabled)

        self._asset_options = QWidget()
        asset_options_layout = QVBoxLayout(self._asset_options)
        asset_options_layout.setContentsMargins(0, 0, 0, 0)

        # Image provider
        img_provider_group = QGroupBox("Image Provider")
        img_provider_form = QFormLayout(img_provider_group)
        self.ai_image_provider_combo = QComboBox()
        self.ai_image_provider_combo.addItems(["pollinations", "openai_images", "off"])
        self.ai_image_provider_combo.setCurrentText(ai_data.get("image_provider", "pollinations"))
        self.ai_image_provider_combo.currentTextChanged.connect(self._on_asset_image_provider_changed)
        img_provider_form.addRow("Provider:", self.ai_image_provider_combo)
        img_provider_form.addRow(QLabel("pollinations = free, no key required (rate-limited)"))
        self.ai_image_token_edit = QLineEdit(ai_data.get("image_token", ""))
        self.ai_image_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_image_token_edit.setPlaceholderText("sk_... (optional Pollinations key for higher limits)")
        img_provider_form.addRow("Pollinations Key:", self.ai_image_token_edit)
        asset_options_layout.addWidget(img_provider_group)

        # OpenAI Images settings (shown when image_provider == openai_images)
        self.ai_img_settings_group = QGroupBox("OpenAI Image Settings")
        img_form = QFormLayout(self.ai_img_settings_group)
        self.ai_image_key_edit = QLineEdit(ai_data.get("image_api_key", ""))
        self.ai_image_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_image_key_edit.setPlaceholderText("sk-...")
        img_form.addRow("API Key:", self.ai_image_key_edit)
        self.ai_image_model_edit = QLineEdit(ai_data.get("image_model", "gpt-image-1"))
        self.ai_image_model_edit.setPlaceholderText("gpt-image-1, dall-e-3, etc.")
        img_form.addRow("Model:", self.ai_image_model_edit)
        self.ai_image_base_url_edit = QLineEdit(ai_data.get("image_base_url", "https://api.openai.com/v1"))
        self.ai_image_base_url_edit.setPlaceholderText("https://api.openai.com/v1")
        img_form.addRow("Base URL:", self.ai_image_base_url_edit)
        asset_options_layout.addWidget(self.ai_img_settings_group)

        # Audio provider
        audio_provider_group = QGroupBox("Audio Provider")
        audio_provider_form = QFormLayout(audio_provider_group)
        self.ai_audio_provider_combo = QComboBox()
        self.ai_audio_provider_combo.addItems(["procedural", "elevenlabs", "off"])
        self.ai_audio_provider_combo.setCurrentText(ai_data.get("audio_provider", "procedural"))
        self.ai_audio_provider_combo.currentTextChanged.connect(self._on_asset_audio_provider_changed)
        audio_provider_form.addRow("Provider:", self.ai_audio_provider_combo)
        audio_provider_form.addRow(QLabel("procedural = free offline chiptune synth"))
        asset_options_layout.addWidget(audio_provider_group)

        # ElevenLabs settings (shown when audio_provider == elevenlabs)
        self.ai_audio_eleven_group = QGroupBox("ElevenLabs Settings")
        audio_form = QFormLayout(self.ai_audio_eleven_group)
        self.ai_audio_key_edit = QLineEdit(ai_data.get("audio_api_key", ""))
        self.ai_audio_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_audio_key_edit.setPlaceholderText("ElevenLabs API key")
        audio_form.addRow("API Key:", self.ai_audio_key_edit)
        self.ai_audio_model_edit = QLineEdit(ai_data.get("audio_model", ""))
        self.ai_audio_model_edit.setPlaceholderText("optional model id")
        audio_form.addRow("Model:", self.ai_audio_model_edit)
        asset_options_layout.addWidget(self.ai_audio_eleven_group)

        asset_vlayout.addWidget(self._asset_options)

        ai_layout.addWidget(asset_group)

        # Common AI settings
        common_group = QGroupBox("Generation Settings")
        common_form = QFormLayout(common_group)

        self.ai_temperature_spin = QSpinBox()
        self.ai_temperature_spin.setRange(0, 20)
        self.ai_temperature_spin.setValue(int(float(ai_data.get("temperature", 0.7)) * 10))
        self.ai_temperature_spin.setSuffix(" (x0.1)")
        common_form.addRow("Temperature:", self.ai_temperature_spin)

        self.ai_max_tokens_spin = QSpinBox()
        self.ai_max_tokens_spin.setRange(256, 32768)
        self.ai_max_tokens_spin.setValue(int(ai_data.get("max_tokens", 4096)))
        self.ai_max_tokens_spin.setSingleStep(256)
        common_form.addRow("Max Tokens:", self.ai_max_tokens_spin)

        ai_layout.addWidget(common_group)
        ai_layout.addStretch()

        self.tabs.addTab(self._make_scrollable(ai_tab), "AI")
        self._on_ai_provider_changed(self.ai_provider_combo.currentText())
        self._on_asset_image_provider_changed(self.ai_image_provider_combo.currentText())
        self._on_asset_audio_provider_changed(self.ai_audio_provider_combo.currentText())
        self._on_asset_generation_toggled(self.ai_asset_gen_enabled.isChecked())

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.close_button = QPushButton("Close")
        self.save_button = QPushButton("Save")
        self.close_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.save_changes)
        actions.addWidget(self.close_button)
        actions.addWidget(self.save_button)
        layout.addLayout(actions)

    @staticmethod
    def _make_scrollable(widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        return scroll

    def _collect_ai_settings_from_ui(self) -> dict:
        return {
            "provider": self.ai_provider_combo.currentText(),
            "api_key": self.ai_api_key_edit.text().strip(),
            "model": self.ai_model_edit.text().strip() or "gpt-4o-mini",
            "base_url": self.ai_base_url_edit.text().strip() or "https://api.openai.com/v1",
            "local_model": self.ai_local_model_edit.text().strip() or "llama3",
            "local_url": self.ai_local_url_edit.text().strip() or "http://localhost:11434/v1",
            "openrouter_api_key": self.ai_openrouter_key_edit.text().strip(),
            "openrouter_model": self.ai_openrouter_model_edit.text().strip() or "deepseek/deepseek-chat:free",
            "openrouter_url": self.ai_openrouter_url_edit.text().strip() or "https://openrouter.ai/api/v1",
            "google_api_key": self.ai_google_key_edit.text().strip(),
            "google_model": self.ai_google_model_edit.text().strip() or "gemini-2.5-flash",
            "anthropic_api_key": self.ai_anthropic_key_edit.text().strip(),
            "anthropic_model": self.ai_anthropic_model_edit.text().strip() or "claude-3-5-sonnet-latest",
            "nvidia_api_key": self.ai_nvidia_key_edit.text().strip(),
            "nvidia_model": self.ai_nvidia_model_edit.text().strip() or "google/gemma-4-31b-it",
            "nvidia_url": self.ai_nvidia_url_edit.text().strip() or "https://integrate.api.nvidia.com/v1",
            "asset_generation_enabled": self.ai_asset_gen_enabled.isChecked(),
            "image_provider": self.ai_image_provider_combo.currentText(),
            "image_token": self.ai_image_token_edit.text().strip(),
            "image_api_key": self.ai_image_key_edit.text().strip(),
            "image_model": self.ai_image_model_edit.text().strip() or "gpt-image-1",
            "image_base_url": self.ai_image_base_url_edit.text().strip() or "https://api.openai.com/v1",
            "audio_provider": self.ai_audio_provider_combo.currentText(),
            "audio_api_key": self.ai_audio_key_edit.text().strip(),
            "audio_model": self.ai_audio_model_edit.text().strip(),
            "temperature": self.ai_temperature_spin.value() / 10.0,
            "max_tokens": self.ai_max_tokens_spin.value(),
        }

    def save_changes(self):
        text = self.theme_combo.currentText()
        save_theme_mode(text)
        save_ai_settings(self._collect_ai_settings_from_ui())
        app = QApplication.instance()
        if app is not None:
            apply_theme_mode(app, text)
        if self.parent() and hasattr(self.parent(), 'update_theme_icons'):
            self.parent().update_theme_icons()
        self.accept()

    # ── AI helpers ────────────────────────────────────────────────────

    def _on_ai_provider_changed(self, provider: str):
        """Show/hide provider-specific settings groups."""
        self.ai_openai_group.setVisible(provider == "openai")
        self.ai_local_group.setVisible(provider == "local")
        self.ai_openrouter_group.setVisible(provider == "openrouter")
        self.ai_google_group.setVisible(provider == "google")
        self.ai_anthropic_group.setVisible(provider == "anthropic")
        self.ai_nvidia_group.setVisible(provider == "nvidia")

    def _on_asset_image_provider_changed(self, provider: str):
        """Show/hide OpenAI image settings based on asset image provider."""
        self.ai_img_settings_group.setVisible(provider == "openai_images")

    def _on_asset_audio_provider_changed(self, provider: str):
        """Show/hide ElevenLabs settings based on asset audio provider."""
        self.ai_audio_eleven_group.setVisible(provider == "elevenlabs")

    def _on_asset_generation_toggled(self, enabled: bool):
        """Enable/disable the asset-generation provider options."""
        self._asset_options.setEnabled(enabled)

    def _fetch_models_async(self, button: QPushButton, original_text: str,
                            fetch_fn, empty_message: str, dialog_label: str,
                            target_edit: QLineEdit):
        """Run a blocking model-list fetch on a daemon thread and prompt user on completion."""
        button.setEnabled(False)
        button.setText("Fetching...")
        state = {"items": None, "error": None}

        def _worker():
            try:
                state["items"] = fetch_fn()
            except Exception as exc:
                state["error"] = str(exc)

        def _on_done():
            button.setEnabled(True)
            button.setText(original_text)
            if state["error"] is not None and state["items"] is None:
                QMessageBox.warning(self, "Error", f"Failed to fetch models:\n{state['error']}")
                return
            items = state["items"] or []
            if not items:
                QMessageBox.information(self, "Models", empty_message)
                return
            selected, ok = QInputDialog.getItem(
                self, "Select Model", dialog_label, items, 0, False
            )
            if ok and selected:
                model_id = selected.split("  —  ")[0].strip()
                target_edit.setText(model_id)

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        timer = QTimer(self)

        def _check():
            if not thread.is_alive():
                timer.stop()
                _on_done()

        timer.timeout.connect(_check)
        timer.start(100)

    def _on_fetch_openrouter_models(self):
        """Fetch free models from OpenRouter and show a selection dialog."""
        def _fetch():
            req = urllib.request.Request("https://openrouter.ai/api/v1/models", method="GET")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            free = []
            for m in data.get("data", []):
                pricing = m.get("pricing", {})
                if float(pricing.get("prompt", "1")) == 0 and float(pricing.get("completion", "1")) == 0:
                    free.append(m)
            free.sort(key=lambda m: m.get("name", m["id"]))
            return [
                f"{m['id']}  —  {m.get('name', m['id'])}  (ctx: {m.get('context_length', 0):,})"
                for m in free
            ]

        self._fetch_models_async(
            self._fetch_models_btn,
            "Browse Free Models...",
            _fetch,
            "No free models found.",
            "Free OpenRouter Models:",
            self.ai_openrouter_model_edit,
        )

    def _on_fetch_google_models(self):
        """Fetch available models from Google API and show a selection dialog."""
        api_key = self.ai_google_key_edit.text().strip()
        if not api_key:
            QMessageBox.warning(self, "API Key Required", "Please enter a Google API Key first to fetch models.")
            return

        def _fetch():
            url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            items = []
            for m in data.get("models", []):
                if "generateContent" in m.get("supportedGenerationMethods", []):
                    name = m.get("name", "")
                    display = m.get("displayName", name)
                    if name.startswith("models/"):
                        name = name[7:]
                    items.append(f"{name}  —  {display}")
            return items

        self._fetch_models_async(
            self._fetch_google_btn,
            "Browse Models...",
            _fetch,
            "No models found supporting generateContent.",
            "Available Google Models:",
            self.ai_google_model_edit,
        )

    def _on_fetch_openai_models(self):
        """Fetch available models from OpenAI API and show a selection dialog."""
        api_key = self.ai_api_key_edit.text().strip()
        base_url = self.ai_base_url_edit.text().strip() or "https://api.openai.com/v1"
        url = f"{base_url.rstrip('/')}/models"
        if not api_key:
            QMessageBox.warning(self, "API Key Required", "Please enter an OpenAI API Key first to fetch models.")
            return

        def _fetch():
            req = urllib.request.Request(url, method="GET")
            req.add_header("Authorization", f"Bearer {api_key}")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = data.get("data", [])
            models.sort(key=lambda m: m.get("id", ""))
            return [m.get("id", "") for m in models if m.get("id")]

        self._fetch_models_async(
            self._fetch_openai_btn,
            "Browse Models...",
            _fetch,
            "No models found.",
            "Available OpenAI Models:",
            self.ai_model_edit,
        )

    def _on_fetch_anthropic_models(self):
        """Fetch available models from Anthropic API and show a selection dialog."""
        api_key = self.ai_anthropic_key_edit.text().strip()
        if not api_key:
            QMessageBox.warning(self, "API Key Required", "Please enter an Anthropic API Key first to fetch models.")
            return

        def _fetch():
            req = urllib.request.Request("https://api.anthropic.com/v1/models", method="GET")
            req.add_header("x-api-key", api_key)
            req.add_header("anthropic-version", "2023-06-01")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            models = data.get("data", [])
            models.sort(key=lambda m: m.get("display_name", m.get("id", "")))
            return [
                f"{m.get('id', '')}  —  {m.get('display_name', m.get('id', ''))}"
                for m in models
            ]

        self._fetch_models_async(
            self._fetch_anthropic_btn,
            "Browse Models...",
            _fetch,
            "No models found.",
            "Available Anthropic Models:",
            self.ai_anthropic_model_edit,
        )

def apply_dark_theme(app):
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(53, 53, 53))
    palette.setColor(QPalette.ColorRole.WindowText, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.Base, QColor(25, 25, 25))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(53, 53, 53))
    palette.setColor(QPalette.ColorRole.ToolTipBase, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.ToolTipText, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.Text, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.Button, QColor(53, 53, 53))
    palette.setColor(QPalette.ColorRole.ButtonText, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
    palette.setColor(QPalette.ColorRole.Link, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.black)
    app.setPalette(palette)

def apply_light_theme(app):
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(240, 240, 240))
    palette.setColor(QPalette.ColorRole.WindowText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Base, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(233, 231, 227))
    palette.setColor(QPalette.ColorRole.ToolTipBase, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.ToolTipText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Text, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Button, QColor(240, 240, 240))
    palette.setColor(QPalette.ColorRole.ButtonText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
    palette.setColor(QPalette.ColorRole.Link, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.white)
    app.setPalette(palette)
