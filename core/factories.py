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


def create_sprite_physics_2d(world: "World", shape: str = "box",
                             name: str = "Physics Sprite",
                             color=(200, 200, 200), width: int = 64, height: int = 64,
                             image_path: str | None = None, position=None,
                             body_type: str = "dynamic") -> "Entity":
    """Create a 2D sprite with Rigidbody2D and a matching collider."""
    from core.components import (
        Transform, SpriteRenderer, Rigidbody2D, BoxCollider2D, CircleCollider2D,
    )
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
    entity.add_component(Rigidbody2D(body_type=body_type))
    if str(shape).lower() == "circle":
        entity.add_component(CircleCollider2D(radius=min(width, height) / 2.0))
    else:
        entity.add_component(BoxCollider2D(width=float(width), height=float(height)))
    return entity


_UI_ELEMENT_SPECS = {
    "panel": ("UI Panel", "image"),
    "button": ("UI Button", "button"),
    "text": ("UI Text", "text"),
    "checkbox": ("UI Check Box", "checkbox"),
}


def ensure_ui_canvas(world: "World", entity: "Entity",
                     ui_mode: str = "screen",
                     canvas_name: str = "Canvas") -> "Entity | None":
    """Guarantee ``entity`` has a ``UICanvasComponent`` ancestor in the hierarchy.

    If the entity (or any ancestor) already carries a canvas, returns None.
    Otherwise creates a ``canvas_name`` entity holding the canvas and inserts
    it between the entity and its current parent (or as a new root).
    Returns the created canvas entity, or None if one already existed.
    """
    from core.components.ui import UICanvasComponent, find_ui_canvas
    if find_ui_canvas(entity) is not None:
        return None
    mode = str(ui_mode or "screen").lower()
    if mode not in (UICanvasComponent.MODE_SCREEN, UICanvasComponent.MODE_WORLD):
        mode = UICanvasComponent.MODE_SCREEN
    canvas = world.create_entity(canvas_name)
    canvas.add_component(UICanvasComponent(mode=mode))
    old_parent = entity.parent
    if old_parent is not None:
        old_parent.remove_child(entity)
        old_parent.add_child(canvas)
    canvas.add_child(entity)
    return canvas


def offset_ui_descendants(canvas_entity: "Entity", dx: float, dy: float) -> int:
    """Shift ``x``/``y`` of every descendant's ``Transform3D`` by (dx, dy).

    Used when a canvas switches between screen and world mode so the UI
    layout stays centered instead of flying off to pixel-sized world coords.
    Returns the number of transforms modified.
    """
    from core.components import Transform3D
    modified = 0
    stack = list(getattr(canvas_entity, "children", ()))
    while stack:
        entity = stack.pop()
        stack.extend(getattr(entity, "children", ()))
        t3d = entity.get_component(Transform3D)
        if t3d is not None:
            t3d.x = float(t3d.x) + dx
            t3d.y = float(t3d.y) + dy
            modified += 1
    return modified


def create_ui_element(world: "World", kind: str = "panel",
                      name: str | None = None, position=None,
                      dimension: str = "2d", ui_mode: str = "screen",
                      parent: "Entity | None" = None) -> "Entity":
    """Create a UI element entity.

    In 2D scenes the entity gets a ``Transform``; in 3D scenes it gets a
    ``Transform3D``. The widget itself never carries ``UICanvasComponent`` —
    ``ensure_ui_canvas`` guarantees a canvas ancestor exists (creating a
    "Canvas" parent entity when needed), so a single root canvas controls the
    whole UI subtree via mode inheritance.
    """
    from core.components import Transform, Transform3D
    from core.components.ui import (
        TextRenderer, ButtonComponent, CheckBoxComponent, ImageRenderer,
    )
    kind = str(kind or "panel").lower()
    label, comp_kind = _UI_ELEMENT_SPECS.get(kind, _UI_ELEMENT_SPECS["panel"])
    entity = world.create_entity(name or label)
    is_3d = str(dimension).lower() == "3d"
    if is_3d:
        tr = Transform3D()
        entity.add_component(tr)
        if position is not None:
            try:
                tr.position = position
            except Exception:
                pass
    else:
        kwargs = {}
        if position is not None:
            try:
                kwargs["x"], kwargs["y"] = float(position[0]), float(position[1])
            except Exception:
                pass
        entity.add_component(Transform(**kwargs))
    if comp_kind == "button":
        entity.add_component(ButtonComponent(text="Button"))
    elif comp_kind == "text":
        entity.add_component(TextRenderer(text="Text"))
    elif comp_kind == "checkbox":
        entity.add_component(CheckBoxComponent())
    else:
        entity.add_component(ImageRenderer(color=(58, 66, 86), width=200.0, height=120.0))
    if parent is not None:
        parent.add_child(entity)
    ensure_ui_canvas(world, entity, ui_mode=ui_mode)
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
            {"label": "UI (Screen)", "icon": "fa5s.window-restore", "submenu": [
                {"label": "Panel", "kind": "ui", "args": ("panel", "screen")},
                {"label": "Button", "kind": "ui", "args": ("button", "screen")},
                {"label": "Text", "kind": "ui", "args": ("text", "screen")},
                {"label": "Check Box", "kind": "ui", "args": ("checkbox", "screen")},
            ]},
            {"label": "UI (World)", "icon": "fa5s.cube", "submenu": [
                {"label": "Panel", "kind": "ui", "args": ("panel", "world")},
                {"label": "Button", "kind": "ui", "args": ("button", "world")},
                {"label": "Text", "kind": "ui", "args": ("text", "world")},
                {"label": "Check Box", "kind": "ui", "args": ("checkbox", "world")},
            ]},
            {"label": "Skinned Mesh (.glb/.gltf)…", "icon": "fa5s.project-diagram", "kind": "skinned_mesh"},
            {"label": "Mesh Object (.obj)…", "icon": "fa5s.file-import", "kind": "mesh_object"},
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
            {"label": "Sprite + Box Physics", "kind": "sprite_physics", "args": ("box",)},
            {"label": "Sprite + Circle Physics", "kind": "sprite_physics", "args": ("circle",)},
        ]},
        {"label": "UI Element", "icon": "fa5s.window-restore", "submenu": [
            {"label": "Panel", "kind": "ui", "args": ("panel",)},
            {"label": "Button", "kind": "ui", "args": ("button",)},
            {"label": "Text", "kind": "ui", "args": ("text",)},
            {"label": "Check Box", "kind": "ui", "args": ("checkbox",)},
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
    elif kind == "sprite_physics":
        entity = create_sprite_physics_2d(
            world, shape=args[0] if args else "box",
            name=name or "Physics Sprite", position=position, **kwargs)
    elif kind == "ui":
        ui_kind = args[0] if args else "panel"
        ui_mode = args[1] if len(args) > 1 else "screen"
        entity = create_ui_element(world, kind=ui_kind,
                                   name=name, position=position,
                                   dimension=dimension, ui_mode=ui_mode,
                                   parent=parent)
        parent = None  # already parented inside create_ui_element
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
