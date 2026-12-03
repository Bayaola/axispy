import json
import os
import threading
import time
import pygame
import pytest

from core.resources import ResourceManager
from export.builder import (
    BuildContext,
    BuildGraph,
    BuildNode,
    DesktopExporter,
    ExportCancelled,
    MobileExporter,
    ServerExporter,
    WebExporter,
)


def _make_export_project(tmp_path):
    project = tmp_path / "my_game"
    (project / "scenes").mkdir(parents=True)
    (project / "assets" / "images").mkdir(parents=True)
    (project / "scenes" / "main.scn").write_text('{"name":"Main","layers":["Default"],"entities":[]}', encoding="utf-8")
    (project / "project.config").write_text(
        json.dumps({
            "game_name": "SpaceQuest",
            "entry_scene": "scenes/main.scn",
            "server": {"tick_rate": 30},
        }),
        encoding="utf-8",
    )
    return project


class TestBuildGraph:
    def test_dependency_order_and_cancellation(self, tmp_path):
        order = []
        graph = BuildGraph()
        graph.add(BuildNode("b", lambda c: order.append("b"))).depends_on("a")
        graph.add(BuildNode("a", lambda c: order.append("a")))
        graph.add(BuildNode("c", lambda c: order.append("c"))).depends_on("b")

        ctx = BuildContext(project_path=str(tmp_path), output_path=str(tmp_path), platform="desktop")
        graph.run(ctx)
        assert order == ["a", "b", "c"]

        ctx.cancelled.set()
        with pytest.raises(ExportCancelled):
            graph.run(ctx)


class TestExporterRuntimePruningAndTemplates:
    def test_client_exports_prune_dev_dirs_and_editor_plugins(self, tmp_path):
        project = _make_export_project(tmp_path)
        desktop = DesktopExporter(target_os="windows").export(str(project), str(tmp_path / "out_desk"))
        web = WebExporter().export(str(project), str(tmp_path / "out_web"))
        mobile = MobileExporter().export(str(project), str(tmp_path / "out_mob"))

        for ctx in (desktop, web, mobile):
            assert os.path.isfile(os.path.join(ctx.output_path, "core", "player.py"))
            assert os.path.isfile(os.path.join(ctx.output_path, "core", "ecs.py"))
            assert not os.path.exists(os.path.join(ctx.output_path, "plugins"))
            assert not os.path.exists(os.path.join(ctx.output_path, "core", "ai"))
            assert not os.path.exists(os.path.join(ctx.output_path, "core", "testing"))
            assert not os.path.exists(os.path.join(ctx.output_path, "core", "headless_server.py"))

        assert os.path.isfile(desktop.metadata["desktop_launcher_path"])
        assert os.path.isfile(web.metadata["web_launcher_path"])
        assert os.path.isfile(os.path.join(mobile.output_path, "buildozer.spec"))

    def test_server_export_keeps_headless_server_and_handles_pyinstaller_result(self, tmp_path, monkeypatch):
        project = _make_export_project(tmp_path)
        srv_exporter = ServerExporter(target_os="linux")
        ctx = srv_exporter.export(str(project), str(tmp_path / "out_srv"))

        assert os.path.isfile(os.path.join(ctx.output_path, "core", "headless_server.py"))
        assert not os.path.exists(os.path.join(ctx.output_path, "core", "ai"))
        assert not os.path.exists(os.path.join(ctx.output_path, "core", "testing"))
        assert not os.path.exists(os.path.join(ctx.output_path, "plugins"))
        assert ctx.metadata["server_tick_rate"] == 30

        # Test ServerExporter.export_with_pyinstaller failure raises cleanly (no undefined designer NameError)
        monkeypatch.setattr(srv_exporter, "_resolve_module_command", lambda mod: ["python", "-m", "PyInstaller"])
        monkeypatch.setattr(srv_exporter, "_probe_module_on_prefix", lambda *a, **kw: True)

        class _FakeProc:
            def __init__(self, code, out="build stdout", err="build stderr"):
                self.returncode = code
                self.stdout = out
                self.stderr = err

        import export.builder as builder_mod
        monkeypatch.setattr(builder_mod.subprocess, "run", lambda *a, **kw: _FakeProc(1))
        with pytest.raises(RuntimeError, match="PyInstaller server build failed"):
            srv_exporter.export_with_pyinstaller(str(project), str(tmp_path / "out_srv_fail"))

        monkeypatch.setattr(builder_mod.subprocess, "run", lambda *a, **kw: _FakeProc(0))
        ok_ctx = srv_exporter.export_with_pyinstaller(str(project), str(tmp_path / "out_srv_ok"))
        assert os.path.isfile(ok_ctx.metadata["server_pyinstaller_log"])
        assert ok_ctx.metadata["server_executable_name"] == "SpaceQuestServer"

    def test_desktop_export_prunes_only_packed_atlas_sources(self, tmp_path):
        project = _make_export_project(tmp_path)
        small_path = project / "assets" / "images" / "small.png"
        giant_path = project / "assets" / "images" / "giant.png"
        for p, size in ((small_path, (24, 24)), (giant_path, (200, 200))):
            surf = pygame.Surface(size, pygame.SRCALPHA, 32)
            surf.fill((10, 20, 30, 255))
            pygame.image.save(surf, str(p))

        snap = ResourceManager.snapshot()
        try:
            ResourceManager._base_path = str(project)
            assert ResourceManager.build_sprite_atlas_if_needed(force=True, max_size=64, padding=2) is True
        finally:
            ResourceManager.restore(snap)

        ctx = DesktopExporter(target_os="windows").export(str(project), str(tmp_path / "out_atlas"))
        assert ctx.metadata["pruned_source_images_count"] == 1
        exported_images = os.path.join(ctx.output_path, "project", "assets", "images")
        assert not os.path.exists(os.path.join(exported_images, "small.png"))
        assert os.path.exists(os.path.join(exported_images, "giant.png"))


