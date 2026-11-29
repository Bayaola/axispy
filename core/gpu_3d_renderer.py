"""ModernGL 3D hardware renderer for AxisPy (OpenGL window & offscreen FBO)."""
from __future__ import annotations

from collections import OrderedDict
import os
import weakref
import numpy as np
import pygame

try:
    import moderngl
except Exception:  # pragma: no cover - optional dependency guard
    moderngl = None

from core.logger import get_logger
from core.math3d import Matrix4
from core.resources import ResourceManager

_r3d_logger = get_logger("renderer_3d")

_MESH_VERT_SHADER = """
#version 330
in vec3 in_pos;
in vec3 in_normal;
in vec2 in_uv;

uniform mat4 u_model;
uniform mat4 u_view;
uniform mat4 u_proj;

out vec3 v_normal;
out vec2 v_uv;

void main() {
    mat3 normal_mat = transpose(inverse(mat3(u_model)));
    v_normal = normalize(normal_mat * in_normal);
    v_uv = in_uv;
    gl_Position = u_proj * u_view * u_model * vec4(in_pos, 1.0);
}
"""

_MESH_FRAG_SHADER = """
#version 330
in vec3 v_normal;
in vec2 v_uv;

uniform sampler2D u_tex;
uniform vec3 u_color;
uniform vec3 u_light_dir;

out vec4 fragColor;

void main() {
    vec4 texel = texture(u_tex, v_uv);
    vec3 n = normalize(v_normal);
    vec3 l = normalize(u_light_dir);
    float diff = max(dot(n, l), 0.0);
    float hemi = 0.5 + 0.5 * n.y;
    float lighting = 0.28 + 0.18 * hemi + 0.68 * diff;
    vec3 rgb = texel.rgb * u_color * lighting;
    fragColor = vec4(rgb, texel.a);
}
"""

