"""ModernGL 3D hardware renderer for AxisPy (OpenGL window, offscreen FBO, lights & shadows)."""
from __future__ import annotations

from collections import OrderedDict
import math
import os
import struct
import weakref
import numpy as np
import pygame

try:
    import moderngl
except Exception:  # pragma: no cover - optional dependency guard
    moderngl = None

from core.logger import get_logger
from core.math3d import Matrix4
from core.mesh3d import MAX_SKIN_BONES, load_gltf_asset
from core.resources import ResourceManager

_r3d_logger = get_logger("renderer_3d")

MAX_POINT_LIGHTS = 8
MAX_SPOT_LIGHTS = 4

_MESH_VERT_SHADER = """
#version 330
in vec3 in_pos;
in vec3 in_normal;
in vec2 in_uv;

uniform mat4 u_model;
uniform mat4 u_view;
uniform mat4 u_proj;
uniform mat4 u_light_vp;
uniform mat3 u_normal_mat;

out vec3 v_world_pos;
out vec3 v_normal;
out vec2 v_uv;
out vec4 v_light_space_pos;

void main() {
    vec4 world_pos = u_model * vec4(in_pos, 1.0);
    v_world_pos = world_pos.xyz;
    v_normal = normalize(u_normal_mat * in_normal);
    v_uv = in_uv;
    v_light_space_pos = u_light_vp * world_pos;
    gl_Position = u_proj * u_view * world_pos;
}
"""

_MESH_FRAG_SHADER = f"""
#version 330
in vec3 v_world_pos;
in vec3 v_normal;
in vec2 v_uv;
in vec4 v_light_space_pos;

uniform sampler2D u_tex;
uniform sampler2D u_shadow_map;

uniform vec3 u_color;
uniform float u_alpha;
uniform int u_alpha_mode;
uniform float u_alpha_cutoff;
uniform int u_unlit;
uniform vec3 u_camera_pos;
uniform vec3 u_ambient_color;

uniform int u_has_dir_light;
uniform vec3 u_dir_light_dir;
uniform vec3 u_dir_light_color;

uniform int u_use_shadows;
uniform int u_receive_shadows;
uniform float u_shadow_bias;

uniform int u_num_point_lights;
uniform vec3 u_point_pos[{MAX_POINT_LIGHTS}];
uniform vec3 u_point_color[{MAX_POINT_LIGHTS}];
uniform float u_point_range[{MAX_POINT_LIGHTS}];

uniform int u_num_spot_lights;
uniform vec3 u_spot_pos[{MAX_SPOT_LIGHTS}];
uniform vec3 u_spot_dir[{MAX_SPOT_LIGHTS}];
uniform vec3 u_spot_color[{MAX_SPOT_LIGHTS}];
uniform float u_spot_range[{MAX_SPOT_LIGHTS}];
uniform vec2 u_spot_cos[{MAX_SPOT_LIGHTS}];

out vec4 fragColor;

float compute_shadow(vec4 light_space_pos, vec3 normal, vec3 to_light) {{
    vec3 proj = light_space_pos.xyz / max(light_space_pos.w, 0.0001);
    proj = proj * 0.5 + 0.5;
    if (proj.z > 1.0 || proj.x < 0.0 || proj.x > 1.0 || proj.y < 0.0 || proj.y > 1.0) {{
        return 1.0;
    }}
    float bias = max(u_shadow_bias * (1.0 - dot(normal, to_light)), u_shadow_bias * 0.35);
    vec2 texel_size = 1.0 / vec2(textureSize(u_shadow_map, 0));
    float lit = 0.0;
    for (int x = -1; x <= 1; ++x) {{
        for (int y = -1; y <= 1; ++y) {{
            float closest = texture(u_shadow_map, proj.xy + vec2(x, y) * texel_size).r;
            lit += (proj.z - bias <= closest) ? 1.0 : 0.0;
        }}
    }}
    return lit / 9.0;
}}

vec3 eval_blinn_phong(vec3 l_dir, vec3 l_color, vec3 n, vec3 v, vec3 albedo) {{
    float diff = max(dot(n, l_dir), 0.0);
    vec3 h = normalize(l_dir + v);
    float spec = pow(max(dot(n, h), 0.0), 32.0) * 0.25;
    return (albedo * diff + vec3(spec)) * l_color;
}}

void main() {{
    vec4 texel = texture(u_tex, v_uv);
    vec3 albedo = texel.rgb * u_color;
    float alpha = texel.a * u_alpha;
    if (u_alpha_mode == 1 && alpha < u_alpha_cutoff) {{
        discard;
    }}
    float out_alpha = (u_alpha_mode == 2) ? alpha : 1.0;
    if (u_unlit != 0) {{
        fragColor = vec4(albedo, out_alpha);
        return;
    }}
    vec3 n = normalize(v_normal);
    if (!gl_FrontFacing) {{
        n = -n;
    }}
    vec3 v = normalize(u_camera_pos - v_world_pos);

    if (u_has_dir_light == 0 && u_num_point_lights == 0 && u_num_spot_lights == 0) {{
        // Default fallback lighting when a scene has no explicit light entities
        vec3 l = normalize(vec3(0.45, 0.85, 0.55));
        float diff = max(dot(n, l), 0.0);
        float hemi = 0.5 + 0.5 * n.y;
        float lighting = 0.28 + 0.18 * hemi + 0.68 * diff;
        fragColor = vec4(albedo * lighting, out_alpha);
        return;
    }}

    vec3 total = albedo * u_ambient_color;

    if (u_has_dir_light != 0) {{
        vec3 l_dir = normalize(u_dir_light_dir);
        float shadow = 1.0;
        if (u_use_shadows != 0 && u_receive_shadows != 0) {{
            shadow = compute_shadow(v_light_space_pos, n, l_dir);
        }}
        total += shadow * eval_blinn_phong(l_dir, u_dir_light_color, n, v, albedo);
    }}

    for (int i = 0; i < {MAX_POINT_LIGHTS}; ++i) {{
        if (i >= u_num_point_lights) break;
        vec3 delta = u_point_pos[i] - v_world_pos;
        float dist = length(delta);
        float rng = max(u_point_range[i], 0.001);
        if (dist < rng) {{
            float att = clamp(1.0 - dist / rng, 0.0, 1.0);
            att = att * att;
            total += att * eval_blinn_phong(delta / max(dist, 0.0001), u_point_color[i], n, v, albedo);
        }}
    }}

    for (int i = 0; i < {MAX_SPOT_LIGHTS}; ++i) {{
        if (i >= u_num_spot_lights) break;
        vec3 delta = u_spot_pos[i] - v_world_pos;
        float dist = length(delta);
        float rng = max(u_spot_range[i], 0.001);
        if (dist < rng) {{
            vec3 to_light = delta / max(dist, 0.0001);
            float theta = dot(to_light, normalize(-u_spot_dir[i]));
            float cos_in = u_spot_cos[i].x;
            float cos_out = u_spot_cos[i].y;
            float cone = clamp((theta - cos_out) / max(cos_in - cos_out, 0.0001), 0.0, 1.0);
            float att = clamp(1.0 - dist / rng, 0.0, 1.0);
            att = att * att * cone;
            total += att * eval_blinn_phong(to_light, u_spot_color[i], n, v, albedo);
        }}
    }}

    fragColor = vec4(total, out_alpha);
}}
"""

_SHADOW_VERT_SHADER = """
#version 330
in vec3 in_pos;

uniform mat4 u_model;
uniform mat4 u_light_vp;

void main() {
    gl_Position = u_light_vp * u_model * vec4(in_pos, 1.0);
}
"""

_SHADOW_FRAG_SHADER = """
#version 330
void main() {
}
"""

_LINE_VERT_SHADER = """
#version 330
in vec3 in_pos;
in vec3 in_color;
uniform mat4 u_view;
uniform mat4 u_proj;
out vec3 v_color;
void main() {
    v_color = in_color;
    gl_Position = u_proj * u_view * vec4(in_pos, 1.0);
}
"""

