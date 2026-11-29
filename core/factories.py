"""Entity factory helpers for creating common 2D/3D objects.

Used by the editor (GameObject menu, hierarchy context menu) and available
to game scripts so spawned objects get the right components for the scene
dimension.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.ecs import Entity, World
    from core.math3d import Vector3


# -- 2D ---------------------------------------------------------------------

def create_empty(world: "World", name: str = "New Entity", dimension: str = "2d",
                 position=None) -> "Entity":
    """Create an empty entity with the transform appropriate for the dimension."""
    entity = world.create_entity(name)
    if str(dimension).lower() == "3d":
        from core.components import Transform3D
        tr = Transform3D()
        entity.add_component(tr)
        if position is not None:
            tr.position = position
    else:
        from core.components import Transform
        if position is not None:
            try:
                entity.add_component(Transform(x=position[0], y=position[1]))
            except Exception:
                entity.add_component(Transform())
        else:
            entity.add_component(Transform())
    return entity


def create_sprite(world: "World", name: str = "Sprite", color=(255, 255, 255),
                  width: int = 64, height: int = 64,
                  image_path: str | None = None, position=None) -> "Entity":
    """Create a 2D sprite entity (Transform + SpriteRenderer)."""
    from core.components import Transform, SpriteRenderer
    entity = world.create_entity(name)
    kwargs = {}
    if position is not None:
        try:
            kwargs["x"], kwargs["y"] = float(position[0]), float(position[1])
        except Exception:
            pass
    entity.add_component(Transform(**kwargs))
    entity.add_component(SpriteRenderer(color=color, width=width, height=height,
                                         image_path=image_path))
    return entity


# -- 3D primitives ----------------------------------------------------------

_PRIMITIVES = ("cube", "plane", "sphere", "capsule")


def create_primitive_3d(world: "World", primitive: str = "cube",
                        name: str | None = None, position=None,
                        color=(255, 255, 255)) -> "Entity":
    """Create a 3D primitive entity (Transform3D + MeshRenderer)."""
    from core.components import Transform3D, MeshRenderer
    prim = str(primitive or "cube").lower()
    if prim not in _PRIMITIVES:
        prim = "cube"
    entity = world.create_entity(name or prim.capitalize())
    tr = Transform3D()
    entity.add_component(tr)
    if position is not None:
        tr.position = position
    entity.add_component(MeshRenderer(primitive=prim, color=color))
    return entity


def create_camera_3d(world: "World", name: str = "Camera 3D",
                     position=None) -> "Entity":
    """Create a 3D camera entity (Transform3D + Camera3D)."""
    from core.components import Transform3D, Camera3D
    from core.math3d import Vector3
    entity = world.create_entity(name)
    tr = Transform3D()
    entity.add_component(tr)
    if position is not None:
        tr.position = position
        tr.look_at(Vector3(0.0, 0.0, 0.0))
    else:
        tr.position = Vector3(0.0, 2.0, 8.0)
        tr.look_at(Vector3(0.0, 0.0, 0.0))
    entity.add_component(Camera3D(active=True, priority=0))
    return entity


def create_light_3d(world: "World", kind: str = "directional",
                    name: str | None = None, position=None) -> "Entity":
    """Create a 3D light entity. kind: 'directional' | 'point' | 'spot'."""
    from core.components import Transform3D
    from core.components.light3d import DirectionalLight3D, PointLight3D, SpotLight3D
    kind = str(kind or "directional").lower()
    labels = {"directional": "Directional Light", "point": "Point Light", "spot": "Spot Light"}
    entity = world.create_entity(name or labels.get(kind, "Light 3D"))
    tr = Transform3D()
    entity.add_component(tr)
    if position is not None:
        tr.position = position
    if kind == "point":
        entity.add_component(PointLight3D())
    elif kind == "spot":
        entity.add_component(SpotLight3D())
    else:
        entity.add_component(DirectionalLight3D())
    return entity


def create_particle_emitter_3d(world: "World", name: str = "Particle Emitter 3D",
                                position=None) -> "Entity":
    from core.components import Transform3D, ParticleEmitter3D
    entity = world.create_entity(name)
    tr = Transform3D()
    entity.add_component(tr)
    if position is not None:
        tr.position = position
    entity.add_component(ParticleEmitter3D(emission_rate=20.0))
    return entity


def create_skinned_mesh(world: "World", mesh_path: str,
                        name: str | None = None, position=None) -> "Entity":
    """Create a skinned mesh entity (Transform3D + SkinnedMeshRenderer + Animator3D)."""
    from core.components import Transform3D, SkinnedMeshRenderer, Animator3D
    entity = world.create_entity(name or "Skinned Mesh")
    tr = Transform3D()
    entity.add_component(tr)
    if position is not None:
        tr.position = position
    entity.add_component(SkinnedMeshRenderer(mesh_path=mesh_path))
    entity.add_component(Animator3D())
    return entity


def create_mesh_object(world: "World", mesh_path: str, name: str | None = None,
                       position=None) -> "Entity":
    """Create a static mesh entity from a .obj/.gltf path (MeshRenderer.mesh_path)."""
    from core.components import Transform3D, MeshRenderer
    entity = world.create_entity(name or "Mesh")
    tr = Transform3D()
    entity.add_component(tr)
    if position is not None:
        tr.position = position
    entity.add_component(MeshRenderer(mesh_path=mesh_path))
    return entity


# -- Physics presets --------------------------------------------------------

def create_physics_primitive_3d(world: "World", primitive: str = "cube",
                                name: str | None = None, position=None,
                                body_type: str = "dynamic") -> "Entity":
    """Create a 3D primitive with Transform3D + MeshRenderer + Rigidbody3D + matching collider."""
    from core.components import Transform3D, MeshRenderer, Rigidbody3D
    from core.components.colliders3d import BoxCollider3D, SphereCollider3D, CapsuleCollider3D
    prim = str(primitive or "cube").lower()
    if prim not in _PRIMITIVES:
        prim = "cube"
    entity = world.create_entity(name or f"{prim.capitalize()} (Physics)")
    tr = Transform3D()
    entity.add_component(tr)
    if position is not None:
        tr.position = position
    entity.add_component(MeshRenderer(primitive=prim))
    entity.add_component(Rigidbody3D(body_type=body_type))
    if prim == "sphere":
        entity.add_component(SphereCollider3D(radius=0.5))
    elif prim == "capsule":
        entity.add_component(CapsuleCollider3D(radius=0.5, height=1.0))
    elif prim == "plane":
        entity.add_component(BoxCollider3D(size=(10.0, 0.1, 10.0)))
    else:
        entity.add_component(BoxCollider3D(size=(1.0, 1.0, 1.0)))
    return entity


# -- Registry used by editor menus -------------------------------------------

def creation_options(dimension: str) -> list[dict]:
    """Return menu descriptors for the Create menu of the given dimension."""
    if str(dimension).lower() == "3d":
        return [
            {"label": "Create Empty", "icon": "fa5s.cube", "kind": "empty"},
            {"label": "3D Object", "icon": "fa5s.cubes", "submenu": [
                {"label": "Cube", "kind": "primitive", "args": ("cube",)},
                {"label": "Sphere", "kind": "primitive", "args": ("sphere",)},
                {"label": "Capsule", "kind": "primitive", "args": ("capsule",)},
                {"label": "Plane", "kind": "primitive", "args": ("plane",)},
            ]},
            {"label": "Camera 3D", "icon": "fa5s.video", "kind": "camera3d"},
            {"label": "Light 3D", "icon": "fa5s.lightbulb", "submenu": [
                {"label": "Directional Light", "kind": "light3d", "args": ("directional",)},
                {"label": "Point Light", "kind": "light3d", "args": ("point",)},
                {"label": "Spot Light", "kind": "light3d", "args": ("spot",)},
            ]},
            {"label": "Particle Emitter 3D", "icon": "fa5s.magic", "kind": "particles3d"},
            {"label": "Skinned Mesh (.glb/.gltf)…", "icon": "fa5s.project-diagram", "kind": "skinned_mesh"},
            {"label": "Mesh Object (.obj/.gltf)…", "icon": "fa5s.file-import", "kind": "mesh_object"},
            {"label": "Physics Object 3D", "icon": "fa5s.magnet", "submenu": [
                {"label": "Cube + Rigidbody", "kind": "physics3d", "args": ("cube",)},
                {"label": "Sphere + Rigidbody", "kind": "physics3d", "args": ("sphere",)},
                {"label": "Capsule + Rigidbody", "kind": "physics3d", "args": ("capsule",)},
                {"label": "Plane (Static)", "kind": "physics3d", "args": ("plane", "static")},
            ]},
        ]
    return [
        {"label": "Create Empty", "icon": "fa5s.cube", "kind": "empty"},
        {"label": "2D Object", "icon": "fa5s.image", "submenu": [
            {"label": "Sprite", "kind": "sprite"},
        ]},
    ]


def spawn_by_kind(world: "World", kind: str, dimension: str,
                  args=(), parent: "Entity | None" = None,
                  name: str | None = None, position=None, **kwargs) -> "Entity":
    """Create an entity of the given kind; used by editor menus and scripts."""
    if kind == "empty":
        entity = create_empty(world, name=name or "New Entity", dimension=dimension,
                              position=position)
    elif kind == "sprite":
        entity = create_sprite(world, name=name or "Sprite", position=position, **kwargs)
    elif kind == "primitive":
        entity = create_primitive_3d(world, args[0] if args else "cube",
                                     name=name, position=position, **kwargs)
    elif kind == "camera3d":
        entity = create_camera_3d(world, name=name or "Camera 3D", position=position)
    elif kind == "light3d":
        entity = create_light_3d(world, args[0] if args else "directional",
                                 name=name, position=position)
    elif kind == "particles3d":
        entity = create_particle_emitter_3d(world, name=name, position=position)
    elif kind == "skinned_mesh":
        path = kwargs.get("mesh_path") or (args[0] if args else None)
        if not path:
            raise ValueError("skinned_mesh requires a mesh_path")
        entity = create_skinned_mesh(world, path, name=name, position=position)
    elif kind == "mesh_object":
        path = kwargs.get("mesh_path") or (args[0] if args else None)
        if not path:
            raise ValueError("mesh_object requires a mesh_path")
        entity = create_mesh_object(world, path, name=name, position=position)
    elif kind == "physics3d":
        prim = args[0] if args else "cube"
        body_type = args[1] if len(args) > 1 else "dynamic"
        entity = create_physics_primitive_3d(world, prim, name=name,
                                             position=position, body_type=body_type)
    else:
        raise ValueError(f"Unknown spawn kind: {kind!r}")

    if parent is not None:
        parent.add_child(entity)
    return entity
