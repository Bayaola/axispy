"""glTF/GLB asset loading: skinned meshes, materials, and animation clips.

Uses pygltflib for container parsing and numpy for accessor decoding.
Skinned vertex layout (interleaved float32, 16 components per vertex):
    position xyz | normal xyz | uv uv | joint indices xyzw | weights xyzw
"""
from __future__ import annotations

import base64
import io
import os
from collections import OrderedDict
from urllib.parse import unquote

import numpy as np

from core.logger import get_logger
from core.math3d import Matrix4, Quaternion, Vector3

try:
    from pygltflib import GLTF2
except Exception:  # pragma: no cover - optional dependency guard
    GLTF2 = None

_mesh3d_logger = get_logger("mesh3d")

_CTYPES = {
    5120: np.int8,
    5121: np.uint8,
    5122: np.int16,
    5123: np.uint16,
    5125: np.uint32,
    5126: np.float32,
}
_TTYPES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}

MAX_SKIN_BONES = 256
VERTEX_STRIDE = 16

_asset_cache: "OrderedDict[str, GltfAsset]" = OrderedDict()
_ASSET_CACHE_LIMIT = 32


def _linear_to_srgb(c: float) -> float:
    c = max(0.0, min(1.0, float(c)))
    if c <= 0.0031308:
        return 12.92 * c
    return min(1.0, 1.055 * (c ** (1.0 / 2.4)) - 0.055)


class GltfMeshData:
    """Decoded mesh primitive: interleaved skinned vertex array + material info."""

    __slots__ = (
        "name", "key", "vertices", "vertex_count", "triangle_count",
        "texture", "base_color_factor", "double_sided",
        "alpha_mode", "alpha_cutoff", "unlit",
    )

    def __init__(
        self,
        name: str,
        vertices: np.ndarray,
        texture=None,
        *,
        key: str | None = None,
        base_color_factor: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
        double_sided: bool = False,
        alpha_mode: str = "OPAQUE",
        alpha_cutoff: float = 0.5,
        unlit: bool = False,
    ):
        self.name = name
        self.key = key if key is not None else name
        self.vertices = vertices
        self.vertex_count = int(vertices.shape[0]) if vertices is not None else 0
        self.triangle_count = self.vertex_count // 3
        self.texture = texture
        self.base_color_factor = tuple(float(v) for v in base_color_factor[:4])
        self.double_sided = bool(double_sided)
        self.alpha_mode = str(alpha_mode or "OPAQUE").upper()
        self.alpha_cutoff = float(alpha_cutoff if alpha_cutoff is not None else 0.5)
        self.unlit = bool(unlit)


class GltfSkin:
    """Skin binding: joint node indices and inverse bind matrices (row-major np)."""

    __slots__ = ("joint_nodes", "inv_binds", "name")

    def __init__(self, joint_nodes: list[int], inv_binds: np.ndarray, name: str = ""):
        self.joint_nodes = list(joint_nodes)
        self.inv_binds = inv_binds  # (J, 4, 4) float64 row-major
        self.name = name


class GltfClip:
    """Animation clip: per-node sampled tracks {node_index: {path: (times, values)}}."""

    __slots__ = ("name", "duration", "tracks")

    def __init__(self, name: str, duration: float, tracks: dict):
        self.name = name
        self.duration = float(duration)
        self.tracks = tracks  # {node_idx: {"translation": (times, vals), ...}}