_QUAD_VERT_SHADER = """
#version 330
in vec2 in_pos;
in vec2 in_uv;
out vec2 v_uv;
void main() {
    v_uv = in_uv;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""

_QUAD_FRAG_SHADER = """
#version 330
in vec2 v_uv;
uniform sampler2D u_tex;
out vec4 fragColor;
void main() {
    fragColor = texture(u_tex, v_uv);
}
"""


def _build_cube_vertices() -> np.ndarray:
    """Return float32 interleaved (pos3, normal3, uv2) vertices for a unit cube."""
    # 6 faces x 2 triangles x 3 vertices = 36 vertices, outward CCW winding
    faces = [
        # +Z front
        ((-0.5, -0.5, 0.5), (0.5, -0.5, 0.5), (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5), (0.0, 0.0, 1.0)),
        # -Z back
        ((0.5, -0.5, -0.5), (-0.5, -0.5, -0.5), (-0.5, 0.5, -0.5), (0.5, 0.5, -0.5), (0.0, 0.0, -1.0)),
        # +X right
        ((0.5, -0.5, 0.5), (0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (0.5, 0.5, 0.5), (1.0, 0.0, 0.0)),
        # -X left
        ((-0.5, -0.5, -0.5), (-0.5, -0.5, 0.5), (-0.5, 0.5, 0.5), (-0.5, 0.5, -0.5), (-1.0, 0.0, 0.0)),
        # +Y top
        ((-0.5, 0.5, 0.5), (0.5, 0.5, 0.5), (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5), (0.0, 1.0, 0.0)),
        # -Y bottom
        ((-0.5, -0.5, -0.5), (0.5, -0.5, -0.5), (0.5, -0.5, 0.5), (-0.5, -0.5, 0.5), (0.0, -1.0, 0.0)),
    ]
    uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    rows = []
    for p0, p1, p2, p3, n in faces:
        for idx in (0, 1, 2, 0, 2, 3):
            p = (p0, p1, p2, p3)[idx]
            uv = uvs[idx]
            rows.append((*p, *n, *uv))
    return np.array(rows, dtype=np.float32)


def _build_plane_vertices() -> np.ndarray:
    """Return float32 interleaved (pos3, normal3, uv2) vertices for a unit XZ plane."""
    p = ((-0.5, 0.0, 0.5), (0.5, 0.0, 0.5), (0.5, 0.0, -0.5), (-0.5, 0.0, -0.5))
    n = (0.0, 1.0, 0.0)
    uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    rows = []
    for idx in (0, 1, 2, 0, 2, 3):
        rows.append((*p[idx], *n, *uvs[idx]))
    return np.array(rows, dtype=np.float32)


def _load_obj_vertices(path: str) -> np.ndarray | None:
    """Minimal Wavefront .obj parser returning interleaved (pos3, normal3, uv2) float32 array."""
    resolved = ResourceManager.resolve_path(path)
    if not resolved or not os.path.isfile(resolved):
        return None
    positions: list[tuple[float, float, float]] = []
    texcoords: list[tuple[float, float]] = []
    normals: list[tuple[float, float, float]] = []
    rows: list[tuple[float, ...]] = []

    def _parse_idx(token: str, count: int) -> int | None:
        if not token:
            return None
        idx = int(token)
        return (count + idx) if idx < 0 else (idx - 1)

    try:
        with open(resolved, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                head = parts[0]
                if head == "v" and len(parts) >= 4:
                    positions.append((float(parts[1]), float(parts[2]), float(parts[3])))
                elif head == "vt" and len(parts) >= 3:
                    texcoords.append((float(parts[1]), float(parts[2])))
                elif head == "vn" and len(parts) >= 4:
                    normals.append((float(parts[1]), float(parts[2]), float(parts[3])))
                elif head == "f" and len(parts) >= 4:
                    face_verts = []
                    for tok in parts[1:]:
                        comps = tok.split("/")
                        vi = _parse_idx(comps[0], len(positions))
                        ti = _parse_idx(comps[1], len(texcoords)) if len(comps) > 1 and comps[1] else None
                        ni = _parse_idx(comps[2], len(normals)) if len(comps) > 2 and comps[2] else None
                        pos = positions[vi] if vi is not None and 0 <= vi < len(positions) else (0.0, 0.0, 0.0)
                        uv = texcoords[ti] if ti is not None and 0 <= ti < len(texcoords) else (0.0, 0.0)
                        norm = normals[ni] if ni is not None and 0 <= ni < len(normals) else None
                        face_verts.append((pos, uv, norm))
                    for k in range(1, len(face_verts) - 1):
                        tri = (face_verts[0], face_verts[k], face_verts[k + 1])
                        fallback_n = (0.0, 1.0, 0.0)
                        if any(v[2] is None for v in tri):
                            ax, ay, az = tri[0][0]
                            bx, by, bz = tri[1][0]
                            cx, cy, cz = tri[2][0]
                            ux, uy, uz = bx - ax, by - ay, bz - az
                            vx, vy, vz = cx - ax, cy - ay, cz - az
                            nx = uy * vz - uz * vy
                            ny = uz * vx - ux * vz
                            nz = ux * vy - uy * vx
                            length = (nx * nx + ny * ny + nz * nz) ** 0.5
                            if length > 1e-8:
                                fallback_n = (nx / length, ny / length, nz / length)
                        for pos, uv, norm in tri:
                            n = norm if norm is not None else fallback_n
                            rows.append((*pos, *n, *uv))
    except Exception as exc:
        _r3d_logger.warning("Failed to load OBJ mesh", path=resolved, error=str(exc))
        return None
    if not rows:
        return None
    return np.array(rows, dtype=np.float32)


class Renderer3D:
    """Wraps a moderngl Context, built-in shaders, geometry VAOs, textures, and offscreen FBO."""

    def __init__(self, ctx, standalone: bool = False, max_textures: int = 256):
        self.ctx = ctx
        self.standalone = bool(standalone)
        self.max_textures = max(1, int(max_textures))

        self.mesh_program = self.ctx.program(
            vertex_shader=_MESH_VERT_SHADER,
            fragment_shader=_MESH_FRAG_SHADER,
        )
        self.quad_program = self.ctx.program(
            vertex_shader=_QUAD_VERT_SHADER,
            fragment_shader=_QUAD_FRAG_SHADER,
        )

        # Fullscreen quad for 2D UI overlay compositing
        quad_data = np.array(
            [
                -1.0, -1.0, 0.0, 0.0,
                 1.0, -1.0, 1.0, 0.0,
                 1.0,  1.0, 1.0, 1.0,
                -1.0, -1.0, 0.0, 0.0,
                 1.0,  1.0, 1.0, 1.0,
                -1.0,  1.0, 0.0, 1.0,
            ],
            dtype=np.float32,
        )
        self._quad_vbo = self.ctx.buffer(quad_data.tobytes())
        self._quad_vao = self.ctx.vertex_array(
            self.quad_program,
            [(self._quad_vbo, "2f 2f", "in_pos", "in_uv")],
        )

        self._mesh_cache: dict[str, tuple[object, object]] = {}
        self._texture_cache: OrderedDict[tuple[int, int, int], object] = OrderedDict()
        self._texture_keys_by_surf_id: dict[int, set[tuple[int, int, int]]] = {}
        self._tracked_surf_ids: set[int] = set()
        self._white_texture = self._create_solid_texture((255, 255, 255, 255))
        self._checker_texture = self._create_checker_texture()
        self._overlay_texture = None
        self._overlay_size: tuple[int, int] = (0, 0)

        self._fbo = None
        self._fbo_color = None
        self._fbo_depth = None
        self._fbo_size: tuple[int, int] = (0, 0)

    @staticmethod
    def is_available() -> bool:
        return moderngl is not None

    @classmethod
    def create_from_current_context(cls) -> "Renderer3D":
        if not cls.is_available():
            raise RuntimeError("moderngl is not installed")
        ctx = moderngl.create_context()
        return cls(ctx=ctx, standalone=False)

    @classmethod
    def create_standalone(cls) -> "Renderer3D":
        if not cls.is_available():
            raise RuntimeError("moderngl is not installed")
        ctx = moderngl.create_standalone_context()
        return cls(ctx=ctx, standalone=True)

    # -- Texture helpers -----------------------------------------------------

    def _create_solid_texture(self, rgba: tuple[int, int, int, int]):
        data = bytes((int(rgba[0]), int(rgba[1]), int(rgba[2]), int(rgba[3])))
        tex = self.ctx.texture((1, 1), 4, data)
        tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
        return tex

    def _create_checker_texture(self, size: int = 64, cell: int = 8):
        arr = np.zeros((size, size, 4), dtype=np.uint8)
        for y in range(size):
            for x in range(size):
                even = ((x // cell) + (y // cell)) % 2 == 0
                if even:
                    arr[y, x] = (235, 240, 248, 255)
                else:
                    arr[y, x] = (72, 132, 204, 255)
        # Colored border accent to make rotation immediately readable
        arr[0:2, :, :] = (255, 196, 64, 255)
        arr[-2:, :, :] = (255, 196, 64, 255)
        arr[:, 0:2, :] = (255, 196, 64, 255)
        arr[:, -2:, :] = (255, 196, 64, 255)
        tex = self.ctx.texture((size, size), 4, arr.tobytes())
        tex.build_mipmaps()
        tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        return tex

    def _evict_surface_id(self, surf_id: int) -> None:
        self._tracked_surf_ids.discard(surf_id)
        keys = self._texture_keys_by_surf_id.pop(surf_id, None)
        if keys:
            for key in keys:
                tex = self._texture_cache.pop(key, None)
                if tex is not None:
                    try:
                        tex.release()
                    except Exception:
                        pass

    def get_texture(self, surface: pygame.Surface | None, fallback_checker: bool = True):
        if surface is None:
            return self._checker_texture if fallback_checker else self._white_texture
        w, h = surface.get_size()
        if w <= 0 or h <= 0:
            return self._checker_texture if fallback_checker else self._white_texture
        surf_id = id(surface)
        key = (surf_id, w, h)
        cached = self._texture_cache.get(key)
        if cached is not None:
            self._texture_cache.move_to_end(key)
            return cached

        raw = pygame.image.tobytes(surface, "RGBA", True)
        tex = self.ctx.texture((w, h), 4, raw)
        tex.build_mipmaps()
        tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        self._texture_cache[key] = tex
        self._texture_keys_by_surf_id.setdefault(surf_id, set()).add(key)

        if surf_id not in self._tracked_surf_ids:
            self._tracked_surf_ids.add(surf_id)
            try:
                weakref.finalize(surface, self._evict_surface_id, surf_id)
            except TypeError:
                pass

        while len(self._texture_cache) > self.max_textures:
            old_key, old_tex = self._texture_cache.popitem(last=False)
            try:
                old_tex.release()
            except Exception:
                pass
            old_id = old_key[0]
            key_set = self._texture_keys_by_surf_id.get(old_id)
            if key_set is not None:
                key_set.discard(old_key)
                if not key_set:
                    del self._texture_keys_by_surf_id[old_id]
        return tex

    # -- Mesh VAO cache ------------------------------------------------------

    def get_mesh_vao(self, primitive: str = "cube", mesh_path: str | None = None):
        if mesh_path:
            key = f"file:{mesh_path}"
        else:
            key = f"prim:{(primitive or 'cube').lower()}"
        cached = self._mesh_cache.get(key)
        if cached is not None:
            return cached[1]

        verts = None
        if mesh_path:
            verts = _load_obj_vertices(mesh_path)
        if verts is None:
            prim = (primitive or "cube").lower()
            if prim == "plane":
                verts = _build_plane_vertices()
            else:
                verts = _build_cube_vertices()

        vbo = self.ctx.buffer(verts.tobytes())
        vao = self.ctx.vertex_array(
            self.mesh_program,
            [(vbo, "3f 3f 2f", "in_pos", "in_normal", "in_uv")],
        )
        self._mesh_cache[key] = (vbo, vao)
        return vao

    # -- Offscreen FBO target ------------------------------------------------

    def ensure_fbo(self, width: int, height: int):
        w = max(1, int(width))
        h = max(1, int(height))
        if self._fbo is not None and self._fbo_size == (w, h):
            return self._fbo
        self._release_fbo()
        self._fbo_color = self.ctx.texture((w, h), 4)
        self._fbo_depth = self.ctx.depth_renderbuffer((w, h))
        self._fbo = self.ctx.framebuffer(
            color_attachments=[self._fbo_color],
            depth_attachment=self._fbo_depth,
        )
        self._fbo_size = (w, h)
        return self._fbo

    def _release_fbo(self) -> None:
        for obj in (self._fbo, self._fbo_color, self._fbo_depth):
            if obj is not None:
                try:
                    obj.release()
                except Exception:
                    pass
        self._fbo = None
        self._fbo_color = None
        self._fbo_depth = None
        self._fbo_size = (0, 0)

    def read_fbo_to_surface(self, target_surface: pygame.Surface) -> None:
        if self._fbo is None or target_surface is None:
            return
        w, h = self._fbo_size
        sw, sh = target_surface.get_size()
        if w != sw or h != sh or w <= 0 or h <= 0:
            return
        raw = self._fbo.read(components=3, alignment=1)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 3))[::-1]
        img = pygame.image.frombuffer(np.ascontiguousarray(arr).tobytes(), (w, h), "RGB")
        target_surface.blit(img, (0, 0))

    # -- Frame & mesh drawing ------------------------------------------------

    def begin_target(
        self,
        width: int,
        height: int,
        clear_color: tuple[int, int, int, int] = (33, 33, 45, 255),
        use_fbo: bool = False,
    ) -> None:
        w = max(1, int(width))
        h = max(1, int(height))
        if use_fbo:
            fbo = self.ensure_fbo(w, h)
            fbo.use()
        else:
            self.ctx.screen.use()
        self.ctx.viewport = (0, 0, w, h)
        r = clear_color[0] / 255.0
        g = clear_color[1] / 255.0
        b = clear_color[2] / 255.0
        a = (clear_color[3] / 255.0) if len(clear_color) >= 4 else 1.0
        self.ctx.clear(r, g, b, a, depth=1.0)

    def set_viewport(self, x: int, y: int, width: int, height: int) -> None:
        self.ctx.viewport = (int(x), int(y), max(1, int(width)), max(1, int(height)))

    def draw_mesh(
        self,
        model: Matrix4,
        view: Matrix4,
        proj: Matrix4,
        primitive: str = "cube",
        mesh_path: str | None = None,
        texture_surface: pygame.Surface | None = None,
        color: tuple[int, int, int] = (255, 255, 255),
        double_sided: bool = False,
        use_checker_fallback: bool = True,
        light_dir: tuple[float, float, float] = (0.45, 0.85, 0.55),
    ) -> None:
        vao = self.get_mesh_vao(primitive=primitive, mesh_path=mesh_path)
        tex = self.get_texture(texture_surface, fallback_checker=use_checker_fallback)
        tex.use(location=0)

        self.mesh_program["u_model"].write(model.to_gl_bytes())
        self.mesh_program["u_view"].write(view.to_gl_bytes())
        self.mesh_program["u_proj"].write(proj.to_gl_bytes())
        self.mesh_program["u_tex"].value = 0
        self.mesh_program["u_color"].value = (
            color[0] / 255.0,
            color[1] / 255.0,
            color[2] / 255.0,
        )
        self.mesh_program["u_light_dir"].value = light_dir

        self.ctx.enable(moderngl.DEPTH_TEST)
        self.ctx.disable(moderngl.BLEND)
        if double_sided:
            self.ctx.disable(moderngl.CULL_FACE)
        else:
            self.ctx.enable(moderngl.CULL_FACE)
            self.ctx.front_face = "ccw"

        vao.render(moderngl.TRIANGLES)

    def draw_overlay_surface(self, surface: pygame.Surface | None) -> None:
        """Composite an RGBA pygame.Surface (e.g. 2D UI) over the current framebuffer."""
        if surface is None:
            return
        w, h = surface.get_size()
        if w <= 0 or h <= 0:
            return
        raw = pygame.image.tobytes(surface, "RGBA", True)
        if self._overlay_texture is None or self._overlay_size != (w, h):
            if self._overlay_texture is not None:
                try:
                    self._overlay_texture.release()
                except Exception:
                    pass
            self._overlay_texture = self.ctx.texture((w, h), 4, raw)
            self._overlay_texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self._overlay_size = (w, h)
        else:
            self._overlay_texture.write(raw)

        self._overlay_texture.use(location=0)
        self.quad_program["u_tex"].value = 0
        self.ctx.disable(moderngl.DEPTH_TEST)
        self.ctx.disable(moderngl.CULL_FACE)
        self.ctx.enable(moderngl.BLEND)
        self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        self._quad_vao.render(moderngl.TRIANGLES)
        self.ctx.disable(moderngl.BLEND)

    def release(self) -> None:
        self._release_fbo()
        for _, vao in self._mesh_cache.values():
            try:
                vao.release()
            except Exception:
                pass
        for vbo, _ in self._mesh_cache.values():
            try:
                vbo.release()
            except Exception:
                pass
        self._mesh_cache.clear()
        for tex in list(self._texture_cache.values()):
            try:
                tex.release()
            except Exception:
                pass
        self._texture_cache.clear()
        self._texture_keys_by_surf_id.clear()
        self._tracked_surf_ids.clear()
        for obj in (
            self._white_texture,
            self._checker_texture,
            self._overlay_texture,
            self._quad_vao,
            self._quad_vbo,
            self.mesh_program,
            self.quad_program,
        ):
            if obj is not None:
                try:
                    obj.release()
                except Exception:
                    pass
        self._overlay_texture = None
        if self.ctx is not None:
            try:
                self.ctx.release()
            except Exception:
                pass
            self.ctx = None
