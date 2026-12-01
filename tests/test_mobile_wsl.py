import json
import os
import threading

import pytest

from export.mobile_wsl import (
    WslAndroidEnvironment,
    WslCancelled,
    WslNotAvailableError,
    windows_path_to_wsl,
)


class _Ctx:
    def __init__(self, tmp_path):
        self.cancelled = threading.Event()
        self.logger = None
        self.output_path = str(tmp_path)


class TestWindowsPathToWsl:
    def test_drive_letter_backslashes(self):
        assert windows_path_to_wsl(r"D:\foo\bar") == "/mnt/d/foo/bar"

    def test_forward_slashes(self):
        assert windows_path_to_wsl("C:/Games/My Game") == "/mnt/c/Games/My Game"

    def test_mixed_separators_and_dot(self):
        assert windows_path_to_wsl(r"E:\proj\.\build") == "/mnt/e/proj/build"

    def test_unc_path_rejected(self):
        with pytest.raises(ValueError):
            windows_path_to_wsl(r"\\server\share\dir")


class TestDetect:
    def test_wsl_installed_with_distros(self, monkeypatch):
        env = WslAndroidEnvironment()

        def fake_run(argv, timeout=30):
            if "--status" in argv:
                return 0, "Default Version: 2"
            if "-l" in argv and "-q" in argv:
                return 0, "Ubuntu\r\nUbuntu-22.04\r\n"
            return 1, ""

        monkeypatch.setattr(env, "_run_simple", fake_run)
        installed, distros = env.detect()
        assert installed is True
        assert distros == ["Ubuntu", "Ubuntu-22.04"]

    def test_utility_distros_are_filtered(self, monkeypatch):
        env = WslAndroidEnvironment()

        def fake_run(argv, timeout=30):
            if "--status" in argv:
                return 0, ""
            return 0, "docker-desktop\nUbuntu\n"

        monkeypatch.setattr(env, "_run_simple", fake_run)
        installed, distros = env.detect()
        assert installed is True
        assert distros == ["Ubuntu"]

    def test_wsl_not_installed(self, monkeypatch):
        env = WslAndroidEnvironment()
        monkeypatch.setattr(env, "_run_simple", lambda argv, timeout=30: (1, "not installed"))
        installed, distros = env.detect()
        assert installed is False
        assert distros == []


