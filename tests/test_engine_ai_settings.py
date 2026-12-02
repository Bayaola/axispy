import json
import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def isolated_engine_config(tmp_path, monkeypatch):
    from editor.ui import engine_settings

    cfg_path = tmp_path / "engine_config.json"
    monkeypatch.setattr(engine_settings, "SETTINGS_PATH", str(cfg_path))
    return cfg_path


class TestEngineLevelAISettings:
    def test_load_and_save_ai_settings_preserves_other_engine_keys(self, isolated_engine_config):
        from editor.ui.engine_settings import (
            load_ai_settings,
            save_ai_settings,
            load_engine_config,
            save_theme_mode,
        )

        save_theme_mode("Light")
        defaults = load_ai_settings()
        assert defaults["provider"] == "openai"
        assert defaults["image_provider"] == "pollinations"
        assert defaults["audio_provider"] == "procedural"

        save_ai_settings({
            **defaults,
            "provider": "openrouter",
            "openrouter_api_key": "sk-or-test-123",
            "openrouter_model": "deepseek/deepseek-chat:free",
            "temperature": 0.4,
            "max_tokens": 2048,
        })

        raw = load_engine_config()
        assert raw["theme_mode"] == "Light"
        assert raw["ai"]["provider"] == "openrouter"
        assert raw["ai"]["openrouter_api_key"] == "sk-or-test-123"

        loaded = load_ai_settings()
        assert loaded["provider"] == "openrouter"
        assert loaded["openrouter_api_key"] == "sk-or-test-123"
        assert loaded["temperature"] == 0.4
        assert loaded["max_tokens"] == 2048

    def test_engine_settings_dialog_has_ai_tab_and_saves_config(self, qapp, isolated_engine_config):
        from editor.ui.engine_settings import EngineSettings, load_ai_settings, load_saved_theme_mode

        dlg = EngineSettings()
        try:
            tab_names = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
            assert tab_names == ["General", "AI"]

            dlg.theme_combo.setCurrentText("Light")
            dlg.ai_provider_combo.setCurrentText("google")
            assert dlg.ai_google_group.isHidden() is False
            assert dlg.ai_openai_group.isHidden() is True

            dlg.ai_google_key_edit.setText("AIza-test-key")
            dlg.ai_google_model_edit.setText("gemini-2.5-pro")
            dlg.ai_image_provider_combo.setCurrentText("openai_images")
            assert dlg.ai_img_settings_group.isHidden() is False
            dlg.ai_audio_provider_combo.setCurrentText("elevenlabs")
            assert dlg.ai_audio_eleven_group.isHidden() is False
            dlg.ai_temperature_spin.setValue(5)
            dlg.ai_max_tokens_spin.setValue(8192)

            dlg.save_changes()
        finally:
            dlg.close()

        assert load_saved_theme_mode() == "Light"
        saved_ai = load_ai_settings()
        assert saved_ai["provider"] == "google"
        assert saved_ai["google_api_key"] == "AIza-test-key"
        assert saved_ai["google_model"] == "gemini-2.5-pro"
        assert saved_ai["image_provider"] == "openai_images"
        assert saved_ai["audio_provider"] == "elevenlabs"
        assert saved_ai["temperature"] == pytest.approx(0.5)
        assert saved_ai["max_tokens"] == 8192

    def test_project_settings_dialog_no_longer_contains_ai_tab_or_writes_ai(self, qapp, tmp_path):
        from editor.ui.project_settings import ProjectSettingsDialog

        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "project.config").write_text(json.dumps({"game_name": "Demo"}), encoding="utf-8")

        dlg = ProjectSettingsDialog(str(proj))
        try:
            tab_names = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
            assert "AI" not in tab_names
            assert "ai" not in dlg.config_data
            dlg.save_config()
        finally:
            dlg.close()

        saved_proj = json.loads((proj / "project.config").read_text(encoding="utf-8"))
        assert "ai" not in saved_proj

    def test_projects_share_engine_ai_settings_in_main_window(self, qapp, isolated_engine_config, tmp_path):
        from editor.ui.engine_settings import save_ai_settings, get_default_ai_settings
        from editor.ui.main_window import MainWindow

        save_ai_settings({
            **get_default_ai_settings(),
            "provider": "anthropic",
            "anthropic_api_key": "sk-ant-shared",
            "anthropic_model": "claude-3-5-sonnet-latest",
        })

        proj_a = tmp_path / "proj_a"
        proj_b = tmp_path / "proj_b"
        proj_a.mkdir()
        proj_b.mkdir()
        (proj_a / "project.config").write_text(json.dumps({"game_name": "A"}), encoding="utf-8")
        # Legacy project.config with stale AI block should be ignored in favor of engine settings
        (proj_b / "project.config").write_text(json.dumps({
            "game_name": "B",
            "ai": {
                "provider": "openai",
                "api_key": "stale-project-key",
                "model": "gpt-3.5-turbo",
            },
        }), encoding="utf-8")

        win = MainWindow()
        try:
            win.project_path = str(proj_a)
            win.load_project_settings()
            assert win.chat_manager.provider.model_name() == "claude-3-5-sonnet-latest"
            assert win.chat_manager.provider.api_key == "sk-ant-shared"

            win.project_path = str(proj_b)
            win.load_project_settings()
            assert win.chat_manager.provider.model_name() == "claude-3-5-sonnet-latest"
            assert win.chat_manager.provider.api_key == "sk-ant-shared"

            # Updating engine settings reloads the provider immediately
            save_ai_settings({
                **get_default_ai_settings(),
                "provider": "nvidia",
                "nvidia_api_key": "nvapi-updated",
                "nvidia_model": "google/gemma-4-31b-it",
            })
            with patch("editor.ui.main_window.EngineSettings") as mock_dlg_cls:
                mock_dlg_cls.return_value.exec.return_value = 1
                win.open_engine_settings()

            assert win.chat_manager.provider.model_name() == "google/gemma-4-31b-it"
            assert win.chat_manager.provider.api_key == "nvapi-updated"
        finally:
            win.close()
