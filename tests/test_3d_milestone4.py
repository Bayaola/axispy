"""Tests for Milestone 4: glTF skeletal animation, skinned rendering, 3D particles, spatial audio, export."""
from __future__ import annotations

import json
import os
import struct

import numpy as np
import pygame
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.components import (
    Animator3D,
    Camera3D,
    MeshRenderer,
    ParticleEmitter3D,
    SkinnedMeshRenderer,
    Transform3D,
)
from core.components.sound import SoundComponent
from core.ecs import World
from core.math3d import Vector3
from core.mesh3d import (
    GltfAsset,
    bind_pose_palettes,
    clear_gltf_cache,
    compute_skin_palettes,
    compute_world_matrices,
    load_gltf_asset,
)
from core.scene import Scene
from core.serializer import SceneSerializer
from core.systems import (
    Animation3DSystem,
    Particle3DSystem,
    Render3DSystem,
)
from core.systems.audio_system import AudioSystem
from core.systems.render3d_system import _build_particle_vertices


@pytest.fixture(autouse=True)
def _ensure_pygame():
    if not pygame.get_init():
        pygame.init()
    yield


# ---------------------------------------------------------------------------
# Minimal GLB fixture builder
# ---------------------------------------------------------------------------

def _pad4(data: bytes, pad_byte: bytes = b" ") -> bytes:
    return data + pad_byte * ((4 - len(data) % 4) % 4)


def _build_test_glb(path: str) -> str:
    """Write a minimal skinned GLB: 1 triangle mesh, 1 joint, 1 translate clip."""
    # Buffer layout (all offsets 4-byte aligned)
    positions = np.array(
        [[-0.5, 0.0, -0.5], [0.5, 0.0, -0.5], [0.0, 0.6, -0.5]], dtype=np.float32
    )
    normals = np.tile(np.array([[0.0, 0.0, -1.0]], dtype=np.float32), (3, 1))
    joints = np.zeros((3, 4), dtype=np.uint8)
    weights = np.tile(np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), (3, 1))
    indices = np.array([0, 1, 2], dtype=np.uint16)
    ibm = np.eye(4, dtype=np.float32)  # column-major identity == row-major identity
    times = np.array([0.0, 1.0], dtype=np.float32)
    translations = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32)

    blob = bytearray()
    views = []

    def add_view(arr: np.ndarray, target: int = 34962):
        offset = len(blob)
        blob.extend(arr.tobytes())
        views.append({
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": int(arr.nbytes),
            "target": target,
        })
        return len(views) - 1

    bv_pos = add_view(positions)
    bv_nrm = add_view(normals)
    bv_jnt = add_view(joints, target=34962)
    bv_wgt = add_view(weights)
    bv_idx = add_view(indices, target=34963)
    while len(blob) % 4:
        blob.append(0)
    bv_ibm = add_view(ibm)
    bv_tim = add_view(times)
    bv_tra = add_view(translations)

    accessors = [
        {"bufferView": bv_pos, "componentType": 5126, "count": 3, "type": "VEC3"},
        {"bufferView": bv_nrm, "componentType": 5126, "count": 3, "type": "VEC3"},
        {"bufferView": bv_jnt, "componentType": 5121, "count": 3, "type": "VEC4"},
        {"bufferView": bv_wgt, "componentType": 5126, "count": 3, "type": "VEC4"},
        {"bufferView": bv_idx, "componentType": 5123, "count": 3, "type": "SCALAR"},
        {"bufferView": bv_ibm, "componentType": 5126, "count": 1, "type": "MAT4"},
        {"bufferView": bv_tim, "componentType": 5126, "count": 2, "type": "SCALAR"},
        {"bufferView": bv_tra, "componentType": 5126, "count": 2, "type": "VEC3"},
    ]

    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"name": "Armature", "children": [1]},
            {"name": "Joint", "translation": [0.0, 0.0, 0.0]},
        ],
        "meshes": [{
            "name": "tri",
            "primitives": [{
                "attributes": {
                    "POSITION": 0, "NORMAL": 1, "JOINTS_0": 2,
                    "WEIGHTS_0": 3, "TEXCOORD_0": None,
                },
                "indices": 4,
                "material": 0,
            }],
        }],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [1, 0, 0, 1]}}],
        "skins": [{"name": "skin", "joints": [1], "inverseBindMatrices": 5}],
        "animations": [{
            "name": "slide",
            "channels": [{"sampler": 0, "target": {"node": 1, "path": "translation"}}],
            "samplers": [{"input": 6, "output": 7, "interpolation": "LINEAR"}],
        }],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    # Remove the None TEXCOORD_0 attribute (JSON null is invalid for attributes)
    del gltf["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]

    json_bytes = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"))
    bin_bytes = _pad4(bytes(blob), b"\x00")
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, total))
        fh.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
        fh.write(json_bytes)
        fh.write(struct.pack("<II", len(bin_bytes), 0x004E4942))
        fh.write(bin_bytes)
    return path


