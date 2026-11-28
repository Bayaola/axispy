import json
import os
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