class TestResolveDistro:
    def test_config_override_wins(self, tmp_path, monkeypatch):
        (tmp_path / "project.config").write_text(
            json.dumps({"android": {"wsl_distro": "Ubuntu-22.04"}}), encoding="utf-8"
        )
        env = WslAndroidEnvironment()
        monkeypatch.setattr(env, "_run_simple", lambda argv, timeout=30: (0, "ignored"))
        assert env.resolve_distro(str(tmp_path)) == "Ubuntu-22.04"

    def test_falls_back_to_first_distro(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()

        def fake_run(argv, timeout=30):
            if "--status" in argv:
                return 0, ""
            return 0, "Debian\nUbuntu\n"

        monkeypatch.setattr(env, "_run_simple", fake_run)
        assert env.resolve_distro(str(tmp_path)) == "Debian"

    def test_no_wsl_raises(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        monkeypatch.setattr(env, "_run_simple", lambda argv, timeout=30: (1, ""))
        with pytest.raises(WslNotAvailableError):
            env.resolve_distro(str(tmp_path))


class TestEnsureReady:
    def test_skips_provisioning_when_ready(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        streamed = []

        def fake_run(argv, timeout=30):
            # probe for ~/.buildozer_venv/bin/buildozer succeeds
            return 0, ""

        def fake_stream(argv, cancelled, log_path, feed_license_yes=False):
            streamed.append(argv)
            return 0, ""

        monkeypatch.setattr(env, "_run_simple", fake_run)
        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        env.ensure_ready(threading.Event(), "Ubuntu", str(tmp_path))
        assert streamed == []

    def test_provisions_when_missing(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        calls = {"probe": 0, "stream": []}

        def fake_run(argv, timeout=30):
            calls["probe"] += 1
            return 1, ""  # buildozer not found

        def fake_stream(argv, cancelled, log_path, feed_license_yes=False):
            calls["stream"].append(argv)
            return 0, "ok"

        monkeypatch.setattr(env, "_run_simple", fake_run)
        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        env.ensure_ready(threading.Event(), "Ubuntu", str(tmp_path))

        assert len(calls["stream"]) == 1
        argv = calls["stream"][0]
        assert argv[:6] == ["wsl.exe", "-d", "Ubuntu", "-u", "root", "--"]
        script = argv[-1]
        assert "apt-get install -y" in script
        assert "buildozer" in script and "cython" in script
        assert ".axispy_wsl_ready" in script

    def test_provisions_as_default_user_with_literal_home(self, tmp_path, monkeypatch):
        # Regression: runuser inherits root's $HOME, so the venv path must be
        # expanded literally or provisioning fails with EACCES on /root.
        env = WslAndroidEnvironment()
        scripts = []

        def fake_run(argv, timeout=30):
            script = argv[-1] if argv else ""
            if "id -un" in script:
                return 0, "israel\n/home/israel"
            return 1, ""  # readiness probe fails

        def fake_stream(argv, cancelled, log_path, feed_license_yes=False):
            scripts.append(argv[-1])
            return 0, "ok"

        monkeypatch.setattr(env, "_run_simple", fake_run)
        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        env.ensure_ready(threading.Event(), "Ubuntu", str(tmp_path))

        assert len(scripts) == 1
        script = scripts[0]
        assert "runuser -u israel" in script
        assert "/home/israel/.buildozer_venv" in script
        assert "/home/israel/.axispy_wsl_ready" in script
        assert "$HOME/.buildozer_venv" not in script


class TestDesktopReady:
    def test_skips_when_ready(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        streamed = []
        monkeypatch.setattr(env, "_run_simple", lambda argv, timeout=30: (0, ""))
        monkeypatch.setattr(
            env, "_run_streaming",
            lambda *a, **k: streamed.append(a) or (0, ""),
        )
        env.ensure_desktop_ready(threading.Event(), "Ubuntu", str(tmp_path))
        assert streamed == []

    def test_provisions_desktop_venv(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        scripts = []
        monkeypatch.setattr(env, "_run_simple", lambda argv, timeout=30: (1, ""))

        def fake_stream(argv, cancelled, log_path, feed_license_yes=False):
            scripts.append(argv[-1])
            return 0, "ok"

        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        env.ensure_desktop_ready(threading.Event(), "Ubuntu", str(tmp_path))
        assert len(scripts) == 1
        script = scripts[0]
        assert ".axispy_desktop_venv" in script
        assert "pyinstaller" in script and "pygame-ce" in script


class TestRun:
    def test_run_builds_root_argv(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        captured = {}

        def fake_stream(argv, cancelled, log_path, feed_license_yes=False):
            captured["argv"] = argv
            return 0, "done"

        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        result = env.run(
            threading.Event(), "Ubuntu", "echo hello", str(tmp_path / "r.log")
        )
        # Builds run as the WSL default (unprivileged) user, not root.
        assert captured["argv"][:5] == [
            "wsl.exe", "-d", "Ubuntu", "--", "bash",
        ]
        assert "-u" not in captured["argv"]
        assert captured["argv"][-1] == "echo hello"
        assert result["returncode"] == 0

    def test_run_cancel_kills_pattern(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        kills = []

        def fake_stream(argv, cancelled, log_path, feed_license_yes=False):
            raise WslCancelled("cancelled")

        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        monkeypatch.setattr(
            "subprocess.run",
            lambda argv, **kw: kills.append(argv) or type("R", (), {})(),
        )
        with pytest.raises(WslCancelled):
            env.run(
                threading.Event(), "Ubuntu", "x", str(tmp_path / "r.log"),
                kill_match="pyinstaller",
            )
        assert kills and "pkill" in kills[0] and "pyinstaller" in kills[0]


class TestBuild:
    def test_build_command_shape(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        captured = {}

        def fake_stream(argv, cancelled, log_path, feed_license_yes=False):
            captured["argv"] = argv
            captured["feed_license_yes"] = feed_license_yes
            captured["log_path"] = log_path
            return 0, "buildozer output"

        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        result = env.build(
            threading.Event(), str(tmp_path), "release", "Ubuntu",
            str(tmp_path / "buildozer_release.log"),
        )

        argv = captured["argv"]
        # Builds run as the WSL default (unprivileged) user, not root.
        assert argv[:5] == ["wsl.exe", "-d", "Ubuntu", "--", "bash"]
        assert "-u" not in argv
        script = argv[-1]
        assert "safe.directory" in script
        assert "buildozer android release" in script
        assert "source" in script and ".buildozer_venv" in script
        # Windows path must be translated to /mnt/<drive>/...
        expected_dir = windows_path_to_wsl(str(tmp_path))
        assert f"cd '{expected_dir}'" in script
        assert captured["feed_license_yes"] is True
        assert result["returncode"] == 0
        assert result["distro"] == "Ubuntu"

    def test_cancel_raises_and_kills_buildozer(self, tmp_path, monkeypatch):
        env = WslAndroidEnvironment()
        cancelled = threading.Event()
        pkill_calls = []

        def fake_stream(argv, cancelled_ev, log_path, feed_license_yes=False):
            cancelled_ev.set()
            raise WslCancelled("Export cancelled by user")

        def fake_simple(argv, **kwargs):
            pkill_calls.append(argv)
            return type("R", (), {"returncode": 0})()

        monkeypatch.setattr(env, "_run_streaming", fake_stream)
        monkeypatch.setattr("subprocess.run", fake_simple)

        with pytest.raises(WslCancelled):
            env.build(cancelled, str(tmp_path), "debug", "Ubuntu", str(tmp_path / "x.log"))

        assert pkill_calls and "pkill" in pkill_calls[0]