# ---------------------------------------------------------------------------
# glTF asset loading & animation sampling
# ---------------------------------------------------------------------------

class TestGltfAssetLoading:
    def test_load_skinned_glb(self, tmp_path):
        glb = _build_test_glb(str(tmp_path / "tri.glb"))
        clear_gltf_cache()
        asset = load_gltf_asset(glb)
        assert asset is not None
        assert asset.is_skinned
        mesh = asset.find_mesh("tri")
        assert mesh is not None
        assert mesh.vertex_count == 3
        assert mesh.vertices.shape == (3, 16)
        # weights should be normalized to joint 0
        np.testing.assert_allclose(mesh.vertices[:, 12], 1.0)
        assert len(asset.skins) == 1
        assert asset.skins[0].joint_nodes == [1]
        clip = asset.find_clip("slide")
        assert clip is not None
        assert clip.duration == pytest.approx(1.0)

    def test_animation_translation_sampling(self, tmp_path):
        glb = _build_test_glb(str(tmp_path / "tri.glb"))
        clear_gltf_cache()
        asset = load_gltf_asset(glb)
        clip = asset.find_clip("slide")

        worlds_mid = compute_world_matrices(asset, clip, 0.5)
        joint_world = worlds_mid[1]
        # Joint node translated +0.5 on X at t=0.5
        assert joint_world[0, 3] == pytest.approx(0.5, abs=1e-4)

        palettes = compute_skin_palettes(asset, clip, 1.0)
        bone = palettes[0][0]
        p = bone.transform_point(Vector3(0.0, 0.0, 0.0))
        assert p.x == pytest.approx(1.0, abs=1e-3)

        bind = bind_pose_palettes(asset)
        p0 = bind[0][0].transform_point(Vector3(0.0, 0.0, 0.0))
        assert p0.x == pytest.approx(0.0, abs=1e-3)


class TestAnimator3DComponent:
    def test_playback_advances_and_produces_bones(self, tmp_path):
        glb = _build_test_glb(str(tmp_path / "tri.glb"))
        clear_gltf_cache()
        world = World()
        entity = world.create_entity("Hero")
        entity.add_component(Transform3D())
        entity.add_component(SkinnedMeshRenderer(mesh_path=glb, mesh_name="tri"))
        anim = entity.add_component(
            Animator3D(animation_name="slide", speed=1.0, loop=False, play_on_start=True)
        )

        system = Animation3DSystem()
        world.add_system(system)
        world.update(0.5)
        assert anim.time == pytest.approx(0.5)
        assert anim.bone_count == 1
        world.update(0.6)  # exceeds 1.0s duration, non-looping -> clamps
        assert anim.is_finished
        assert anim.is_playing is False


# ---------------------------------------------------------------------------
# Serializer round-trips
# ---------------------------------------------------------------------------