class GltfAsset:
    """Fully decoded glTF asset: meshes, skins, node hierarchy, animations."""

    __slots__ = (
        "path", "meshes", "mesh_primitives", "mesh_nodes", "skins", "clips",
        "node_names", "node_parents", "node_order",
        "node_pos", "node_rot", "node_scale", "node_local_mats",
        "bind_world_mats",
    )

    def __init__(self, path: str):
        self.path = path
        self.meshes: "OrderedDict[str, GltfMeshData]" = OrderedDict()
        self.mesh_primitives: list[list[GltfMeshData]] = []
        self.mesh_nodes: list[tuple[int, int, int | None]] = []
        self.skins: list[GltfSkin] = []
        self.clips: list[GltfClip] = []
        self.node_names: list[str] = []
        self.node_parents: list[int] = []
        self.node_order: list[int] = []
        self.node_pos: list[np.ndarray] = []
        self.node_rot: list[np.ndarray] = []
        self.node_scale: list[np.ndarray] = []
        self.node_local_mats: list[np.ndarray] = []
        self.bind_world_mats: list[np.ndarray] = []

    @property
    def is_skinned(self) -> bool:
        if not self.skins or not any(m.vertex_count > 0 for m in self.meshes.values()):
            return False
        if self.mesh_nodes:
            return any(skin_idx is not None for _, _, skin_idx in self.mesh_nodes)
        return True

    def find_mesh(self, mesh_name: str | None = None) -> GltfMeshData | None:
        if mesh_name:
            mesh = self.meshes.get(mesh_name)
            if mesh is not None:
                return mesh
            # Fall back to matching original name or primitive 0 of a multi-primitive mesh.
            for mdata in self.meshes.values():
                if mdata.name == mesh_name or mdata.name.startswith(f"{mesh_name}__prim"):
                    return mdata
        return next(iter(self.meshes.values()), None)

    def find_mesh_primitives(self, mesh_name: str | None = None) -> list[GltfMeshData]:
        """Return all primitive chunks belonging to a glTF mesh.

        Multi-material glTF meshes are split into one GltfMeshData per primitive
        (named "<name>" for prim 0 and "<name>__prim<index>" for the rest).
        This returns them in primitive order. When *mesh_name* is None the first
        mesh's primitives are returned.
        """
        if mesh_name:
            exact = self.meshes.get(mesh_name)
            if exact is not None and "__prim" not in exact.name:
                # Base name: collect prim 0 (exact) + subsequent primitives.
                result = [exact]
                i = 1
                while True:
                    sub = self.meshes.get(f"{mesh_name}__prim{i}")
                    if sub is None:
                        break
                    result.append(sub)
                    i += 1
                return result
            if exact is not None:
                return [exact]
            # Match by base name across disambiguated meshes
            matched = [
                m for m in self.meshes.values()
                if m.name == mesh_name or m.name.startswith(f"{mesh_name}__prim")
            ]
            return matched
        first = next(iter(self.meshes.values()), None)
        if first is None:
            return []
        return self.find_mesh_primitives(first.name.split("__prim")[0])

    def iter_render_instances(
        self, mesh_name: str | None = None
    ) -> list[tuple[int | None, int | None, GltfMeshData]]:
        """Return ``(node_index, skin_index, GltfMeshData)`` items to render.

        When *mesh_name* is None, all mesh-bearing nodes in the active scene are
        returned (or all meshes when the glTF defines no mesh nodes). When
        *mesh_name* is given, only matching meshes/nodes are returned.
        """
        if self.mesh_nodes:
            items: list[tuple[int | None, int | None, GltfMeshData]] = []
            for node_idx, mesh_idx, skin_idx in self.mesh_nodes:
                if mesh_idx < 0 or mesh_idx >= len(self.mesh_primitives):
                    continue
                prims = self.mesh_primitives[mesh_idx]
                node_nm = self.node_names[node_idx] if node_idx < len(self.node_names) else ""
                for prim in prims:
                    if mesh_name:
                        base = prim.name.split("__prim")[0]
                        if (
                            prim.key != mesh_name
                            and prim.name != mesh_name
                            and base != mesh_name
                            and node_nm != mesh_name
                        ):
                            continue
                    items.append((node_idx, skin_idx, prim))
            if items or mesh_name is None:
                return items

        # Fallback when glTF has no mesh-bearing nodes (e.g. minimal synthetic GLBs)
        skin_idx = 0 if self.is_skinned else None
        prims = self.find_mesh_primitives(mesh_name) if mesh_name else list(self.meshes.values())
        return [(None, skin_idx, prim) for prim in prims]

    def get_pick_triangles(self, mesh_name: str | None = None) -> np.ndarray | None:
        """Return asset-local (T, 3, 3) float64 pick triangles across active mesh nodes."""
        chunks: list[np.ndarray] = []
        worlds = self.bind_world_mats
        for node_idx, skin_idx, prim in self.iter_render_instances(mesh_name):
            if prim.vertices is None or prim.vertex_count < 3:
                continue
            pts = prim.vertices[:, 0:3].astype(np.float64)
            if skin_idx is None and node_idx is not None and node_idx < len(worlds):
                m = worlds[node_idx]
                pts = pts @ m[:3, :3].T + m[:3, 3]
            tris = pts.reshape(-1, 3, 3)
            if tris.shape[0] > 0:
                chunks.append(tris)
        if not chunks:
            return None
        return np.concatenate(chunks, axis=0) if len(chunks) > 1 else chunks[0]

    def find_clip(self, name: str | None = None, index: int = 0) -> GltfClip | None:
        if not self.clips:
            return None
        if name:
            for clip in self.clips:
                if clip.name == name:
                    return clip
            return None
        if 0 <= index < len(self.clips):
            return self.clips[index]
        return self.clips[0]


def _resolve_uri_path(base_dir: str, uri: str) -> str:
    """Resolve a glTF URI relative to base_dir, handling URL-encoded characters."""
    rel = uri.replace("/", os.sep)
    path = rel if os.path.isabs(rel) else os.path.join(base_dir, rel)
    if os.path.isfile(path):
        return path
    decoded = unquote(uri).replace("/", os.sep)
    alt = decoded if os.path.isabs(decoded) else os.path.join(base_dir, decoded)
    return alt if os.path.isfile(alt) else path