_LINE_FRAG_SHADER = """
#version 330
in vec3 v_color;
out vec4 fragColor;
void main() {
    fragColor = vec4(v_color, 1.0);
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

_SKINNED_VERT_SHADER = """
#version 330
in vec3 in_pos;
in vec3 in_normal;
in vec2 in_uv;
in vec4 in_joints;
in vec4 in_weights;

uniform sampler2D u_bone_tex;
uniform int u_num_bones;
uniform mat4 u_model;
uniform mat4 u_view;
uniform mat4 u_proj;
uniform mat4 u_light_vp;
uniform mat3 u_normal_mat;

out vec3 v_world_pos;
out vec3 v_normal;
out vec2 v_uv;
out vec4 v_light_space_pos;

mat4 load_bone(int idx) {
    int j = clamp(idx, 0, max(0, u_num_bones - 1));
    return mat4(
        texelFetch(u_bone_tex, ivec2(0, j), 0),
        texelFetch(u_bone_tex, ivec2(1, j), 0),
        texelFetch(u_bone_tex, ivec2(2, j), 0),
        texelFetch(u_bone_tex, ivec2(3, j), 0)
    );
}

void main() {
    mat4 skin = mat4(0.0);
    vec3 skinned_normal = vec3(0.0);
    for (int i = 0; i < 4; ++i) {
        float w = in_weights[i];
        if (w <= 0.0001) continue;
        int j = int(in_joints[i] + 0.5);
        mat4 bone = load_bone(j);
        skin += bone * w;
        skinned_normal += mat3(bone) * in_normal * w;
    }
    vec4 local_pos = skin * vec4(in_pos, 1.0);
    vec4 world_pos = u_model * local_pos;
    v_world_pos = world_pos.xyz;
    vec3 safe_norm = length(skinned_normal) > 1e-6 ? normalize(skinned_normal) : vec3(0.0, 1.0, 0.0);
    v_normal = normalize(u_normal_mat * safe_norm);
    v_uv = in_uv;
    v_light_space_pos = u_light_vp * world_pos;
    gl_Position = u_proj * u_view * world_pos;
}
"""

_SKINNED_SHADOW_VERT_SHADER = """
#version 330
in vec3 in_pos;
in vec4 in_joints;
in vec4 in_weights;

uniform sampler2D u_bone_tex;
uniform int u_num_bones;
uniform mat4 u_model;
uniform mat4 u_light_vp;

mat4 load_bone(int idx) {
    int j = clamp(idx, 0, max(0, u_num_bones - 1));
    return mat4(
        texelFetch(u_bone_tex, ivec2(0, j), 0),
        texelFetch(u_bone_tex, ivec2(1, j), 0),
        texelFetch(u_bone_tex, ivec2(2, j), 0),
        texelFetch(u_bone_tex, ivec2(3, j), 0)
    );
}

void main() {
    mat4 skin = mat4(0.0);
    for (int i = 0; i < 4; ++i) {
        float w = in_weights[i];
        if (w <= 0.0001) continue;
        int j = int(in_joints[i] + 0.5);
        skin += load_bone(j) * w;
    }
    gl_Position = u_light_vp * u_model * (skin * vec4(in_pos, 1.0));
}
"""

_PARTICLE_VERT_SHADER = """
#version 330
in vec3 in_center;
in vec2 in_corner;
in vec2 in_uv;
in float in_size;
in vec4 in_color;

uniform mat4 u_view;
uniform mat4 u_proj;
uniform vec3 u_cam_right;
uniform vec3 u_cam_up;

out vec2 v_uv;
out vec4 v_color;

void main() {
    vec3 world_pos = in_center + (u_cam_right * in_corner.x + u_cam_up * in_corner.y) * in_size;
    v_uv = in_uv;
    v_color = in_color;
    gl_Position = u_proj * u_view * vec4(world_pos, 1.0);
}
"""

_PARTICLE_FRAG_SHADER = """
#version 330
in vec2 v_uv;
in vec4 v_color;
uniform sampler2D u_tex;
out vec4 fragColor;
void main() {
    vec4 texel = texture(u_tex, v_uv);
    fragColor = vec4(texel.rgb * v_color.rgb, texel.a * v_color.a);
}
"""

_UI_VERT_SHADER = """
#version 330
in vec3 in_pos;
in vec2 in_uv;

uniform mat4 u_model;
uniform mat4 u_view;
uniform mat4 u_proj;
uniform vec4 u_color;

out vec2 v_uv;
out vec4 v_color;