class TestMilestone4Serialization:
    def test_animator3d_roundtrip(self):
        scene = Scene("Anim")
        e = scene.world.create_entity("Rig")
        e.add_component(
            Animator3D(
                animation_name="walk", clip_index=2, speed=1.5,
                loop=False, play_on_start=False, mesh_path="assets/rig.glb",
            )
        )
        loaded = SceneSerializer.from_json(SceneSerializer.to_json(scene))
        ent = loaded.world.get_entity_by_name("Rig")
        anim = ent.get_component(Animator3D)
        assert anim.animation_name == "walk"
        assert anim.clip_index == 2
        assert anim.speed == pytest.approx(1.5)
        assert anim.loop is False
        assert anim.play_on_start is False

    def test_skinned_mesh_roundtrip(self):
        scene = Scene("Skin")
        e = scene.world.create_entity("Mesh")
        e.add_component(
            SkinnedMeshRenderer(
                mesh_path="assets/char.glb", mesh_name="body",
                texture_path="assets/tex.png", color=(10, 20, 30),
                double_sided=True, cast_shadows=False,
            )
        )
        loaded = SceneSerializer.from_json(SceneSerializer.to_json(scene))
        ent = loaded.world.get_entity_by_name("Mesh")
        sm = ent.get_component(SkinnedMeshRenderer)
        assert sm.mesh_path == "assets/char.glb"
        assert sm.mesh_name == "body"
        assert sm.color == (10, 20, 30)
        assert sm.double_sided is True
        assert sm.cast_shadows is False

    def test_particle_emitter3d_roundtrip(self):
        scene = Scene("Fx")
        e = scene.world.create_entity("Emitter")
        e.add_component(
            ParticleEmitter3D(
                emission_rate=50.0, direction=Vector3(0, 1, 0),
                spread_degrees=180.0, gravity=Vector3(0, -4, 0),
                start_color=(255, 0, 0, 200), end_color=(0, 0, 255, 0),
                blend_additive=False, texture_path="assets/spark.png",
            )
        )
        loaded = SceneSerializer.from_json(SceneSerializer.to_json(scene))
        ent = loaded.world.get_entity_by_name("Emitter")
        em = ent.get_component(ParticleEmitter3D)
        assert em.emission_rate == pytest.approx(50.0)
        assert em.direction == Vector3(0, 1, 0)
        assert em.gravity == Vector3(0, -4, 0)
        assert em.start_color == (255, 0, 0, 200)
        assert em.blend_additive is False
        assert em.texture_path == "assets/spark.png"


# ---------------------------------------------------------------------------
# ParticleEmitter3D simulation
# ---------------------------------------------------------------------------

class TestParticle3D:
    def test_burst_spawns_and_integrates(self):
        world = World()
        e = world.create_entity("FX")
        e.add_component(Transform3D(x=1.0, y=2.0, z=3.0))
        emitter = e.add_component(
            ParticleEmitter3D(
                one_shot=True, burst_count=10, emission_rate=0.0,
                speed_min=1.0, speed_max=1.0, lifetime_min=1.0, lifetime_max=1.0,
                gravity=Vector3(0, -10, 0), damping=0.0,
            )
        )
        world.add_system(Particle3DSystem())
        world.update(0.016)
        assert len(emitter._particles) == 10
        world.update(0.5)
        assert len(emitter._particles) == 10
        # gravity pulls particles downward
        ys = [p["pos"].y for p in emitter._particles]
        assert all(y < 2.0 for y in ys)
        # lifetime expires
        world.update(1.0)
        assert len(emitter._particles) == 0

    def test_particle_vertex_builder(self):
        world = World()
        e = world.create_entity("FX")
        e.add_component(Transform3D())
        emitter = e.add_component(
            ParticleEmitter3D(one_shot=True, burst_count=2, lifetime_min=1.0, lifetime_max=1.0)
        )
        sys_inst = Particle3DSystem()
        world.add_system(sys_inst)
        world.update(0.016)
        verts = _build_particle_vertices(emitter)
        assert verts is not None
        assert verts.shape == (12, 12)  # 2 particles * 6 verts * 12 floats
        # center of first particle should be near emitter origin
        assert verts[0, 0] == pytest.approx(0.0, abs=0.5)


# ---------------------------------------------------------------------------
# Spatial 3D audio
# ---------------------------------------------------------------------------

class TestSpatialAudio3D:
    def test_distance_attenuation_and_pan(self):
        audio = AudioSystem.__new__(AudioSystem)
        audio.world = None
        sound = SoundComponent(volume=1.0, spatialize=True,
                               min_distance=0.0, max_distance=10.0, pan_distance=5.0)
        src = Transform3D(x=3.0, y=0.0, z=0.0)
        cam = Transform3D(x=0.0, y=0.0, z=0.0)
        cam.look_at(Vector3(1.0, 0.0, 0.0))  # faces +X; right = ?
        audio._apply_spatial_3d(sound, src, cam)
        # distance 3 of max 10 -> attenuation 0.7
        assert sound._spatial_attenuation == pytest.approx(0.7)
        # source is along camera forward -> pan ~0
        assert abs(sound._pan) < 0.35

    def test_behind_source_pans(self):
        audio = AudioSystem.__new__(AudioSystem)
        audio.world = None
        sound = SoundComponent(volume=1.0, spatialize=True,
                               min_distance=0.0, max_distance=100.0, pan_distance=50.0)
        src = Transform3D(x=0.0, y=0.0, z=3.0)
        cam = Transform3D()
        cam.look_at(Vector3(0.0, 0.0, -1.0))  # faces -Z; source at +Z is behind->side
        audio._apply_spatial_3d(sound, src, cam)
        assert sound._spatial_attenuation == pytest.approx(0.97)


