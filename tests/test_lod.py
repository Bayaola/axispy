import math

from core.components.lod import LODGroupComponent, LODLevel
from core.components.tilemap import TileLayer, TilemapComponent
from core.serializer import SceneSerializer


def _group():
    return LODGroupComponent(
        hysteresis=0.1,
        levels=[
            LODLevel(max_distance=30.0, cast_shadows=True),
            LODLevel(max_distance=80.0, cast_shadows=False, texture_path="low.png"),
            LODLevel(max_distance=math.inf, visible=False),
        ],
    )


def test_lod_select_near_to_far():
    g = _group()
    assert g.select(10.0).max_distance == 30.0
    assert g.select(50.0).max_distance == 80.0
    assert g.select(500.0).visible is False


def test_lod_hysteresis_holds_level():
    g = _group()
    g.select(50.0)  # level 1 (<=80)
    # 82 is past 80 but within 10% hysteresis -> should stay on level 1
    lvl = g.select(82.0)
    assert lvl.max_distance == 80.0
    # well past -> far level
    assert g.select(200.0).visible is False


def test_lod_disabled_returns_none():
    g = LODGroupComponent(enabled=False, levels=[LODLevel(max_distance=10.0)])
    assert g.select(1.0) is None
    g2 = LODGroupComponent(levels=[])
    assert g2.select(1.0) is None


def test_lod_levels_json_roundtrip():
    g = _group()
    g2 = LODGroupComponent()
    g2.levels_json = g.levels_json
    assert len(g2.levels) == 3
    assert g2.levels[1].texture_path == "low.png"
    assert g2.levels[2].visible is False
    assert math.isinf(g2.levels[2].max_distance)


def test_lod_serializer_roundtrip():
    SceneSerializer._ensure_default_component_codecs()
    g = _group()
    data = SceneSerializer._lod_group_to_data(g)
    g2 = SceneSerializer._lod_group_from_data(data)
    assert g2.enabled is True
    assert g2.mode == "distance"
    assert len(g2.levels) == 3
    assert g2.levels[0].cast_shadows is True
    assert g2.levels[1].texture_path == "low.png"
    assert g2.levels[2].visible is False
    assert math.isinf(g2.levels[2].max_distance)


def test_tilelayer_zoom_fields():
    layer = TileLayer(name="Decor", min_zoom=0.5, max_zoom=2.0)
    assert layer.min_zoom == 0.5
    assert layer.max_zoom == 2.0
    tm = TilemapComponent(layers=[layer])
    data = SceneSerializer._tilemap_to_data(tm)
    tm2 = SceneSerializer._tilemap_from_data(data)
    l2 = tm2.layers[0]
    assert l2.min_zoom == 0.5
    assert l2.max_zoom == 2.0


def test_tilelayer_zoom_defaults():
    layer = TileLayer(name="Base")
    assert layer.min_zoom == 0.0
    assert math.isinf(layer.max_zoom)


def test_lod_impostor_roundtrip():
    lvl = LODLevel(max_distance=100.0, impostor=True, texture_path="far.png")
    data = lvl.to_dict()
    assert data["impostor"] is True
    lvl2 = LODLevel.from_dict(data)
    assert lvl2.impostor is True
    assert lvl2.texture_path == "far.png"
    # serializer path
    g = LODGroupComponent(levels=[lvl])
    g2 = SceneSerializer._lod_group_from_data(SceneSerializer._lod_group_to_data(g))
    assert g2.levels[0].impostor is True


def test_screen_size_mode_select_uses_metric():
    # select() is metric-agnostic; mode only changes what the renderer feeds it.
    g = LODGroupComponent(mode="screen_size", levels=[
        LODLevel(max_distance=64.0),
        LODLevel(max_distance=math.inf, visible=False),
    ])
    assert g.select(32.0).max_distance == 64.0   # 32px < 64px threshold
    assert g.select(128.0).visible is False      # 128px > 64px -> far level


def test_billboard_vertices_layout():
    from core.systems.render3d_system import _build_billboard_vertices, _norm_billboard_color
    from core.math3d import Vector3
    verts = _build_billboard_vertices(Vector3(1.0, 2.0, 3.0), 5.0, _norm_billboard_color((255, 0, 0, 255)))
    assert verts.shape == (6, 12)
    assert verts.dtype == __import__("numpy").float32
    # center + size + normalized color
    assert verts[0, 0] == 1.0 and verts[0, 1] == 2.0 and verts[0, 2] == 3.0
    assert verts[0, 7] == 5.0
    assert verts[0, 8] == 1.0 and verts[0, 9] == 0.0 and verts[0, 11] == 1.0
    c = _norm_billboard_color((255, 128, 0))
    assert abs(c[0] - 1.0) < 1e-6 and abs(c[1] - 128 / 255) < 1e-3