def _buffer_bytes(gltf, buffer_index: int, base_dir: str) -> bytes:
    buffers = getattr(gltf, "buffers", None) or []
    if buffer_index < 0 or buffer_index >= len(buffers):
        return b""
    buf = buffers[buffer_index]
    uri = getattr(buf, "uri", None)
    # Cache decoded buffer bytes on the gltf object: accessors share buffers,
    # and re-reading the whole .bin per accessor dominates load time.
    cache = getattr(gltf, "_axispy_buf_cache", None)
    if cache is None:
        cache = {}
        try:
            gltf._axispy_buf_cache = cache
        except Exception:
            pass
    cache_key = ("uri", uri) if uri else ("blob", buffer_index)
    if cache_key in cache:
        return cache[cache_key]
    data = b""
    if uri:
        if uri.startswith("data:"):
            try:
                _, _, payload = uri.partition(",")
                data = base64.b64decode(payload)
            except Exception:
                data = b""
        else:
            path = _resolve_uri_path(base_dir, uri)
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                data = b""
    else:
        try:
            blob = gltf.binary_blob()
            data = bytes(blob) if blob else b""
        except Exception:
            data = b""
    cache[cache_key] = data
    return data


def _accessor_array(gltf, accessor_index, base_dir: str) -> np.ndarray | None:
    """Decode a glTF accessor into a float64 (count, components) numpy array."""
    accessors = getattr(gltf, "accessors", None) or []
    if accessor_index is None or accessor_index < 0 or accessor_index >= len(accessors):
        return None
    acc = accessors[accessor_index]
    comp_count = _TTYPES.get(str(getattr(acc, "type", "SCALAR")), 1)
    dtype = np.dtype(_CTYPES.get(int(getattr(acc, "componentType", 5126)), np.float32))
    count = int(getattr(acc, "count", 0) or 0)
    if count <= 0:
        return np.zeros((0, comp_count), dtype=np.float64)

    bv_index = getattr(acc, "bufferView", None)
    if bv_index is None:
        return np.zeros((count, comp_count), dtype=np.float64)
    views = getattr(gltf, "bufferViews", None) or []
    if bv_index >= len(views):
        return None
    bv = views[bv_index]
    raw = _buffer_bytes(gltf, int(getattr(bv, "buffer", 0) or 0), base_dir)
    start = int(getattr(bv, "byteOffset", 0) or 0) + int(getattr(acc, "byteOffset", 0) or 0)
    stride = int(getattr(bv, "byteStride", 0) or 0)
    itemsize = dtype.itemsize * comp_count

    if stride and stride != itemsize:
        needed = start + (count - 1) * stride + itemsize
        if needed > len(raw):
            return None
        view = np.lib.stride_tricks.as_strided(
            np.frombuffer(raw, dtype=dtype, offset=start),
            shape=(count, comp_count),
            strides=(stride, dtype.itemsize),
        )
        out = view.astype(np.float64)
    else:
        if start + count * itemsize > len(raw):
            return None
        arr = np.frombuffer(raw, dtype=dtype, count=count * comp_count, offset=start)
        out = arr.reshape(count, comp_count).astype(np.float64)

    if getattr(acc, "normalized", False) and dtype.kind in "iu":
        info = np.iinfo(dtype)
        if info.min < 0:
            out = np.clip(out / float(info.max), -1.0, 1.0)
        else:
            out = out / float(info.max)
    return out


def _image_surface(gltf, image_index: int, base_dir: str):
    """Decode a glTF image (embedded bufferView or URI) to a pygame.Surface."""
    img_cache = getattr(gltf, "_axispy_img_cache", None)
    if img_cache is None:
        img_cache = {}
        try:
            gltf._axispy_img_cache = img_cache
        except Exception:
            pass
    if image_index in img_cache:
        return img_cache[image_index]

    try:
        import pygame
    except Exception:
        return None
    images = getattr(gltf, "images", None) or []
    if image_index < 0 or image_index >= len(images):
        return None
    img = images[image_index]
    data = None
    uri = getattr(img, "uri", None)
    if uri:
        if uri.startswith("data:"):
            try:
                _, _, payload = uri.partition(",")
                data = base64.b64decode(payload)
            except Exception:
                img_cache[image_index] = None
                return None
        else:
            path = _resolve_uri_path(base_dir, uri)
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                img_cache[image_index] = None
                return None
    else:
        bv_index = getattr(img, "bufferView", None)
        if bv_index is not None:
            views = getattr(gltf, "bufferViews", None) or []
            if bv_index < len(views):
                bv = views[bv_index]
                raw = _buffer_bytes(gltf, int(getattr(bv, "buffer", 0) or 0), base_dir)
                off = int(getattr(bv, "byteOffset", 0) or 0)
                length = int(getattr(bv, "byteLength", 0) or len(raw))
                data = raw[off:off + length]
    if not data:
        img_cache[image_index] = None
        return None
    try:
        surface = pygame.image.load(io.BytesIO(data))
        try:
            surface = surface.convert_alpha()
        except Exception:
            pass
        img_cache[image_index] = surface
        return surface
    except Exception:
        img_cache[image_index] = None
        return None