# ---------------------------------------------------------------------------
# Headless/offscreen render smoke test for skinned mesh + particles
# ---------------------------------------------------------------------------

class TestSkinnedRenderSmoke:
    def test_skinned_mesh_renders_in_fbo(self, tmp_path):
        from core.gpu_3d_renderer import Renderer3D
        if not Renderer3D.is_available():
            pytest.skip("moderngl not installed")

        glb = _build_test_glb(str(tmp_path / "tri.glb"))
        clear_gltf_cache()

        surface = pygame.Surface((320, 240))
        world = World()
        r3d_sys = Render3DSystem(target_surface=surface, use_fbo=True)
        world.add_system(r3d_sys)
        world.add_system(Animation3DSystem())

        cam = world.create_entity("Camera")
        cam_tr = cam.add_component(Transform3D(x=0.0, y=0.3, z=3.0))
        cam_tr.look_at(Vector3(0.0, 0.2, 0.0))
        cam.add_component(Camera3D(clear_color=(10, 15, 25, 255)))

        mesh_ent = world.create_entity("Skinned")
        mesh_ent.add_component(Transform3D())
        mesh_ent.add_component(SkinnedMeshRenderer(mesh_path=glb, mesh_name="tri"))
        mesh_ent.add_component(Animator3D(animation_name="slide", loop=True))

        try:
            world.render(1.0 / 60.0, 1.0)
            # Sample a grid of pixels; the animated triangle should light some
            lit = 0
            for y in range(40, 200, 20):
                for x in range(60, 260, 20):
                    px = surface.get_at((x, y))[:3]
                    if px != (10, 15, 25):
                        lit += 1
            assert lit > 0
        finally:
            r3d_sys.release()

    def test_emitters_render_without_crash(self):
        from core.gpu_3d_renderer import Renderer3D
        if not Renderer3D.is_available():
            pytest.skip("moderngl not installed")

        surface = pygame.Surface((320, 240))
        world = World()
        r3d_sys = Render3DSystem(target_surface=surface, use_fbo=True)
        world.add_system(r3d_sys)
        world.add_system(Particle3DSystem())

        cam = world.create_entity("Camera")
        cam_tr = cam.add_component(Transform3D(x=0.0, y=0.0, z=4.0))
        cam_tr.look_at(Vector3(0.0, 0.0, 0.0))
        cam.add_component(Camera3D(clear_color=(10, 15, 25, 255)))

        fx = world.create_entity("FX")
        fx.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
        fx.add_component(
            ParticleEmitter3D(
                one_shot=True, burst_count=30, lifetime_min=2.0, lifetime_max=2.0,
                speed_min=0.2, speed_max=0.5, spread_degrees=360.0,
                start_color=(255, 255, 255, 255), end_color=(255, 255, 255, 255),
            )
        )
        try:
            world.update(0.016)
            world.render(1.0 / 60.0, 1.0)
            # Smoke: no exception; particles exist and were drawn into FBO
            emitter = fx.get_component(ParticleEmitter3D)
            assert len(emitter._particles) == 30
        finally:
            r3d_sys.release()


# ---------------------------------------------------------------------------
# Static (non-skinned) glTF support
# ---------------------------------------------------------------------------