void main() {
    v_uv = in_uv;
    v_color = u_color;
    gl_Position = u_proj * u_view * u_model * vec4(in_pos, 1.0);
}
"""

_UI_FRAG_SHADER = """
#version 330
in vec2 v_uv;
in vec4 v_color;
uniform sampler2D u_tex;
out vec4 fragColor;
void main() {
    fragColor = texture(u_tex, v_uv) * v_color;
}
"""


def _build_cube_vertices() -> np.ndarray:
    """Return float32 interleaved (pos3, normal3, uv2) vertices for a unit cube."""
    faces = [
        ((-0.5, -0.5, 0.5), (0.5, -0.5, 0.5), (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5), (0.0, 0.0, 1.0)),
        ((0.5, -0.5, -0.5), (-0.5, -0.5, -0.5), (-0.5, 0.5, -0.5), (0.5, 0.5, -0.5), (0.0, 0.0, -1.0)),
        ((0.5, -0.5, 0.5), (0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (0.5, 0.5, 0.5), (1.0, 0.0, 0.0)),
        ((-0.5, -0.5, -0.5), (-0.5, -0.5, 0.5), (-0.5, 0.5, 0.5), (-0.5, 0.5, -0.5), (-1.0, 0.0, 0.0)),
        ((-0.5, 0.5, 0.5), (0.5, 0.5, 0.5), (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5), (0.0, 1.0, 0.0)),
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


def _build_sphere_vertices(radius: float = 0.5, rings: int = 12, sectors: int = 16) -> np.ndarray:
    """Return float32 interleaved (pos3, normal3, uv2) vertices for a UV sphere."""
    rows: list[tuple[float, ...]] = []

    def emit(p0, p1, p2, uv0, uv1, uv2):
        for p, uv in ((p0, uv0), (p1, uv1), (p2, uv2)):
            n = math.sqrt(p[0] * p[0] + p[1] * p[1] + p[2] * p[2]) or 1.0
            rows.append((p[0], p[1], p[2], p[0] / n, p[1] / n, p[2] / n, *uv))

    def point(ring: int, sector: int):
        phi = math.pi * ring / rings
        theta = 2.0 * math.pi * sector / sectors
        sp = math.sin(phi)
        return (
            radius * sp * math.cos(theta),
            radius * math.cos(phi),
            radius * sp * math.sin(theta),
        )

    for r in range(rings):
        for s in range(sectors):
            s2 = (s + 1) % sectors
            p00 = point(r, s)
            p01 = point(r, s2)
            p10 = point(r + 1, s)
            p11 = point(r + 1, s2)
            u0 = s / sectors
            u1 = (s + 1) / sectors
            v0 = r / rings
            v1 = (r + 1) / rings
            emit(p00, p10, p11, (u0, v0), (u0, v1), (u1, v1))
            emit(p00, p11, p01, (u0, v0), (u1, v1), (u1, v0))
    return np.array(rows, dtype=np.float32)


def _build_capsule_vertices(radius: float = 0.5, half_height: float = 0.5,
                            rings: int = 6, sectors: int = 16) -> np.ndarray:
    """Return float32 interleaved vertices for a Y-axis capsule (unit height 2)."""
    rows: list[tuple[float, ...]] = []

    def emit(p0, n0, uv0, p1, n1, uv1, p2, n2, uv2):
        for p, n, uv in ((p0, n0, uv0), (p1, n1, uv1), (p2, n2, uv2)):
            rows.append((*p, *n, *uv))

    def _norm(v):
        l = math.sqrt(sum(c * c for c in v)) or 1.0
        return tuple(c / l for c in v)

    # Cylinder side band + two hemispheres; unit capsule is 1 wide, 2 tall.
    y_top, y_bot = half_height, -half_height
    for s in range(sectors):
        s2 = (s + 1) % sectors
        a0 = 2.0 * math.pi * s / sectors
        a1 = 2.0 * math.pi * s2 / sectors
        c0, s_0 = math.cos(a0), math.sin(a0)
        c1, s_1 = math.cos(a1), math.sin(a1)
        # side quad between bottom/top rings
        b0 = (radius * c0, y_bot, radius * s_0)
        b1 = (radius * c1, y_bot, radius * s_1)
        t0 = (radius * c0, y_top, radius * s_0)
        t1 = (radius * c1, y_top, radius * s_1)
        n0 = _norm((c0, 0.0, s_0))
        n1 = _norm((c1, 0.0, s_1))
        u0, u1 = s / sectors, (s + 1) / sectors
        emit(b0, n0, (u0, 0.0), t0, n0, (u0, 1.0), t1, n1, (u1, 1.0))
        emit(b0, n0, (u0, 0.0), t1, n1, (u1, 1.0), b1, n1, (u1, 0.0))

    # Hemispheres: pole at +/- (half_height + radius), equator at +/- half_height
    for sign in (1.0, -1.0):
        pole_y = sign * (half_height + radius)
        eq_y = sign * half_height
        pole = (0.0, pole_y, 0.0)
        pole_n = (0.0, sign, 0.0)
        for r in range(rings):
            phi0 = (math.pi / 2.0) * r / rings  # 0 at pole
            phi1 = (math.pi / 2.0) * (r + 1) / rings
            for s in range(sectors):
                s2 = (s + 1) % sectors
                a0 = 2.0 * math.pi * s / sectors
                a1 = 2.0 * math.pi * s2 / sectors

                def hemi_point(phi, a):
                    # phi measured from pole; ring radius sin(phi), y = cos(phi)*radius + eq_y
                    rr = radius * math.sin(phi)
                    return (rr * math.cos(a), eq_y + sign * radius * math.cos(phi), rr * math.sin(a))

                p00 = hemi_point(phi0, a0)
                p01 = hemi_point(phi0, a1)
                p10 = hemi_point(phi1, a0)
                p11 = hemi_point(phi1, a1)

                def hemi_normal(p):
                    return _norm((p[0], p[1] - eq_y, p[2]))

                u0, u1 = s / sectors, (s + 1) / sectors
                v0, v1 = r / rings, (r + 1) / rings
                if sign > 0:
                    emit(p00, hemi_normal(p00), (u0, v0), p10, hemi_normal(p10), (u0, v1), p11, hemi_normal(p11), (u1, v1))
                    emit(p00, hemi_normal(p00), (u0, v0), p11, hemi_normal(p11), (u1, v1), p01, hemi_normal(p01), (u1, v0))
                else:
                    emit(p00, hemi_normal(p00), (u0, v0), p11, hemi_normal(p11), (u1, v1), p10, hemi_normal(p10), (u0, v1))
                    emit(p00, hemi_normal(p00), (u0, v0), p01, hemi_normal(p01), (u1, v0), p11, hemi_normal(p11), (u1, v1))
        # pole cap fans handled implicitly: first ring row has phi0=0 -> all sectors share pole pos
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


def get_mesh_pick_triangles(primitive: str = "cube", mesh_path: str | None = None) -> np.ndarray | None:
    """Return local-space pick triangles as a float64 (T, 3, 3) array, or None.

    Uses the same vertex data as the renderer: .obj assets via mesh_path,
    otherwise the built-in primitive builders. The returned array is a
    non-indexed triangle soup in entity-local space.
    """
    if mesh_path:
        verts = _load_obj_vertices(mesh_path)
    else:
        prim = (primitive or "cube").lower()
        if prim == "plane":
            verts = _build_plane_vertices()
        elif prim == "sphere":
            verts = _build_sphere_vertices()
        elif prim == "capsule":
            verts = _build_capsule_vertices()
        else:
            verts = _build_cube_vertices()
    if verts is None or verts.size == 0:
        return None
    tris = verts[:, 0:3].astype(np.float64).reshape(-1, 3, 3)
    return tris if tris.shape[0] > 0 else None


class Renderer3D:
    """Wraps a moderngl Context, PBR-lite shaders, shadow map FBO, meshes, and textures."""

    def __init__(self, ctx, standalone: bool = False, max_textures: int = 256, shadow_size: int = 1024):
        self.ctx = ctx
        self.standalone = bool(standalone)
        self.max_textures = max(1, int(max_textures))
        self.shadow_size = max(256, int(shadow_size))

        self.mesh_program = self.ctx.program(
            vertex_shader=_MESH_VERT_SHADER,
            fragment_shader=_MESH_FRAG_SHADER,
        )
        self.shadow_program = self.ctx.program(
            vertex_shader=_SHADOW_VERT_SHADER,
            fragment_shader=_SHADOW_FRAG_SHADER,
        )
        self.line_program = self.ctx.program(
            vertex_shader=_LINE_VERT_SHADER,
            fragment_shader=_LINE_FRAG_SHADER,
        )
        self.quad_program = self.ctx.program(
            vertex_shader=_QUAD_VERT_SHADER,
            fragment_shader=_QUAD_FRAG_SHADER,
        )
        self.skinned_mesh_program = self.ctx.program(
            vertex_shader=_SKINNED_VERT_SHADER,
            fragment_shader=_MESH_FRAG_SHADER,
        )
        self.skinned_shadow_program = self.ctx.program(
            vertex_shader=_SKINNED_SHADOW_VERT_SHADER,
            fragment_shader=_SHADOW_FRAG_SHADER,
        )
        self.particle_program = self.ctx.program(
            vertex_shader=_PARTICLE_VERT_SHADER,
            fragment_shader=_PARTICLE_FRAG_SHADER,
        )
        self.ui_program = self.ctx.program(
            vertex_shader=_UI_VERT_SHADER,
            fragment_shader=_UI_FRAG_SHADER,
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

        # Unit quad in the XY plane for world-space UI widgets
        ui_quad_data = np.array(
            [
                -0.5, -0.5, 0.0, 0.0, 0.0,
                 0.5, -0.5, 0.0, 1.0, 0.0,
                 0.5,  0.5, 0.0, 1.0, 1.0,
                -0.5, -0.5, 0.0, 0.0, 0.0,
                 0.5,  0.5, 0.0, 1.0, 1.0,
                -0.5,  0.5, 0.0, 0.0, 1.0,
            ],
            dtype=np.float32,
        )
        self._ui_quad_vbo = self.ctx.buffer(ui_quad_data.tobytes())
        self._ui_quad_vao = self.ctx.vertex_array(
            self.ui_program,
            [(self._ui_quad_vbo, "3f 2f", "in_pos", "in_uv")],
        )

        # Dynamic textures for per-frame UI raster uploads (key -> texture)
        self._dynamic_textures: OrderedDict[tuple, object] = OrderedDict()
        self._dynamic_texture_max = 256

        self._mesh_vbos: dict[str, object] = {}
        self._mesh_pos_vbos: dict[str, object] = {}
        self._mesh_vaos: dict[str, object] = {}
        self._shadow_vaos: dict[str, object] = {}
        self._mesh_vbo_failed: set[str] = set()

        # Skinned mesh VAO caches (key: "path::mesh_name")
        self._skinned_vbos: dict[str, object] = {}
        self._skinned_pos_vbos: dict[str, object] = {}
        self._skinned_vaos: dict[str, object] = {}
        self._skinned_shadow_vaos: dict[str, object] = {}

        # Local-space bounding spheres for culling: (cx, cy, cz, radius).
        self._mesh_bounds: dict[str, tuple[float, float, float, float]] = {}
        self._skinned_bounds: dict[str, tuple[float, float, float, float]] = {}

        # Particle billboard dynamic buffer
        self._particle_vbo = None
        self._particle_vao = None
        self._particle_capacity = 0
        self._particle_texture = self._create_particle_texture()

        self._texture_cache: OrderedDict[tuple, object] = OrderedDict()
        self._texture_keys_by_ref: dict = {}
        self._tracked_surf_refs: set = set()
        self._gltf_texture_cache: OrderedDict = OrderedDict()
        self._gltf_mat_cache: OrderedDict = OrderedDict()
        # Cached bone-palette textures & bytes keyed by a stable identifier.
        self._bone_bytes_cache: "OrderedDict[object, bytes]" = OrderedDict()
        self._bone_bytes_cache_max = 256
        self._bone_tex_cache: "OrderedDict[object, tuple[object, int]]" = OrderedDict()
        self._bone_tex_cache_max = 256
        self._dynamic_bone_textures: dict[int, object] = {}
        self._white_texture = self._create_solid_texture((255, 255, 255, 255))
        self._checker_texture = self._create_checker_texture()
        self._overlay_texture = None
        self._overlay_size: tuple[int, int] = (0, 0)

        self._fbo = None
        self._fbo_color = None
        self._fbo_depth = None
        self._fbo_size: tuple[int, int] = (0, 0)

        # Shadow depth texture + FBO (sampled directly as sampler2D for cross-GPU PCF)
        self._shadow_depth = self.ctx.depth_texture((self.shadow_size, self.shadow_size))
        self._shadow_depth.compare_func = ""
        self._shadow_depth.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self._shadow_depth.repeat_x = False
        self._shadow_depth.repeat_y = False
        self._shadow_fbo = self.ctx.framebuffer(depth_attachment=self._shadow_depth)

        # Dynamic line buffer for editor grid & selection wireframes
        self._line_vbo = None
        self._line_vao = None
        self._line_capacity = 0

        # Active lighting state for the current frame
        self._light_vp = Matrix4.identity()
        self._use_shadows = False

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

    def _create_particle_texture(self, size: int = 64):
        """Soft radial-gradient sprite used for billboard particles."""
        arr = np.zeros((size, size, 4), dtype=np.uint8)
        half = size * 0.5
        for y in range(size):
            for x in range(size):
                dx = (x + 0.5 - half) / half
                dy = (y + 0.5 - half) / half
                d = math.sqrt(dx * dx + dy * dy)
                a = max(0.0, 1.0 - d)
                a = a * a * (3.0 - 2.0 * a)  # smoothstep falloff
                arr[y, x] = (255, 255, 255, int(a * 255))
        tex = self.ctx.texture((size, size), 4, arr.tobytes())
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        return tex

    def _create_checker_texture(self, size: int = 64, cell: int = 8):
        arr = np.zeros((size, size, 4), dtype=np.uint8)
        for y in range(size):
            for x in range(size):
                even = ((x // cell) + (y // cell)) % 2 == 0
                arr[y, x] = (235, 240, 248, 255) if even else (72, 132, 204, 255)
        arr[0:2, :, :] = (255, 196, 64, 255)
        arr[-2:, :, :] = (255, 196, 64, 255)
        arr[:, 0:2, :] = (255, 196, 64, 255)
        arr[:, -2:, :] = (255, 196, 64, 255)
        tex = self.ctx.texture((size, size), 4, arr.tobytes())
        tex.build_mipmaps()
        tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        return tex

    def _evict_surface_ref(self, surf_ref) -> None:
        self._tracked_surf_refs.discard(surf_ref)
        keys = self._texture_keys_by_ref.pop(surf_ref, None)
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
        # Key by weakref (not id()): a recycled id() must never alias a live
        # surface's cached texture.
        surf_ref = weakref.ref(surface)
        key = (surf_ref, w, h)
        cached = self._texture_cache.get(key)
        if cached is not None:
            self._texture_cache.move_to_end(key)
            return cached

        raw = pygame.image.tobytes(surface, "RGBA", True)
        tex = self.ctx.texture((w, h), 4, raw)
        tex.build_mipmaps()
        tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        self._texture_cache[key] = tex
        self._texture_keys_by_ref.setdefault(surf_ref, set()).add(key)

        if surf_ref not in self._tracked_surf_refs:
            self._tracked_surf_refs.add(surf_ref)
            try:
                weakref.finalize(surface, self._evict_surface_ref, surf_ref)
            except TypeError:
                pass

        while len(self._texture_cache) > self.max_textures:
            old_key, old_tex = self._texture_cache.popitem(last=False)
            try:
                old_tex.release()
            except Exception:
                pass
            old_ref = old_key[0]
            key_set = self._texture_keys_by_ref.get(old_ref)
            if key_set is not None:
                key_set.discard(old_key)
                if not key_set:
                    del self._texture_keys_by_ref[old_ref]
        return tex

    # -- Mesh VAO cache ------------------------------------------------------

    def _ensure_mesh_vbo(self, primitive: str = "cube", mesh_path: str | None = None) -> tuple[str, object] | None:
        key = f"file:{mesh_path}" if mesh_path else f"prim:{(primitive or 'cube').lower()}"
        if mesh_path and key in self._mesh_vbo_failed:
            return None
        vbo = self._mesh_vbos.get(key)
        if vbo is None:
            verts = _load_obj_vertices(mesh_path) if mesh_path else None
            if verts is None:
                if mesh_path:
                    # Explicit mesh asset failed to load: skip drawing rather than
                    # silently substituting the default cube primitive.
                    self._mesh_vbo_failed.add(key)
                    _r3d_logger.warning(
                        "Mesh asset could not be loaded; entity will not render",
                        path=mesh_path,
                    )
                    return None
                prim = (primitive or "cube").lower()
                if prim == "plane":
                    verts = _build_plane_vertices()
                elif prim == "sphere":
                    verts = _build_sphere_vertices()
                elif prim == "capsule":
                    verts = _build_capsule_vertices()
                else:
                    verts = _build_cube_vertices()
            vbo = self.ctx.buffer(verts.tobytes())
            pos_vbo = self.ctx.buffer(np.ascontiguousarray(verts[:, 0:3], dtype=np.float32).tobytes())
            self._mesh_vbos[key] = vbo
            self._mesh_pos_vbos[key] = pos_vbo
            self._mesh_bounds[key] = self._compute_bounding_sphere(verts[:, 0:3])
        return key, vbo

    def get_mesh_vao(self, primitive: str = "cube", mesh_path: str | None = None):
        entry = self._ensure_mesh_vbo(primitive=primitive, mesh_path=mesh_path)
        if entry is None:
            return None
        key, vbo = entry
        vao = self._mesh_vaos.get(key)
        if vao is None:
            vao = self.ctx.vertex_array(
                self.mesh_program,
                [(vbo, "3f 3f 2f", "in_pos", "in_normal", "in_uv")],
            )
            self._mesh_vaos[key] = vao
        return vao

    def get_shadow_vao(self, primitive: str = "cube", mesh_path: str | None = None):
        entry = self._ensure_mesh_vbo(primitive=primitive, mesh_path=mesh_path)
        if entry is None:
            return None
        key, _vbo = entry
        vao = self._shadow_vaos.get(key)
        if vao is None:
            pos_vbo = self._mesh_pos_vbos[key]
            vao = self.ctx.vertex_array(
                self.shadow_program,
                [(pos_vbo, "3f", "in_pos")],
            )
            self._shadow_vaos[key] = vao
        return vao

    # -- Skinned mesh VAO cache ----------------------------------------------

    @staticmethod
    def _skinned_key(mesh_path: str, mesh_name: str | None) -> str:
        return f"{mesh_path}::{mesh_name or ''}"

    def _ensure_skinned_vbo(self, mesh_path: str, mesh_name: str | None) -> tuple[str, object, object] | None:
        """Return (key, interleaved_vbo, pos_joints_weights_vbo) for a glTF mesh."""
        asset = load_gltf_asset(mesh_path)
        if asset is None:
            return None
        mesh = asset.find_mesh(mesh_name)
        if mesh is None or mesh.vertex_count == 0:
            return None
        key = self._skinned_key(mesh_path, mesh_name)
        vbo = self._skinned_vbos.get(key)
        pos_vbo = self._skinned_pos_vbos.get(key)
        if vbo is None:
            verts = np.ascontiguousarray(mesh.vertices, dtype=np.float32)
            vbo = self.ctx.buffer(verts.tobytes())
            # pos3 | joints4 | weights4 (stride 11 floats) for the shadow program
            slim = np.ascontiguousarray(
                np.concatenate([verts[:, 0:3], verts[:, 8:16]], axis=1), dtype=np.float32
            )
            pos_vbo = self.ctx.buffer(slim.tobytes())
            self._skinned_vbos[key] = vbo
            self._skinned_pos_vbos[key] = pos_vbo
            self._skinned_bounds[key] = self._compute_bounding_sphere(verts[:, 0:3])
        return key, vbo, pos_vbo

    def get_skinned_mesh_vao(self, mesh_path: str, mesh_name: str | None = None):
        entry = self._ensure_skinned_vbo(mesh_path, mesh_name)
        if entry is None:
            return None
        key, vbo, _ = entry
        vao = self._skinned_vaos.get(key)
        if vao is None:
            vao = self.ctx.vertex_array(
                self.skinned_mesh_program,
                [(vbo, "3f 3f 2f 4f 4f", "in_pos", "in_normal", "in_uv", "in_joints", "in_weights")],
            )
            self._skinned_vaos[key] = vao
        return vao

    def get_skinned_shadow_vao(self, mesh_path: str, mesh_name: str | None = None):
        entry = self._ensure_skinned_vbo(mesh_path, mesh_name)
        if entry is None:
            return None
        key, _, pos_vbo = entry
        vao = self._skinned_shadow_vaos.get(key)
        if vao is None:
            vao = self.ctx.vertex_array(
                self.skinned_shadow_program,
                [(pos_vbo, "3f 4f 4f", "in_pos", "in_joints", "in_weights")],
            )
            self._skinned_shadow_vaos[key] = vao
        return vao

    _IDENTITY_BONE_BYTES = Matrix4.identity().to_gl_bytes()

    @classmethod
    def _bone_palette_bytes(cls, bone_matrices) -> bytes:
        """Pack up to MAX_SKIN_BONES column-major mat4s (padded with identity)."""
        parts = []
        for i in range(MAX_SKIN_BONES):
            if bone_matrices is not None and i < len(bone_matrices):
                parts.append(bone_matrices[i].to_gl_bytes())
            else:
                parts.append(cls._IDENTITY_BONE_BYTES)
        return b"".join(parts)

    def _cached_bone_bytes(self, cache_key, bone_matrices) -> bytes:
        """Return cached bone-palette bytes for *cache_key*, packing on a miss.

        When *cache_key* is None (no stable identity available) the bytes are
        packed every call. For static/bind-pose meshes the caller passes a
        stable key so the 48-matrix palette is packed once and reused.
        """
        if cache_key is None:
            return self._bone_palette_bytes(bone_matrices)
        cached = self._bone_bytes_cache.get(cache_key)
        if cached is not None:
            self._bone_bytes_cache.move_to_end(cache_key)
            return cached
        packed = self._bone_palette_bytes(bone_matrices)
        self._bone_bytes_cache[cache_key] = packed
        self._bone_bytes_cache.move_to_end(cache_key)
        while len(self._bone_bytes_cache) > self._bone_bytes_cache_max:
            self._bone_bytes_cache.popitem(last=False)
        return packed

    def invalidate_bone_cache(self, cache_key) -> None:
        """Drop a cached bone palette (e.g. when an animation frame advances)."""
        if cache_key is not None:
            self._bone_bytes_cache.pop(cache_key, None)
            entry = self._bone_tex_cache.pop(cache_key, None)
            if entry is not None:
                try:
                    entry[0].release()
                except Exception:
                    pass

    def _get_bone_texture(self, cache_key, bone_matrices) -> tuple[object, int]:
        """Return ``(RGBA32F bone texture of shape (4, num_bones), num_bones)``."""
        mats = list(bone_matrices) if bone_matrices else [Matrix4.identity()]
        num_bones = len(mats)
        if cache_key is not None:
            cached = self._bone_tex_cache.get(cache_key)
            if cached is not None and cached[1] == num_bones:
                self._bone_tex_cache.move_to_end(cache_key)
                return cached
            if cached is not None:
                try:
                    cached[0].release()
                except Exception:
                    pass
                del self._bone_tex_cache[cache_key]
            packed = b"".join(m.to_gl_bytes() for m in mats)
            tex = self.ctx.texture((4, num_bones), 4, packed, dtype="f4")
            tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
            self._bone_tex_cache[cache_key] = (tex, num_bones)
            self._bone_tex_cache.move_to_end(cache_key)
            while len(self._bone_tex_cache) > self._bone_tex_cache_max:
                _, (old_tex, _) = self._bone_tex_cache.popitem(last=False)
                try:
                    old_tex.release()
                except Exception:
                    pass
            return tex, num_bones

        packed = b"".join(m.to_gl_bytes() for m in mats)
        tex = self._dynamic_bone_textures.get(num_bones)
        if tex is None:
            tex = self.ctx.texture((4, num_bones), 4, packed, dtype="f4")
            tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
            self._dynamic_bone_textures[num_bones] = tex
        else:
            tex.write(packed)
        return tex, num_bones

    def _apply_cull_mode(self, double_sided: bool, model: Matrix4) -> None:
        if double_sided:
            self.ctx.disable(moderngl.CULL_FACE)
            return
        self.ctx.enable(moderngl.CULL_FACE)
        d = model._d
        det = (
            d[0] * (d[5] * d[10] - d[6] * d[9])
            - d[1] * (d[4] * d[10] - d[6] * d[8])
            + d[2] * (d[4] * d[9] - d[5] * d[8])
        )
        self.ctx.front_face = "cw" if det < 0.0 else "ccw"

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

    def read_fbo_to_surface(self, target_surface: pygame.Surface, blit: bool = True):
        """Read the FBO into *target_surface*; returns the contiguous RGB array.

        The returned ``(h, w, 3)`` uint8 array lets callers (e.g. the editor
        viewport) wrap the pixels in a QImage without another full-surface copy.
        When *blit* is False the pixels are still read back but the extra
        ``frombuffer`` + ``blit`` composite into *target_surface* is skipped —
        used when the caller knows no CPU overlays will need the surface copy.
        """
        if self._fbo is None or target_surface is None:
            return None
        w, h = self._fbo_size
        sw, sh = target_surface.get_size()
        if w != sw or h != sh or w <= 0 or h <= 0:
            return None
        raw = self._fbo.read(components=3, alignment=1)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 3))[::-1]
        rgb = np.ascontiguousarray(arr)
        if blit:
            img = pygame.image.frombuffer(rgb, (w, h), "RGB")
            target_surface.blit(img, (0, 0))
        return rgb

    # -- Shadow Pass & Lighting Uniforms -------------------------------------

    def begin_shadow_pass(self, light_vp: Matrix4) -> None:
        self._light_vp = light_vp
        self._use_shadows = True
        self._shadow_fbo.use()
        self.ctx.viewport = (0, 0, self.shadow_size, self.shadow_size)
        self.ctx.clear(depth=1.0)
        self.ctx.enable(moderngl.DEPTH_TEST)
        self.ctx.disable(moderngl.BLEND)
        # Front-face culling reduces shadow acne on closed meshes
        self.ctx.enable(moderngl.CULL_FACE)
        self.ctx.front_face = "ccw"
        self.shadow_program["u_light_vp"].write(light_vp.to_gl_bytes())

    def draw_shadow_mesh(
        self,
        model: Matrix4,
        primitive: str = "cube",
        mesh_path: str | None = None,
        double_sided: bool = False,
    ) -> None:
        vao = self.get_shadow_vao(primitive=primitive, mesh_path=mesh_path)
        if vao is None:
            return
        if double_sided:
            self.ctx.disable(moderngl.CULL_FACE)
        else:
            self.ctx.enable(moderngl.CULL_FACE)
        self.shadow_program["u_model"].write(model.to_gl_bytes())
        vao.render(moderngl.TRIANGLES)

    def set_lighting(
        self,
        camera_pos: tuple[float, float, float],
        dir_light: dict | None = None,
        point_lights: list[dict] | None = None,
        spot_lights: list[dict] | None = None,
        use_shadows: bool = False,
    ) -> None:
        self._use_shadows = bool(use_shadows and dir_light is not None)
        for prog in (self.mesh_program, self.skinned_mesh_program):
            self._apply_lighting(prog, camera_pos, dir_light, point_lights, spot_lights)

    def _apply_lighting(
        self,
        prog,
        camera_pos: tuple[float, float, float],
        dir_light: dict | None,
        point_lights: list[dict] | None,
        spot_lights: list[dict] | None,
    ) -> None:
        prog["u_camera_pos"].value = camera_pos

        if dir_light is not None:
            prog["u_has_dir_light"].value = 1
            prog["u_dir_light_dir"].value = dir_light["to_light"]
            prog["u_dir_light_color"].value = dir_light["color"]
            prog["u_ambient_color"].value = dir_light["ambient"]
            prog["u_shadow_bias"].value = float(dir_light.get("shadow_bias", 0.0025))
            prog["u_use_shadows"].value = 1 if self._use_shadows else 0
            prog["u_light_vp"].write(self._light_vp.to_gl_bytes())
        else:
            prog["u_has_dir_light"].value = 0
            prog["u_dir_light_dir"].value = (0.45, 0.85, 0.55)
            prog["u_dir_light_color"].value = (1.0, 1.0, 1.0)
            prog["u_ambient_color"].value = (0.25, 0.25, 0.28)
            prog["u_shadow_bias"].value = 0.0025
            prog["u_use_shadows"].value = 0
            prog["u_light_vp"].write(Matrix4.identity().to_gl_bytes())

        pts = (point_lights or [])[:MAX_POINT_LIGHTS]
        prog["u_num_point_lights"].value = len(pts)
        if pts:
            pos_arr = [(0.0, 0.0, 0.0)] * MAX_POINT_LIGHTS
            col_arr = [(0.0, 0.0, 0.0)] * MAX_POINT_LIGHTS
            rng_arr = [1.0] * MAX_POINT_LIGHTS
            for idx, p in enumerate(pts):
                pos_arr[idx] = p["pos"]
                col_arr[idx] = p["color"]
                rng_arr[idx] = float(p["range"])
            prog["u_point_pos"].value = pos_arr
            prog["u_point_color"].value = col_arr
            prog["u_point_range"].value = rng_arr

        spots = (spot_lights or [])[:MAX_SPOT_LIGHTS]
        prog["u_num_spot_lights"].value = len(spots)
        if spots:
            s_pos = [(0.0, 0.0, 0.0)] * MAX_SPOT_LIGHTS
            s_dir = [(0.0, -1.0, 0.0)] * MAX_SPOT_LIGHTS
            s_col = [(0.0, 0.0, 0.0)] * MAX_SPOT_LIGHTS
            s_rng = [1.0] * MAX_SPOT_LIGHTS
            s_cos = [(0.9, 0.8)] * MAX_SPOT_LIGHTS
            for idx, s in enumerate(spots):
                s_pos[idx] = s["pos"]
                s_dir[idx] = s["dir"]
                s_col[idx] = s["color"]
                s_rng[idx] = float(s["range"])
                s_cos[idx] = s["cos"]
            prog["u_spot_pos"].value = s_pos
            prog["u_spot_dir"].value = s_dir
            prog["u_spot_color"].value = s_col
            prog["u_spot_range"].value = s_rng
            prog["u_spot_cos"].value = s_cos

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

    def set_scissor(self, rect: tuple[int, int, int, int] | None) -> None:
        if rect is None:
            self.ctx.scissor = None
            return
        x, y, w, h = rect
        self.ctx.scissor = (int(x), int(y), max(0, int(w)), max(0, int(h)))

    def clear_target(self, clear_color: tuple[int, int, int, int] = (33, 33, 45, 255)) -> None:
        r = clear_color[0] / 255.0
        g = clear_color[1] / 255.0
        b = clear_color[2] / 255.0
        a = (clear_color[3] / 255.0) if len(clear_color) >= 4 else 1.0
        self.ctx.clear(r, g, b, a, depth=1.0)

    def set_view_projection(self, view: Matrix4, proj: Matrix4) -> None:
        """Set the per-view view/projection matrices and fixed texture units.

        These are constant for every draw within a single camera view, so they
        are uploaded once here instead of on every ``draw_mesh`` /
        ``draw_skinned_mesh`` call. Also binds the shadow map to unit 1 and the
        diffuse sampler to unit 0 for the whole frame.
        """
        view_bytes = view.to_gl_bytes()
        proj_bytes = proj.to_gl_bytes()
        for prog in (self.mesh_program, self.skinned_mesh_program):
            prog["u_view"].write(view_bytes)
            prog["u_proj"].write(proj_bytes)
            prog["u_tex"].value = 0
            prog["u_shadow_map"].value = 1
        self._shadow_depth.use(location=1)

    _NORMAL_MAT_STRUCT = struct.Struct("<9f")
    _IDENTITY_NORMAL_BYTES = struct.pack("<9f", 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)

    @classmethod
    def _normal_matrix_bytes(cls, model: Matrix4) -> bytes:
        """Return column-major float32 bytes for the inverse-transpose 3x3 of *model*."""
        d = model._d
        a00, a01, a02 = d[0], d[1], d[2]
        a10, a11, a12 = d[4], d[5], d[6]
        a20, a21, a22 = d[8], d[9], d[10]
        det = (
            a00 * (a11 * a22 - a12 * a21)
            - a01 * (a10 * a22 - a12 * a20)
            + a02 * (a10 * a21 - a11 * a20)
        )
        if abs(det) < 1e-12:
            return cls._IDENTITY_NORMAL_BYTES
        inv_det = 1.0 / det
        n00 = (a11 * a22 - a12 * a21) * inv_det
        n01 = (a02 * a21 - a01 * a22) * inv_det
        n02 = (a01 * a12 - a02 * a11) * inv_det
        n10 = (a12 * a20 - a10 * a22) * inv_det
        n11 = (a00 * a22 - a02 * a20) * inv_det
        n12 = (a02 * a10 - a00 * a12) * inv_det
        n20 = (a10 * a21 - a11 * a20) * inv_det
        n21 = (a01 * a20 - a00 * a21) * inv_det
        n22 = (a00 * a11 - a01 * a10) * inv_det
        return cls._NORMAL_MAT_STRUCT.pack(
            n00, n10, n20, n01, n11, n21, n02, n12, n22
        )

    @staticmethod
    def _compute_bounding_sphere(positions) -> tuple[float, float, float, float]:
        """Compute a tight-ish bounding sphere from an (N,3) position array.

        Uses the centroid as the sphere center and the max distance as the
        radius. This is cheap (single pass + mean) and good enough for frustum
        culling; the Ritter/Eberly optimal sphere would be marginally tighter
        at higher cost.
        """
        if positions is None or len(positions) == 0:
            return (0.0, 0.0, 0.0, 1.0)
        pos = np.asarray(positions, dtype=np.float32)
        if pos.ndim != 2 or pos.shape[1] < 3:
            return (0.0, 0.0, 0.0, 1.0)
        center = pos.mean(axis=0)
        diff = pos - center
        dist_sq = np.einsum("ij,ij->i", diff, diff)
        radius = float(np.sqrt(dist_sq.max())) if dist_sq.size > 0 else 1.0
        if radius < 1e-6:
            radius = 0.05
        return (float(center[0]), float(center[1]), float(center[2]), radius)

    def get_mesh_bounds(self, primitive: str = "cube", mesh_path: str | None = None):
        """Return local-space bounding sphere (cx,cy,cz,r) for a mesh, or None."""
        self._ensure_mesh_vbo(primitive=primitive, mesh_path=mesh_path)
        key = f"file:{mesh_path}" if mesh_path else f"prim:{(primitive or 'cube').lower()}"
        return self._mesh_bounds.get(key)

    def get_skinned_mesh_bounds(self, mesh_path: str, mesh_name: str | None = None):
        """Return local-space bounding sphere for a skinned mesh, or None."""
        self._ensure_skinned_vbo(mesh_path, mesh_name=mesh_name)
        key = self._skinned_key(mesh_path, mesh_name)
        return self._skinned_bounds.get(key)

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
        receive_shadows: bool = True,
        transparent: bool = False,
    ) -> None:
        vao = self.get_mesh_vao(primitive=primitive, mesh_path=mesh_path)
        if vao is None:
            return
        tex = self.get_texture(texture_surface, fallback_checker=use_checker_fallback)
        tex.use(location=0)

        self.mesh_program["u_model"].write(model.to_gl_bytes())
        self.mesh_program["u_normal_mat"].write(self._normal_matrix_bytes(model))
        self.mesh_program["u_receive_shadows"].value = 1 if receive_shadows else 0
        self.mesh_program["u_color"].value = (
            color[0] / 255.0,
            color[1] / 255.0,
            color[2] / 255.0,
        )
        self.mesh_program["u_alpha"].value = 1.0
        self.mesh_program["u_alpha_mode"].value = 2 if transparent else 0
        self.mesh_program["u_alpha_cutoff"].value = 0.5
        self.mesh_program["u_unlit"].value = 0

        self.ctx.enable(moderngl.DEPTH_TEST)
        if transparent:
            # Transparent: blend over what's behind, but don't write depth so
            # further transparent surfaces still compose correctly. Caller is
            # responsible for back-to-front sorting.
            self.ctx.depth_mask = False
            self.ctx.enable(moderngl.BLEND)
            self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        else:
            # Opaque: skip the blend unit entirely (cheaper) and write depth.
            self.ctx.depth_mask = True
            self.ctx.disable(moderngl.BLEND)
        self._apply_cull_mode(double_sided, model)

        vao.render(moderngl.TRIANGLES)
        # Restore defaults so subsequent draws (lines, particles, UI) behave.
        self.ctx.front_face = "ccw"
        self.ctx.depth_mask = True
        self.ctx.disable(moderngl.BLEND)

    # -- Skinned mesh & particle drawing --------------------------------------

    def draw_skinned_shadow_mesh(
        self,
        mesh_path: str,
        mesh_name: str | None,
        bone_matrices,
        model: Matrix4,
        double_sided: bool = False,
        bone_cache_key=None,
    ) -> None:
        vao = self.get_skinned_shadow_vao(mesh_path, mesh_name)
        if vao is None:
            return
        self._apply_cull_mode(double_sided, model)
        bone_tex, num_bones = self._get_bone_texture(bone_cache_key, bone_matrices)
        bone_tex.use(location=2)
        self.skinned_shadow_program["u_bone_tex"].value = 2
        self.skinned_shadow_program["u_num_bones"].value = num_bones
        self.skinned_shadow_program["u_model"].write(model.to_gl_bytes())
        vao.render(moderngl.TRIANGLES)
        self.ctx.front_face = "ccw"

    def _get_gltf_material_info(self, mesh_path: str, mesh_name: str | None) -> tuple:
        cache_key = (mesh_path, mesh_name)
        info = self._gltf_mat_cache.get(cache_key)
        if info is None:
            asset = load_gltf_asset(mesh_path)
            gmesh = asset.find_mesh(mesh_name) if asset is not None else None
            if gmesh is not None:
                info = (
                    gmesh.texture,
                    gmesh.base_color_factor,
                    gmesh.double_sided,
                    gmesh.alpha_mode,
                    gmesh.alpha_cutoff,
                    gmesh.unlit,
                )
            else:
                info = (None, (1.0, 1.0, 1.0, 1.0), False, "OPAQUE", 0.5, False)
            self._gltf_mat_cache[cache_key] = info
            self._gltf_mat_cache.move_to_end(cache_key)
            while len(self._gltf_mat_cache) > 512:
                self._gltf_mat_cache.popitem(last=False)
        else:
            self._gltf_mat_cache.move_to_end(cache_key)
        return info

    def draw_skinned_mesh(
        self,
        model: Matrix4,
        view: Matrix4,
        proj: Matrix4,
        mesh_path: str,
        mesh_name: str | None = None,
        bone_matrices=None,
        texture_surface: pygame.Surface | None = None,
        color: tuple[int, int, int] = (255, 255, 255),
        double_sided: bool = False,
        use_checker_fallback: bool = False,
        receive_shadows: bool = True,
        transparent: bool = False,
        bone_cache_key=None,
    ) -> None:
        vao = self.get_skinned_mesh_vao(mesh_path, mesh_name)
        if vao is None:
            return
        gltf_texture, bcf, mat_double_sided, mat_alpha_mode, mat_alpha_cutoff, mat_unlit = (
            self._get_gltf_material_info(mesh_path, mesh_name)
        )
        tex = self.get_texture(
            texture_surface if texture_surface is not None else gltf_texture,
            fallback_checker=use_checker_fallback,
        )
        tex.use(location=0)

        prog = self.skinned_mesh_program
        bone_tex, num_bones = self._get_bone_texture(bone_cache_key, bone_matrices)
        bone_tex.use(location=2)
        prog["u_bone_tex"].value = 2
        prog["u_num_bones"].value = num_bones
        prog["u_model"].write(model.to_gl_bytes())
        prog["u_normal_mat"].write(self._normal_matrix_bytes(model))
        prog["u_receive_shadows"].value = 1 if receive_shadows else 0
        prog["u_color"].value = (
            (color[0] / 255.0) * bcf[0],
            (color[1] / 255.0) * bcf[1],
            (color[2] / 255.0) * bcf[2],
        )
        prog["u_alpha"].value = bcf[3]
        if transparent or mat_alpha_mode == "BLEND":
            alpha_mode_int = 2
            is_transparent = True
        elif mat_alpha_mode == "MASK":
            alpha_mode_int = 1
            is_transparent = False
        else:
            alpha_mode_int = 0
            is_transparent = False
        prog["u_alpha_mode"].value = alpha_mode_int
        prog["u_alpha_cutoff"].value = mat_alpha_cutoff
        prog["u_unlit"].value = 1 if mat_unlit else 0

        self.ctx.enable(moderngl.DEPTH_TEST)
        if is_transparent:
            self.ctx.depth_mask = False
            self.ctx.enable(moderngl.BLEND)
            self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        else:
            self.ctx.depth_mask = True
            self.ctx.disable(moderngl.BLEND)
        self._apply_cull_mode(bool(double_sided or mat_double_sided), model)

        vao.render(moderngl.TRIANGLES)
        self.ctx.front_face = "ccw"
        self.ctx.depth_mask = True
        self.ctx.disable(moderngl.BLEND)

    def draw_particles(
        self,
        vertices: np.ndarray,
        view: Matrix4,
        proj: Matrix4,
        cam_right: tuple[float, float, float],
        cam_up: tuple[float, float, float],
        texture_surface: pygame.Surface | None = None,
        additive: bool = True,
    ) -> None:
        """Draw camera-facing billboard particles.

        ``vertices`` is a float32 (N, 12) array: center xyz | corner xy |
        uv uv | size | color rgba, with 6 vertices per particle.
        """
        if vertices is None or len(vertices) == 0:
            return
        arr = np.ascontiguousarray(vertices, dtype=np.float32)
        byte_len = arr.nbytes
        if self._particle_vbo is None or byte_len > self._particle_capacity:
            if self._particle_vao is not None:
                self._particle_vao.release()
            if self._particle_vbo is not None:
                self._particle_vbo.release()
            self._particle_capacity = max(byte_len, 8192)
            self._particle_vbo = self.ctx.buffer(reserve=self._particle_capacity)
            self._particle_vao = self.ctx.vertex_array(
                self.particle_program,
                [(self._particle_vbo, "3f 2f 2f 1f 4f",
                  "in_center", "in_corner", "in_uv", "in_size", "in_color")],
            )
        self._particle_vbo.write(arr.tobytes())
        prog = self.particle_program
        prog["u_view"].write(view.to_gl_bytes())
        prog["u_proj"].write(proj.to_gl_bytes())
        prog["u_cam_right"].value = cam_right
        prog["u_cam_up"].value = cam_up

        if texture_surface is not None:
            tex = self.get_texture(texture_surface, fallback_checker=False)
        else:
            tex = self._particle_texture
        tex.use(location=0)
        prog["u_tex"].value = 0

        self.ctx.enable(moderngl.DEPTH_TEST)
        self.ctx.depth_mask = False
        self.ctx.disable(moderngl.CULL_FACE)
        self.ctx.enable(moderngl.BLEND)
        if additive:
            self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE)
        else:
            self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        self._particle_vao.render(moderngl.TRIANGLES, vertices=len(arr))
        self.ctx.depth_mask = True
        self.ctx.disable(moderngl.BLEND)

    def draw_lines(
        self,
        vertices_xyz_rgb: np.ndarray,
        view: Matrix4,
        proj: Matrix4,
        depth_test: bool = True,
    ) -> None:
        """Draw 3D line segments from float32 array of shape (N, 6): x, y, z, r, g, b."""
        if vertices_xyz_rgb is None or len(vertices_xyz_rgb) == 0:
            return
        arr = np.ascontiguousarray(vertices_xyz_rgb, dtype=np.float32)
        byte_len = arr.nbytes
        if self._line_vbo is None or byte_len > self._line_capacity:
            if self._line_vao is not None:
                self._line_vao.release()
            if self._line_vbo is not None:
                self._line_vbo.release()
            self._line_capacity = max(byte_len, 4096)
            self._line_vbo = self.ctx.buffer(reserve=self._line_capacity)
            self._line_vao = self.ctx.vertex_array(
                self.line_program,
                [(self._line_vbo, "3f 3f", "in_pos", "in_color")],
            )
        self._line_vbo.write(arr.tobytes())
        self.line_program["u_view"].write(view.to_gl_bytes())
        self.line_program["u_proj"].write(proj.to_gl_bytes())
        if depth_test:
            self.ctx.enable(moderngl.DEPTH_TEST)
        else:
            self.ctx.disable(moderngl.DEPTH_TEST)
        self.ctx.disable(moderngl.CULL_FACE)
        self._line_vao.render(moderngl.LINES, vertices=len(arr))

    def get_texture_dynamic(self, surface: pygame.Surface, cache_key, version: int | None = None) -> object:
        """Return a texture for *surface* that is re-uploaded when *version* changes.

        Unlike ``get_texture`` (which caches permanently by surface id), this
        is for surfaces whose pixels change per-frame, e.g. rasterized UI.
        *cache_key* should be a stable per-widget identifier (e.g. entity).
        """
        w, h = surface.get_size()
        key = (cache_key, w, h)
        cached = self._dynamic_textures.get(key)
        if cached is not None:
            tex, cw, ch = cached[0], cached[1], cached[2]
            prev_ver = cached[3] if len(cached) >= 4 else None
            if (cw, ch) == (w, h):
                if version is not None and prev_ver == version:
                    self._dynamic_textures.move_to_end(key)
                    return tex
                raw = pygame.image.tobytes(surface, "RGBA", True)
                tex.write(raw)
                self._dynamic_textures[key] = (tex, w, h, version)
                self._dynamic_textures.move_to_end(key)
                return tex
            try:
                tex.release()
            except Exception:
                pass
            del self._dynamic_textures[key]
        raw = pygame.image.tobytes(surface, "RGBA", True)
        tex = self.ctx.texture((w, h), 4, raw)
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._dynamic_textures[key] = (tex, w, h, version)
        self._dynamic_textures.move_to_end(key)
        while len(self._dynamic_textures) > self._dynamic_texture_max:
            old_key, old_val = self._dynamic_textures.popitem(last=False)
            old_tex = old_val[0]
            try:
                old_tex.release()
            except Exception:
                pass
        return tex

    def draw_ui_quad(
        self,
        model: Matrix4,
        view: Matrix4,
        proj: Matrix4,
        texture_surface: pygame.Surface,
        cache_key=None,
        color: tuple[int, int, int, int] = (255, 255, 255, 255),
        version: int | None = None,
    ) -> None:
        """Draw an unlit, alpha-blended textured quad for world-space UI."""
        if texture_surface is None:
            return
        w, h = texture_surface.get_size()
        if w <= 0 or h <= 0:
            return
        tex = self.get_texture_dynamic(
            texture_surface,
            cache_key if cache_key is not None else id(texture_surface),
            version=version,
        )
        tex.use(location=0)

        prog = self.ui_program
        prog["u_model"].write(model.to_gl_bytes())
        prog["u_view"].write(view.to_gl_bytes())
        prog["u_proj"].write(proj.to_gl_bytes())
        prog["u_tex"].value = 0
        prog["u_color"].value = (
            color[0] / 255.0,
            color[1] / 255.0,
            color[2] / 255.0,
            (color[3] / 255.0) if len(color) >= 4 else 1.0,
        )

        self.ctx.enable(moderngl.DEPTH_TEST)
        self.ctx.disable(moderngl.CULL_FACE)
        self.ctx.enable(moderngl.BLEND)
        self.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        self._ui_quad_vao.render(moderngl.TRIANGLES)
        self.ctx.disable(moderngl.BLEND)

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
        for tex, _, _ in self._dynamic_textures.values():
            try:
                tex.release()
            except Exception:
                pass
        self._dynamic_textures.clear()
        for obj in (
            self._shadow_fbo, self._shadow_depth, self._line_vao, self._line_vbo,
            self._particle_vao, self._particle_vbo, self._particle_texture,
            self._ui_quad_vao, self._ui_quad_vbo,
        ):
            if obj is not None:
                try:
                    obj.release()
                except Exception:
                    pass
        self._shadow_fbo = None
        self._shadow_depth = None
        self._line_vao = None
        self._line_vbo = None
        self._particle_vao = None
        self._particle_vbo = None
        self._particle_capacity = 0
        self._particle_texture = None
        for vao in self._skinned_vaos.values():
            try:
                vao.release()
            except Exception:
                pass
        for vao in self._skinned_shadow_vaos.values():
            try:
                vao.release()
            except Exception:
                pass
        for vbo in self._skinned_vbos.values():
            try:
                vbo.release()
            except Exception:
                pass
        for vbo in self._skinned_pos_vbos.values():
            try:
                vbo.release()
            except Exception:
                pass
        self._skinned_vaos.clear()
        self._skinned_shadow_vaos.clear()
        self._skinned_vbos.clear()
        self._skinned_pos_vbos.clear()
        for vao in self._mesh_vaos.values():
            try:
                vao.release()
            except Exception:
                pass
        for vao in self._shadow_vaos.values():
            try:
                vao.release()
            except Exception:
                pass
        for vbo in self._mesh_vbos.values():
            try:
                vbo.release()
            except Exception:
                pass
        for vbo in self._mesh_pos_vbos.values():
            try:
                vbo.release()
            except Exception:
                pass
        self._mesh_vaos.clear()
        self._shadow_vaos.clear()
        self._mesh_vbos.clear()
        self._mesh_pos_vbos.clear()
        for tex in list(self._texture_cache.values()):
            try:
                tex.release()
            except Exception:
                pass
        self._texture_cache.clear()
        self._texture_keys_by_ref.clear()
        self._tracked_surf_refs.clear()
        self._gltf_texture_cache.clear()
        self._gltf_mat_cache.clear()
        self._bone_bytes_cache.clear()
        for tex, _ in list(self._bone_tex_cache.values()):
            try:
                tex.release()
            except Exception:
                pass
        self._bone_tex_cache.clear()
        for tex in list(self._dynamic_bone_textures.values()):
            try:
                tex.release()
            except Exception:
                pass
        self._dynamic_bone_textures.clear()
        self._mesh_bounds.clear()
        self._skinned_bounds.clear()
        for obj in (
            self._white_texture,
            self._checker_texture,
            self._overlay_texture,
            self._quad_vao,
            self._quad_vbo,
            self.mesh_program,
            self.shadow_program,
            self.line_program,
            self.quad_program,
            self.skinned_mesh_program,
            self.skinned_shadow_program,
            self.particle_program,
            self.ui_program,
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
