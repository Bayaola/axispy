import json
import os
import pygame
import pytest

from core.resources import ResourceManager


def _make_solid_png(path: str, size: tuple[int, int], color: tuple[int, int, int, int]):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    surf = pygame.Surface(size, pygame.SRCALPHA, 32)
    surf.fill(color)
    pygame.image.save(surf, path)


@pytest.fixture
def isolated_resources():
    snap = ResourceManager.snapshot()
    ResourceManager.clear()
    ResourceManager._atlas_entries.clear()
    ResourceManager._atlas_enabled = False
    ResourceManager._base_path = ""
    ResourceManager._headless = False
    yield ResourceManager
    ResourceManager.restore(snap)


class TestMultiPageSpriteAtlas:
    def test_multi_page_atlas_splits_sprites_across_pages_and_loads_correctly(
        self, tmp_path, isolated_resources
    ):
        project = tmp_path / "proj"
        images = project / "assets" / "images"
        colors = [
            (255, 0, 0, 255),
            (0, 255, 0, 255),
            (0, 0, 255, 255),
            (255, 255, 0, 255),
            (255, 0, 255, 255),
        ]
        for idx, color in enumerate(colors):
            _make_solid_png(str(images / f"sprite_{idx}.png"), (40, 40), color)

        isolated_resources._base_path = str(project)
        ok = isolated_resources.build_sprite_atlas_if_needed(force=True, max_size=64, padding=2)
        assert ok is True

        manifest_path = project / "assets" / ".atlas" / "sprites_atlas.json"
        assert manifest_path.exists()
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert len(manifest["pages"]) >= 3
        for rel_page in manifest["pages"]:
            assert (project / rel_page).exists()

        assert isolated_resources.load_sprite_atlas_manifest() is True
        assert isolated_resources._atlas_enabled is True

        for idx, expected_color in enumerate(colors):
            surf = isolated_resources.load_image(f"assets/images/sprite_{idx}.png")
            assert surf is not None
            assert surf.get_size() == (40, 40)
            assert surf.get_at((10, 10))[:3] == expected_color[:3]

    def test_oversized_sprite_is_skipped_and_falls_back_to_raw_image(
        self, tmp_path, isolated_resources
    ):
        project = tmp_path / "proj"
        images = project / "assets" / "images"
        _make_solid_png(str(images / "small.png"), (24, 24), (10, 200, 30, 255))
        _make_solid_png(str(images / "giant.png"), (200, 200), (220, 40, 40, 255))

        isolated_resources._base_path = str(project)
        ok = isolated_resources.build_sprite_atlas_if_needed(force=True, max_size=64, padding=2)
        assert ok is True

        manifest = json.loads((project / "assets" / ".atlas" / "sprites_atlas.json").read_text(encoding="utf-8"))
        assert "assets/images/small.png" in manifest["sprites"]
        assert "assets/images/giant.png" not in manifest["sprites"]
        assert "assets/images/giant.png" in manifest["skipped"]

        assert isolated_resources.load_sprite_atlas_manifest() is True
        small_surf = isolated_resources.load_image("assets/images/small.png")
        giant_surf = isolated_resources.load_image("assets/images/giant.png")
        assert small_surf.get_size() == (24, 24)
        assert giant_surf.get_size() == (200, 200)
        assert giant_surf.get_at((50, 50))[:3] == (220, 40, 40)

    def test_rebuild_removes_stale_extra_pages_and_supports_legacy_single_page_manifest(
        self, tmp_path, isolated_resources
    ):
        project = tmp_path / "proj"
        atlas_dir = project / "assets" / ".atlas"
        atlas_dir.mkdir(parents=True, exist_ok=True)
        # Legacy single-page manifest
        legacy_png = atlas_dir / "sprites_atlas.png"
        _make_solid_png(str(legacy_png), (32, 32), (12, 34, 56, 255))
        (atlas_dir / "sprites_atlas.json").write_text(
            json.dumps({
                "atlas_image": "assets/.atlas/sprites_atlas.png",
                "sprites": {"assets/images/legacy.png": {"x": 2, "y": 2, "w": 16, "h": 16}},
            }),
            encoding="utf-8",
        )
        isolated_resources._base_path = str(project)
        assert isolated_resources.load_sprite_atlas_manifest() is True
        legacy_surf = isolated_resources.load_image("assets/images/legacy.png")
        assert legacy_surf.get_at((4, 4))[:3] == (12, 34, 56)

        # Now rebuild with real image that fits on single numbered page -> stale sprites_atlas.png removed
        isolated_resources.clear()
        _make_solid_png(str(project / "assets" / "images" / "one.png"), (20, 20), (99, 88, 77, 255))
        assert isolated_resources.build_sprite_atlas_if_needed(force=True, max_size=64, padding=2) is True
        assert not legacy_png.exists()
        assert (atlas_dir / "sprites_atlas_0.png").exists()

    def test_unload_unused_prunes_stale_spritesheet_frames(self, tmp_path, isolated_resources):
        project = tmp_path / "proj"
        sheet_a = str(project / "assets" / "images" / "a.png")
        sheet_b = str(project / "assets" / "images" / "b.png")
        _make_solid_png(sheet_a, (32, 16), (255, 0, 0, 255))
        _make_solid_png(sheet_b, (32, 16), (0, 255, 0, 255))

        isolated_resources._base_path = str(project)
        assert len(isolated_resources.slice_spritesheet("assets/images/a.png", 16, 16)) == 2
        assert len(isolated_resources.slice_spritesheet("assets/images/b.png", 16, 16)) == 2

        isolated_resources.unload_unused(used_image_paths={"assets/images/a.png"})
        assert "assets/images/a.png" in isolated_resources._images
        assert "assets/images/b.png" not in isolated_resources._images
        remaining_sheets = {ck[0] for ck in isolated_resources._spritesheet_frames}
        assert remaining_sheets == {"assets/images/a.png"}

    def test_load_raw_image_normalizes_bgra_without_display_mode(self, tmp_path, isolated_resources):
        if pygame.display.get_init():
            pygame.display.quit()
        img_path = str(tmp_path / "sample.png")
        _make_solid_png(img_path, (24, 24), (12, 180, 240, 200))

        loaded = isolated_resources.load_image(img_path)
        assert loaded is not None
        assert loaded.get_bitsize() == 32
        assert loaded.get_masks() == ResourceManager._NATIVE_BGRA_MASKS
        assert loaded.get_at((5, 5)) == (12, 180, 240, 200)