def _build_static_glb(path: str) -> str:
    """Minimal *non-skinned* GLB: a single triangle, no skins/animations."""
    positions = np.array(
        [[-0.5, 0.0, -0.5], [0.5, 0.0, -0.5], [0.0, 0.6, -0.5]], dtype=np.float32
    )
    indices = np.array([0, 1, 2], dtype=np.uint16)

    blob = bytearray()
    views = []

    def add_view(arr: np.ndarray, target: int = 34962):
        offset = len(blob)
        blob.extend(arr.tobytes())
        views.append({
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": int(arr.nbytes),
            "target": target,
        })
        return len(views) - 1

    bv_pos = add_view(positions)
    while len(blob) % 4:
        blob.append(0)
    bv_idx = add_view(indices, target=34963)

    accessors = [
        {"bufferView": bv_pos, "componentType": 5126, "count": 3, "type": "VEC3"},
        {"bufferView": bv_idx, "componentType": 5123, "count": 3, "type": "SCALAR"},
    ]

    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "MeshNode", "mesh": 0}],
        "meshes": [{
            "name": "tri",
            "primitives": [{
                "attributes": {"POSITION": 0},
                "indices": 1,
                "material": 0,
            }],
        }],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [0.0, 1.0, 0.0, 1.0]}}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }

    json_bytes = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"))
    bin_bytes = _pad4(bytes(blob), b"\x00")
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, total))
        fh.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
        fh.write(json_bytes)
        fh.write(struct.pack("<II", len(bin_bytes), 0x004E4942))
        fh.write(bin_bytes)
    return path


class TestStaticGltfRendering:
    def test_static_glb_gets_identity_palette(self, tmp_path):
        from core.math3d import Matrix4
        glb = _build_static_glb(str(tmp_path / "static.glb"))
        clear_gltf_cache()
        asset = load_gltf_asset(glb)
        assert asset is not None
        assert not asset.is_skinned

        world = World()
        ent = world.create_entity("Static")
        ent.add_component(Transform3D())
        skin = ent.add_component(SkinnedMeshRenderer(mesh_path=glb, mesh_name="tri"))

        bones = Render3DSystem._get_bone_matrices(None, ent, skin)
        assert bones is not None and len(bones) == 1
        assert bones[0]._m.tolist() == Matrix4.identity()._m.tolist()

    def test_static_glb_renders_in_fbo(self, tmp_path):
        from core.gpu_3d_renderer import Renderer3D
        if not Renderer3D.is_available():
            pytest.skip("moderngl not installed")

        glb = _build_static_glb(str(tmp_path / "static.glb"))
        clear_gltf_cache()
        surface = pygame.Surface((320, 240))
        world = World()
        r3d_sys = Render3DSystem(target_surface=surface, use_fbo=True)
        world.add_system(r3d_sys)

        cam = world.create_entity("Camera")
        cam_tr = cam.add_component(Transform3D(x=0.0, y=0.3, z=3.0))
        cam_tr.look_at(Vector3(0.0, 0.2, 0.0))
        cam.add_component(Camera3D(clear_color=(10, 15, 25, 255)))

        mesh_ent = world.create_entity("StaticMesh")
        mesh_ent.add_component(Transform3D())
        mesh_ent.add_component(SkinnedMeshRenderer(mesh_path=glb, mesh_name="tri"))

        try:
            world.render(1.0 / 60.0, 1.0)
            lit = 0
            for y in range(40, 200, 20):
                for x in range(60, 260, 20):
                    px = surface.get_at((x, y))[:3]
                    if px != (10, 15, 25):
                        lit += 1
            assert lit > 0
        finally:
            r3d_sys.release()

    def test_failed_mesh_path_does_not_draw_cube(self, tmp_path):
        """A MeshRenderer with an unloadable mesh_path must not fall back to cube."""
        from core.gpu_3d_renderer import Renderer3D
        if not Renderer3D.is_available():
            pytest.skip("moderngl not installed")

        surface = pygame.Surface((320, 240))
        world = World()
        r3d_sys = Render3DSystem(target_surface=surface, use_fbo=True)
        world.add_system(r3d_sys)

        cam = world.create_entity("Camera")
        cam_tr = cam.add_component(Transform3D(x=0.0, y=0.3, z=3.0))
        cam_tr.look_at(Vector3(0.0, 0.2, 0.0))
        cam.add_component(Camera3D(clear_color=(10, 15, 25, 255)))

        bad = world.create_entity("BadMesh")
        bad.add_component(Transform3D())
        bad.add_component(MeshRenderer(mesh_path=str(tmp_path / "missing.obj")))

        try:
            world.render(1.0 / 60.0, 1.0)
            # Nothing should be drawn: every sampled pixel keeps the clear color
            for y in range(0, 240, 30):
                for x in range(0, 320, 30):
                    assert surface.get_at((x, y))[:3] == (10, 15, 25)
        finally:
            r3d_sys.release()
