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

    def test_web_export_with_pygbag_passes_local_icon_and_no_opt(self, tmp_path, monkeypatch):
        project = _make_export_project(tmp_path)
        out_dir = tmp_path / "out_pygbag"
        exporter = WebExporter()

        monkeypatch.setattr(exporter, "_resolve_module_command", lambda mod: ["python", "-m", "pygbag"])
        monkeypatch.setenv("AXISPY_CDN_SKIP", "1")
        captured = {}

        def _fake_run(args, cwd, env, context, timeout=None):
            captured["args"] = list(args)
            captured["cwd"] = cwd
            captured["timeout"] = timeout
            web_build = os.path.join(context.output_path, "build", "web")
            os.makedirs(web_build, exist_ok=True)
            with open(os.path.join(web_build, "index.html"), "w", encoding="utf-8") as f:
                f.write("<html></html>")
            return 0, "ok"

        monkeypatch.setattr(exporter, "_run_cancellable_subprocess", _fake_run)
        ctx = exporter.export_with_pygbag(str(project), str(out_dir))

        args = captured["args"]
        assert "--build" in args
        assert "--no_opt" in args
        assert "--cdn" in args
        cdn_arg = args[args.index("--cdn") + 1]
        assert cdn_arg == "./cdn/0.9.3/"
        assert "--icon" in args
        icon_arg = args[args.index("--icon") + 1]
        assert os.path.isfile(icon_arg)
        assert "--template" in args
        tmpl_arg = args[args.index("--template") + 1]
        assert os.path.isfile(tmpl_arg)
        assert os.path.isfile(os.path.join(ctx.metadata["web_dist_path"], "index.html"))

    def test_web_export_with_pygbag_supports_cancel_and_timeout(self, tmp_path, monkeypatch):
        import sys
        project = _make_export_project(tmp_path)
        exporter = WebExporter()
        monkeypatch.setenv("AXISPY_CDN_SKIP", "1")

        # Fake pygbag command that sleeps until killed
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
                exporter.export_with_pygbag(str(project), str(tmp_path / "out_cancel"))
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
        monkeypatch.setenv("AXISPY_PYGBAG_TIMEOUT", "0.3")
        with pytest.raises(RuntimeError, match="pygbag build timed out"):
            exporter_timeout.export_with_pygbag(str(project), str(tmp_path / "out_timeout"))


    def test_bundle_cdn_runtime_downloads_manifest_and_skips_cached(self, tmp_path, monkeypatch):
        """_bundle_cdn_runtime creates the cdn directory tree and downloads all manifest files."""
        from unittest.mock import patch, MagicMock
        import io

        exporter = WebExporter()
        web_build = tmp_path / "build" / "web"
        web_build.mkdir(parents=True)
        # Isolate the global CDN cache so tests don't read/write the real one.
        monkeypatch.setenv("AXISPY_CDN_CACHE", str(tmp_path / "cdn_cache"))

        downloaded_urls = []

        def _fake_urlopen(req, timeout=None):
            url = req.full_url if hasattr(req, 'full_url') else str(req)
            downloaded_urls.append(url)
            resp = MagicMock()
            resp.read.return_value = b"fake-content-" + url.encode()[-20:]
            resp.__enter__ = lambda s: io.BytesIO(b"fake-content-" + url.encode()[-20:])
            resp.__exit__ = lambda s, *a: None
            return resp

        with patch("urllib.request.urlopen", _fake_urlopen):
            cdn_root = exporter._bundle_cdn_runtime(str(web_build))

        # Verify cdn_root points to the right place
        assert cdn_root.endswith(os.path.join("cdn", "0.9.3"))
        assert os.path.isdir(cdn_root)

        # Verify key files exist
        assert os.path.isfile(os.path.join(cdn_root, "pythons.js"))
        assert os.path.isfile(os.path.join(cdn_root, "cpython312", "main.wasm"))
        assert os.path.isfile(os.path.join(cdn_root, "cpython312", "main.js"))
        assert os.path.isfile(os.path.join(cdn_root, "cpython312", "main.data"))

        # vt.js and xterm files should be one level up (in cdn/)
        cdn_parent = os.path.dirname(cdn_root)  # cdn/
        assert os.path.isfile(os.path.join(cdn_parent, "vt.js"))
        assert os.path.isfile(os.path.join(cdn_parent, "vtx.js"))
        assert os.path.isfile(os.path.join(cdn_parent, "vt", "xterm.js"))

        # Package index and wheel should also be in cdn/
        assert os.path.isfile(os.path.join(cdn_parent, "index-0.9.3-cp312.json"))
        assert os.path.isdir(os.path.join(cdn_parent, "cp312"))

        # All manifest entries should have been downloaded
        assert len(downloaded_urls) == len(exporter._CDN_MANIFEST)

        # Second call should skip all files (already cached)
        downloaded_urls.clear()
        with patch("urllib.request.urlopen", _fake_urlopen):
            exporter._bundle_cdn_runtime(str(web_build))
        assert len(downloaded_urls) == 0, "Cached files should be skipped"