class TestWebExporter:
    def test_web_export_avoids_duplicate_assets_excludes_build_and_creates_fallback_icon(self, tmp_path):
        project = _make_export_project(tmp_path)
        (project / "assets" / "images" / "hero.png").write_bytes(b"fake")
        (project / "assets" / ".ai_cache").mkdir(parents=True)
        (project / "assets" / ".ai_cache" / "cached.json").write_text("{}", encoding="utf-8")
        # Simulate an output folder inside the project directory with stale artifacts
        build_dir = project / "build"
        (build_dir / "web" / "stale").mkdir(parents=True)
        (build_dir / "web" / "stale" / "old.txt").write_text("old", encoding="utf-8")

        ctx = WebExporter().export(str(project), str(build_dir))

        # Top-level duplicate assets folder must not exist for web exports
        assert not os.path.exists(os.path.join(ctx.output_path, "assets"))
        assert os.path.isfile(os.path.join(ctx.output_path, "project", "assets", "images", "hero.png"))
        assert not os.path.exists(os.path.join(ctx.output_path, "project", "assets", ".ai_cache"))

        # Manifest must exclude build output directories
        manifest_paths = {entry["path"] for entry in ctx.metadata["manifest"]["files"]}
        assert not any(p.startswith("build/") for p in manifest_paths)

        # Fallback PNG icon must exist even when project.config omits game_icon
        icon_path = ctx.metadata["web_icon_path"]
        assert os.path.isfile(icon_path)
        with open(icon_path, "rb") as f:
            assert f.read(8) == b"\x89PNG\r\n\x1a\n"

    @staticmethod
    def _fake_pygodide_run(web_build_name="build"):
        """Return a _run_cancellable_subprocess fake that emits a minimal pygodide build."""
        def _fake_run(args, cwd, env, context, timeout=None):
            web_build = os.path.join(context.output_path, web_build_name)
            os.makedirs(web_build, exist_ok=True)
            with open(os.path.join(web_build, "index.html"), "w", encoding="utf-8") as f:
                f.write(
                    "<html><head><title>t</title></head><body>"
                    '<div id="status" data-state="active">Loading...</div>'
                    "</body></html>"
                )
            with open(os.path.join(web_build, "app.zip"), "wb") as f:
                f.write(b"PK\x05\x06" + b"\x00" * 18)
            return 0, "ok"
        return _fake_run

    def test_web_export_with_pygodide_builds_app_and_writes_pyproject(self, tmp_path, monkeypatch):
        project = _make_export_project(tmp_path)
        out_dir = tmp_path / "out_pygodide"
        exporter = WebExporter()

        monkeypatch.setattr(exporter, "_resolve_module_command", lambda mod: ["python", "-m", "pygodide"])
        captured = {}

        def _fake_run(args, cwd, env, context, timeout=None):
            captured["args"] = list(args)
            captured["cwd"] = cwd
            return TestWebExporter._fake_pygodide_run()(args, cwd, env, context, timeout)

        monkeypatch.setattr(exporter, "_run_cancellable_subprocess", _fake_run)
        ctx = exporter.export_with_pygodide(str(project), str(out_dir))

        args = captured["args"]
        # `python -m pygodide` is not runnable (no __main__); the exporter
        # swaps it for a `-c` invocation of the typer app.
        assert args[0] == "python"
        assert "-c" in args
        assert "from pygodide.cli.main import app; app()" in args
        assert "build" in args
        assert "--clean" in args
        assert "--canvas-fit" in args
        assert "--canvas-width" in args and "--canvas-height" in args

        # pyproject.toml drives the pygodide build
        pyproject_path = os.path.join(ctx.output_path, "pyproject.toml")
        assert os.path.isfile(pyproject_path)
        pyproject_text = open(pyproject_path, encoding="utf-8").read()
        assert "[tool.pygodide]" in pyproject_text
        assert 'app = "main:main"' in pyproject_text
        assert '"pygame-ce"' in pyproject_text
        assert '"numpy"' in pyproject_text
        assert '"main.py"' in pyproject_text
        assert '"core/**"' in pyproject_text
        assert '"project/**"' in pyproject_text

        # Dist output is <output>/build with index.html + app.zip
        assert os.path.isfile(os.path.join(ctx.metadata["web_dist_path"], "index.html"))
        assert os.path.isfile(os.path.join(ctx.metadata["web_dist_path"], "app.zip"))
        assert os.path.isfile(ctx.metadata["pygodide_log_path"])

    def test_web_export_pygodide_injects_designer_and_plugin_sections(self, tmp_path, monkeypatch):
        project = _make_export_project(tmp_path)
        config = json.loads((project / "project.config").read_text(encoding="utf-8"))
        config["pygbag_designer"] = {
            "loading_text": "Booting the engine...",
            "background_color": "#112233",
            "show_progress_bar": False,
        }
        (project / "project.config").write_text(json.dumps(config), encoding="utf-8")

        exporter = WebExporter()
        monkeypatch.setattr(exporter, "_resolve_module_command", lambda mod: ["python", "-m", "pygodide"])
        monkeypatch.setattr(exporter, "_run_cancellable_subprocess", self._fake_pygodide_run())

        from export.builder import WebTemplateRegistry
        registry = WebTemplateRegistry.instance()
        registry.register("test_plugin", "body_bottom", "<div id='plugin-marker'></div>")
        try:
            ctx = exporter.export_with_pygodide(str(project), str(tmp_path / "out_inject"))
        finally:
            registry.unregister("test_plugin")

        index_html = open(
            os.path.join(ctx.metadata["web_dist_path"], "index.html"), encoding="utf-8"
        ).read()
        assert "Booting the engine..." in index_html
        assert "#112233" in index_html
        assert "#pygodide-progress { display: none !important; }" in index_html
        assert "plugin-marker" in index_html

    def test_web_export_with_pygodide_supports_cancel_and_timeout(self, tmp_path, monkeypatch):
        import sys
        project = _make_export_project(tmp_path)
        exporter = WebExporter()

        # Fake pygodide command that sleeps until killed
        monkeypatch.setattr(
            exporter,
            "_resolve_module_command",
            lambda mod: [sys.executable, "-c", "import time,sys; print('started', flush=True); time.sleep(30)"],
        )

        # Verify cancellation terminates subprocess promptly
        timer = threading.Timer(0.3, exporter.cancelled.set)
        timer.start()
        t0 = time.monotonic()
        try:
            with pytest.raises(ExportCancelled):
                exporter.export_with_pygodide(str(project), str(tmp_path / "out_cancel"))
        finally:
            timer.cancel()
        assert time.monotonic() - t0 < 5.0

        # Verify timeout raises RuntimeError with log path
        exporter_timeout = WebExporter()
        monkeypatch.setattr(
            exporter_timeout,
            "_resolve_module_command",
            lambda mod: [sys.executable, "-c", "import time; print('stalled', flush=True); time.sleep(30)"],
        )
        monkeypatch.setenv("AXISPY_PYGODIDE_TIMEOUT", "0.3")
        with pytest.raises(RuntimeError, match="pygodide build timed out"):
            exporter_timeout.export_with_pygodide(str(project), str(tmp_path / "out_timeout"))