def _extract_material(gltf, material_index, base_dir: str) -> tuple:
    """Return (surface, tex_coord, base_color_srgb_rgba, double_sided, alpha_mode, alpha_cutoff, unlit)."""
    materials = getattr(gltf, "materials", None) or []
    if material_index is None or material_index < 0 or material_index >= len(materials):
        return (None, 0, (1.0, 1.0, 1.0, 1.0), False, "OPAQUE", 0.5, False)
    mat = materials[material_index]
    ext = getattr(mat, "extensions", None) or {}
    if isinstance(ext, dict):
        sg = ext.get("KHR_materials_pbrSpecularGlossiness")
        unlit = "KHR_materials_unlit" in ext
    else:
        sg = getattr(ext, "KHR_materials_pbrSpecularGlossiness", None)
        unlit = getattr(ext, "KHR_materials_unlit", None) is not None

    pbr = getattr(mat, "pbrMetallicRoughness", None)
    bct = getattr(pbr, "baseColorTexture", None) if pbr is not None else None
    tex_index = getattr(bct, "index", None) if bct is not None else getattr(mat, "baseColorTexture", None)
    tex_coord = getattr(bct, "texCoord", None) if bct is not None else 0
    if isinstance(tex_index, dict):
        tex_coord = tex_index.get("texCoord", 0)
        tex_index = tex_index.get("index")
    if tex_index is None and sg is not None:
        diffuse = sg.get("diffuseTexture") if isinstance(sg, dict) else getattr(sg, "diffuseTexture", None)
        if isinstance(diffuse, dict):
            tex_index = diffuse.get("index")
            tex_coord = diffuse.get("texCoord", 0)
        elif diffuse is not None:
            tex_index = getattr(diffuse, "index", None)
            tex_coord = getattr(diffuse, "texCoord", 0)
    tex_coord = int(tex_coord or 0)

    raw_factor = getattr(pbr, "baseColorFactor", None) if pbr is not None else None
    if raw_factor is None and sg is not None:
        raw_factor = sg.get("diffuseFactor") if isinstance(sg, dict) else getattr(sg, "diffuseFactor", None)
    if raw_factor is not None and len(raw_factor) >= 4:
        bcf = (
            _linear_to_srgb(raw_factor[0]),
            _linear_to_srgb(raw_factor[1]),
            _linear_to_srgb(raw_factor[2]),
            max(0.0, min(1.0, float(raw_factor[3]))),
        )
    else:
        bcf = (1.0, 1.0, 1.0, 1.0)

    double_sided = bool(getattr(mat, "doubleSided", False))
    alpha_mode = str(getattr(mat, "alphaMode", None) or "OPAQUE").upper()
    alpha_cutoff = float(getattr(mat, "alphaCutoff", None) if getattr(mat, "alphaCutoff", None) is not None else 0.5)

    surface = None
    if tex_index is not None:
        textures = getattr(gltf, "textures", None) or []
        if 0 <= tex_index < len(textures):
            source = getattr(textures[tex_index], "source", None)
            if source is not None:
                surface = _image_surface(gltf, int(source), base_dir)
    return (surface, tex_coord, bcf, double_sided, alpha_mode, alpha_cutoff, unlit)


def _material_texture(gltf, material_index, base_dir: str):
    """Resolve a material's baseColorTexture to a pygame.Surface (or None)."""
    return _extract_material(gltf, material_index, base_dir)[0]


def _primitive_vertices(gltf, prim, base_dir: str, tex_coord_index: int = 0) -> np.ndarray | None:
    """Decode one mesh primitive into the interleaved skinned vertex layout."""
    mode = getattr(prim, "mode", None)
    mode = 4 if mode is None else int(mode)
    if mode not in (4, 5, 6):
        return None

    attrs = getattr(prim, "attributes", None)
    if attrs is None or getattr(attrs, "POSITION", None) is None:
        return None

    pos = _accessor_array(gltf, attrs.POSITION, base_dir)
    if pos is None or pos.shape[0] == 0:
        return None
    vertex_count = pos.shape[0]

    raw_norm = _accessor_array(gltf, getattr(attrs, "NORMAL", None), base_dir)
    has_normals = raw_norm is not None and raw_norm.shape[0] == vertex_count
    norm = raw_norm if has_normals else None

    uv_attr = getattr(attrs, f"TEXCOORD_{tex_coord_index}", None) if tex_coord_index > 0 else None
    if uv_attr is None:
        uv_attr = getattr(attrs, "TEXCOORD_0", None)
    uv = _accessor_array(gltf, uv_attr, base_dir)
    if uv is None or uv.shape[0] != vertex_count:
        uv = np.zeros((vertex_count, 2), dtype=np.float64)
    else:
        uv = uv[:, :2].copy()
        # glTF UV (0,0) is top-left; Renderer3D uploads textures flipped for OpenGL bottom-left.
        uv[:, 1] = 1.0 - uv[:, 1]

    joints = _accessor_array(gltf, getattr(attrs, "JOINTS_0", None), base_dir)
    if joints is None or joints.shape[0] != vertex_count:
        joints = np.zeros((vertex_count, 4), dtype=np.float64)
    else:
        joints = joints[:, :4]

    weights = _accessor_array(gltf, getattr(attrs, "WEIGHTS_0", None), base_dir)
    if weights is None or weights.shape[0] != vertex_count:
        weights = np.zeros((vertex_count, 4), dtype=np.float64)
        weights[:, 0] = 1.0
    else:
        weights = weights[:, :4].copy()
        # glTF requires weights sum to 1; normalize defensively
        sums = weights.sum(axis=1, keepdims=True)
        nonzero = sums[:, 0] > 1e-8
        weights[nonzero] /= sums[nonzero]
        empty = ~nonzero
        if empty.any():
            weights[empty, 0] = 1.0

    indices = _accessor_array(gltf, getattr(prim, "indices", None), base_dir)
    if indices is not None and indices.size > 0:
        idx = indices.reshape(-1).astype(np.int64)
    else:
        idx = np.arange(vertex_count, dtype=np.int64)

    if idx.size < 3:
        return None
    if mode == 5:  # TRIANGLE_STRIP
        n_tris = idx.size - 2
        tri = np.empty((n_tris, 3), dtype=np.int64)
        even = np.arange(0, n_tris, 2)
        odd = np.arange(1, n_tris, 2)
        tri[even, 0] = idx[even]
        tri[even, 1] = idx[even + 1]
        tri[even, 2] = idx[even + 2]
        tri[odd, 0] = idx[odd + 1]
        tri[odd, 1] = idx[odd]
        tri[odd, 2] = idx[odd + 2]
    elif mode == 6:  # TRIANGLE_FAN
        n_tris = idx.size - 2
        tri = np.empty((n_tris, 3), dtype=np.int64)
        tri[:, 0] = idx[0]
        tri[:, 1] = idx[1:-1]
        tri[:, 2] = idx[2:]
    else:  # TRIANGLES
        usable = (idx.size // 3) * 3
        if usable < 3:
            return None
        tri = idx[:usable].reshape(-1, 3)

    if not has_normals:
        p0 = pos[tri[:, 0]]
        p1 = pos[tri[:, 1]]
        p2 = pos[tri[:, 2]]
        fn = np.cross(p1 - p0, p2 - p0)
        lens = np.linalg.norm(fn, axis=1, keepdims=True)
        valid_n = lens[:, 0] > 1e-9
        fn[valid_n] /= lens[valid_n]
        fn[~valid_n] = (0.0, 1.0, 0.0)

    out = np.zeros((tri.shape[0] * 3, VERTEX_STRIDE), dtype=np.float32)
    for corner in range(3):
        vi = tri[:, corner]
        # Vertices are emitted as a non-indexed triangle soup, so the three
        # corners of each triangle must be consecutive rows (stride 3).
        rows = slice(corner, None, 3)
        out[rows, 0:3] = pos[vi]
        out[rows, 3:6] = norm[vi] if has_normals else fn
        out[rows, 6:8] = uv[vi]
        out[rows, 8:12] = joints[vi]
        out[rows, 12:16] = weights[vi]
    return out


def _col_major_mat4(values) -> np.ndarray:
    """Convert a glTF column-major 16-float matrix to row-major (4,4)."""
    arr = np.asarray(values, dtype=np.float64).reshape(4, 4)
    return arr.T.copy()


def _node_default_trs(node) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (position, rotation xyzw, scale) defaults for a glTF node."""
    matrix = getattr(node, "matrix", None)
    if matrix:
        m = _col_major_mat4(matrix)
        # Basis vectors are the columns of the upper 3x3
        scale = Vector3(
            float(np.linalg.norm(m[:3, 0])),
            float(np.linalg.norm(m[:3, 1])),
            float(np.linalg.norm(m[:3, 2])),
        )
        # Strip scale from rotation part
        r = m.copy()
        for axis in range(3):
            n = scale.to_tuple()[axis]
            if abs(n) > 1e-9:
                r[:3, axis] /= n
        r[3, :] = (0.0, 0.0, 0.0, 1.0)
        quat = Matrix4(r).to_quaternion()
        pos = Vector3(float(m[0, 3]), float(m[1, 3]), float(m[2, 3]))
        return (
            np.array([pos.x, pos.y, pos.z], dtype=np.float64),
            np.array([quat.x, quat.y, quat.z, quat.w], dtype=np.float64),
            np.array([scale.x, scale.y, scale.z], dtype=np.float64),
        )
    pos = getattr(node, "translation", None) or [0.0, 0.0, 0.0]
    rot = getattr(node, "rotation", None) or [0.0, 0.0, 0.0, 1.0]
    scl = getattr(node, "scale", None) or [1.0, 1.0, 1.0]
    return (
        np.asarray(pos[:3], dtype=np.float64),
        np.asarray(rot[:4], dtype=np.float64),
        np.asarray(scl[:3], dtype=np.float64),
    )


def _trs_to_matrix(pos: np.ndarray, rot_xyzw: np.ndarray, scale: np.ndarray) -> np.ndarray:
    quat = Quaternion(float(rot_xyzw[0]), float(rot_xyzw[1]), float(rot_xyzw[2]), float(rot_xyzw[3]))
    mat = Matrix4.from_trs(
        Vector3(float(pos[0]), float(pos[1]), float(pos[2])),
        quat,
        Vector3(float(scale[0]), float(scale[1]), float(scale[2])),
    )
    return mat._m


def _slerp_xyzw(a: np.ndarray, b: np.ndarray, t: float) -> np.ndarray:
    dot = float(np.dot(a, b))
    bb = b
    if dot < 0.0:
        bb = -b
        dot = -dot
    if dot > 0.9995:
        result = a + (bb - a) * t
        n = np.linalg.norm(result)
        return result / n if n > 1e-9 else a
    theta_0 = np.arccos(np.clip(dot, -1.0, 1.0))
    theta = theta_0 * t
    sin_theta = np.sin(theta)
    sin_theta_0 = np.sin(theta_0)
    s0 = np.cos(theta) - dot * sin_theta / sin_theta_0
    s1 = sin_theta / sin_theta_0
    result = s0 * a + s1 * bb
    n = np.linalg.norm(result)
    return result / n if n > 1e-9 else a


def _sample_track(times: np.ndarray, values: np.ndarray, t: float, is_rotation: bool) -> np.ndarray:
    count = times.shape[0]
    if count == 0:
        return values[0] if values.size else np.zeros(values.shape[1] if values.ndim > 1 else 1)
    if count == 1 or t <= times[0]:
        return values[0].copy()
    if t >= times[-1]:
        return values[-1].copy()
    i1 = int(np.searchsorted(times, t))
    i0 = i1 - 1
    span = times[i1] - times[i0]
    f = 0.0 if span <= 1e-12 else (t - times[i0]) / span
    a, b = values[i0], values[i1]
    if is_rotation:
        return _slerp_xyzw(a, b, f)
    return a + (b - a) * f


def _load_asset(path: str) -> GltfAsset | None:
    if GLTF2 is None:
        _mesh3d_logger.warning("pygltflib is not installed; cannot load glTF assets", path=path)
        return None
    resolved = os.path.abspath(path)
    if resolved in _asset_cache:
        _asset_cache.move_to_end(resolved)
        return _asset_cache[resolved]

    base_dir = os.path.dirname(resolved)
    try:
        gltf = GLTF2().load(resolved)
    except Exception as exc:
        _mesh3d_logger.warning("Failed to parse glTF asset", path=resolved, error=str(exc))
        return None

    asset = GltfAsset(resolved)

    # -- Meshes -------------------------------------------------------------
    # Each glTF primitive becomes its own GltfMeshData so multi-material meshes
    # render with the correct texture and material per primitive. Primitive 0
    # keeps the base mesh name (for find_mesh backward-compat); later primitives
    # are named "<name>__prim<index>". Duplicate mesh names are disambiguated in
    # asset.meshes while asset.mesh_primitives[mesh_index] preserves exact order.
    for mesh_index, mesh in enumerate(getattr(gltf, "meshes", None) or []):
        name = getattr(mesh, "name", None) or f"mesh_{mesh_index}"
        primitives = getattr(mesh, "primitives", None) or []
        prim_list: list[GltfMeshData] = []
        for prim_index, prim in enumerate(primitives):
            mat_index = getattr(prim, "material", None)
            (
                texture, tex_coord, bcf, double_sided, alpha_mode, alpha_cutoff, unlit
            ) = _extract_material(gltf, int(mat_index) if mat_index is not None else None, base_dir)
            verts = _primitive_vertices(gltf, prim, base_dir, tex_coord_index=tex_coord)
            if verts is None or verts.shape[0] == 0:
                continue
            prim_name = name if prim_index == 0 else f"{name}__prim{prim_index}"
            mesh_key = prim_name
            if mesh_key in asset.meshes:
                mesh_key = f"{prim_name}__m{mesh_index}"
            mdata = GltfMeshData(
                prim_name,
                verts,
                texture=texture,
                key=mesh_key,
                base_color_factor=bcf,
                double_sided=double_sided,
                alpha_mode=alpha_mode,
                alpha_cutoff=alpha_cutoff,
                unlit=unlit,
            )
            asset.meshes[mesh_key] = mdata
            prim_list.append(mdata)
        asset.mesh_primitives.append(prim_list)

    # -- Node hierarchy -----------------------------------------------------
    nodes = getattr(gltf, "nodes", None) or []
    node_count = len(nodes)
    parents = [-1] * node_count
    asset.node_names = [str(getattr(n, "name", None) or f"node_{i}") for i, n in enumerate(nodes)]
    for idx, node in enumerate(nodes):
        for child in getattr(node, "children", None) or []:
            if 0 <= int(child) < node_count:
                parents[int(child)] = idx
    asset.node_parents = parents

    # Scene roots -> preorder traversal (parents before children)
    scene_index = getattr(gltf, "scene", 0) or 0
    scenes = getattr(gltf, "scenes", None) or []
    roots: list[int] = []
    if 0 <= scene_index < len(scenes):
        roots = [int(n) for n in (getattr(scenes[scene_index], "nodes", None) or [])]
    if not roots and node_count:
        roots = [i for i in range(node_count) if parents[i] < 0]
    order: list[int] = []
    order_set = set(order)
    stack = list(reversed(roots))
    while stack:
        idx = stack.pop()
        if idx < 0 or idx >= node_count or idx in order_set:
            continue
        order.append(idx)
        order_set.add(idx)
        for child in reversed(getattr(nodes[idx], "children", None) or []):
            stack.append(int(child))
    scene_nodes = list(order)
    # Include orphan nodes not reachable from the scene
    for idx in range(node_count):
        if idx not in order_set:
            order.append(idx)
    asset.node_order = order

    for idx, node in enumerate(nodes):
        pos, rot, scl = _node_default_trs(node)
        asset.node_pos.append(pos)
        asset.node_rot.append(rot)
        asset.node_scale.append(scl)
        matrix = getattr(node, "matrix", None)
        if matrix:
            asset.node_local_mats.append(_col_major_mat4(matrix))
        else:
            asset.node_local_mats.append(_trs_to_matrix(pos, rot, scl))

    for idx in scene_nodes:
        node = nodes[idx]
        mesh_idx = getattr(node, "mesh", None)
        if mesh_idx is not None:
            skin_idx = getattr(node, "skin", None)
            asset.mesh_nodes.append(
                (idx, int(mesh_idx), int(skin_idx) if skin_idx is not None else None)
            )
    if not asset.mesh_nodes:
        for idx in order:
            if idx in order_set:
                continue
            node = nodes[idx]
            mesh_idx = getattr(node, "mesh", None)
            if mesh_idx is not None:
                skin_idx = getattr(node, "skin", None)
                asset.mesh_nodes.append(
                    (idx, int(mesh_idx), int(skin_idx) if skin_idx is not None else None)
                )

    # -- Skins --------------------------------------------------------------
    for skin_index, skin in enumerate(getattr(gltf, "skins", None) or []):
        joint_nodes = [int(j) for j in (getattr(skin, "joints", None) or [])]
        if not joint_nodes:
            continue
        ibm_index = getattr(skin, "inverseBindMatrices", None)
        ibm = _accessor_array(gltf, ibm_index, base_dir)
        if ibm is None or ibm.shape[0] != len(joint_nodes):
            ibm = np.repeat(np.eye(4, dtype=np.float64)[None, :, :], len(joint_nodes), axis=0)
        else:
            # MAT4 accessors arrive column-major flattened per element
            mats = []
            for j in range(len(joint_nodes)):
                flat = ibm[j] if ibm.ndim == 2 else ibm[j].reshape(-1)
                mats.append(_col_major_mat4(flat))
            ibm = np.stack(mats, axis=0)
        name = getattr(skin, "name", None) or f"skin_{skin_index}"
        asset.skins.append(GltfSkin(joint_nodes, ibm, name=name))

    # -- Animations ---------------------------------------------------------
    for anim_index, anim in enumerate(getattr(gltf, "animations", None) or []):
        samplers = getattr(anim, "samplers", None) or []
        tracks: dict[int, dict[str, tuple[np.ndarray, np.ndarray]]] = {}
        duration = 0.0
        for channel in getattr(anim, "channels", None) or []:
            target = getattr(channel, "target", None)
            sampler_index = getattr(channel, "sampler", None)
            if target is None or sampler_index is None or sampler_index >= len(samplers):
                continue
            node_index = getattr(target, "node", None)
            path = getattr(target, "path", None)
            if node_index is None or path not in ("translation", "rotation", "scale"):
                continue
            sampler = samplers[int(sampler_index)]
            times = _accessor_array(gltf, getattr(sampler, "input", None), base_dir)
            values = _accessor_array(gltf, getattr(sampler, "output", None), base_dir)
            if times is None or values is None or times.shape[0] == 0:
                continue
            times = times[:, 0] if times.ndim > 1 else times.reshape(-1)
            duration = max(duration, float(times[-1]))
            tracks.setdefault(int(node_index), {})[path] = (times.astype(np.float64), values)
        name = getattr(anim, "name", None) or f"clip_{anim_index}"
        asset.clips.append(GltfClip(name, duration, tracks))

    asset.bind_world_mats = compute_world_matrices(asset, None, 0.0)

    _asset_cache[resolved] = asset
    while len(_asset_cache) > _ASSET_CACHE_LIMIT:
        _asset_cache.popitem(last=False)
    return asset


def load_gltf_asset(path: str) -> GltfAsset | None:
    """Load (and cache) a .glb/.gltf asset. Returns None when unavailable."""
    if not path:
        return None
    from core.resources import ResourceManager
    resolved = ResourceManager.resolve_path(path)
    if not resolved or not os.path.isfile(resolved):
        _mesh3d_logger.warning("glTF asset not found", path=path)
        return None
    if not resolved.lower().endswith((".glb", ".gltf")):
        return None
    return _load_asset(resolved)


def compute_world_matrices(asset: GltfAsset, clip: GltfClip | None, time: float) -> list[np.ndarray]:
    """Evaluate node local transforms (animated or bind pose) and return world matrices."""
    n = len(asset.node_local_mats)
    if n == 0:
        return []

    locals_: list[np.ndarray | None] = [None] * n

    if clip is not None and clip.tracks:
        for node_idx, paths in clip.tracks.items():
            if node_idx < 0 or node_idx >= n:
                continue
            pos = asset.node_pos[node_idx].copy()
            rot = asset.node_rot[node_idx].copy()
            scl = asset.node_scale[node_idx].copy()
            t_track = paths.get("translation")
            r_track = paths.get("rotation")
            s_track = paths.get("scale")
            if t_track is not None:
                pos = _sample_track(t_track[0], t_track[1], time, is_rotation=False)
            if r_track is not None:
                rot = _sample_track(r_track[0], r_track[1], time, is_rotation=True)
            if s_track is not None:
                scl = _sample_track(s_track[0], s_track[1], time, is_rotation=False)
            locals_[node_idx] = _trs_to_matrix(pos, rot, scl)

    worlds: list[np.ndarray | None] = [None] * n
    for idx in asset.node_order:
        if idx >= n:
            continue
        local = locals_[idx]
        if local is None:
            local = asset.node_local_mats[idx]
        parent = asset.node_parents[idx]
        if parent >= 0 and worlds[parent] is not None:
            worlds[idx] = worlds[parent] @ local
        else:
            worlds[idx] = local
    return [w if w is not None else np.eye(4, dtype=np.float64) for w in worlds]


def compute_skin_palettes_from_worlds(
    asset: GltfAsset, worlds: list[np.ndarray]
) -> list[list[Matrix4]]:
    """Return per-skin bone palettes from precomputed node world matrices."""
    palettes: list[list[Matrix4]] = []
    for skin in asset.skins:
        bones: list[Matrix4] = []
        for j, node_idx in enumerate(skin.joint_nodes):
            if node_idx < 0 or node_idx >= len(worlds):
                bones.append(Matrix4.identity())
                continue
            if j < skin.inv_binds.shape[0]:
                m = worlds[node_idx] @ skin.inv_binds[j]
            else:
                m = worlds[node_idx]
            bones.append(Matrix4(m))
        palettes.append(bones)
    return palettes


def compute_skin_palettes(
    asset: GltfAsset, clip: GltfClip | None, time: float
) -> list[list[Matrix4]]:
    """Return per-skin bone palettes: boneMatrix = jointWorld * inverseBind."""
    worlds = compute_world_matrices(asset, clip, time)
    return compute_skin_palettes_from_worlds(asset, worlds)


def bind_pose_palettes(asset: GltfAsset) -> list[list[Matrix4]]:
    """Bone palettes at bind pose (no animation)."""
    return compute_skin_palettes(asset, None, 0.0)


def clear_gltf_cache() -> None:
    """Drop all cached glTF assets (useful for tests / hot reload)."""
    _asset_cache.clear()
