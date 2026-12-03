import math
import pytest

from core.ecs import World
from core.vector import Vector2
from core.math3d import Vector3
from core.components import (
    Transform,
    Rigidbody2D,
    Transform3D,
    BoxCollider2D,
    BoxCollider3D,
    Rigidbody3D,
)
from core.systems.physics_system import PhysicsSystem
from core.systems.physics3d_system import Physics3DSystem
from editor.undo_manager import (
    UndoManager,
    DuplicateEntitiesCommand,
    CreateEntitiesCommand,
    RenameEntityCommand,
    TransformCommand,
)


def test_duplicate_entities_command_preserves_children_on_undo_redo():
    world = World()
    parent = world.create_entity("Parent")
    parent.add_component(Transform(x=10.0, y=20.0))
    child = world.create_entity("Child")
    child.add_component(Transform(x=5.0, y=5.0))
    parent.add_child(child)

    um = UndoManager()
    cmd = DuplicateEntitiesCommand(world, [parent])
    um.push(cmd)

    # Undo destroys parent + child
    um.undo()
    assert parent not in world.entities
    assert child not in world.entities
    assert world.get_entities_with(Transform) == []

    # Redo must restore BOTH parent and child into world, component cache, and parent link
    um.redo()
    assert parent in world.entities
    assert child in world.entities
    assert child.parent is parent
    assert child in parent.children
    assert set(world.get_entities_with(Transform)) == {parent, child}


def test_create_and_rename_entity_commands():
    world = World()
    e = world.create_entity("Hero")
    um = UndoManager()
    um.push(CreateEntitiesCommand(world, [e]))
    rename_cmd = RenameEntityCommand(world, e, "Hero", "Player")
    rename_cmd.execute()
    um.push(rename_cmd)

    assert e.name == "Player"
    assert world.get_entity_by_name("Player") is e

    um.undo()
    assert e.name == "Hero"
    assert world.get_entity_by_name("Hero") is e

    um.undo()
    assert e not in world.entities

    um.redo()
    assert e in world.entities
    um.redo()
    assert e.name == "Player"


def test_transform_command_restores_transform_and_collider_snapshot():
    world = World()
    entity = world.create_entity("Dragged")
    transform = entity.add_component(Transform(x=10.0, y=20.0))
    collider = entity.add_component(BoxCollider2D(width=30.0, height=40.0, offset_x=1.0, offset_y=2.0))

    start = {
        "kind": "2d",
        "x": transform.x,
        "y": transform.y,
        "rotation": transform.rotation,
        "scale_x": transform.scale_x,
        "scale_y": transform.scale_y,
        "colliders": [(collider, "box", (30.0, 40.0, 1.0, 2.0))],
    }
    transform.x = 15.0
    transform.y = 25.0
    collider.width = 50.0
    final = {
        "kind": "2d",
        "x": transform.x,
        "y": transform.y,
        "rotation": transform.rotation,
        "scale_x": transform.scale_x,
        "scale_y": transform.scale_y,
        "colliders": [(collider, "box", (50.0, 40.0, 1.0, 2.0))],
    }

    command = TransformCommand([entity], [start], [final])
    command.undo()
    assert (transform.x, transform.y) == (10.0, 20.0)
    assert collider.width == 30.0

    command.redo()
    assert (transform.x, transform.y) == (15.0, 25.0)
    assert collider.width == 50.0


def test_exponential_damping_stays_positive_on_large_dt():
    world = World()
    ps = PhysicsSystem(gravity_x=0.0, gravity_y=0.0)
    world.add_system(ps)

    e = world.create_entity("Damped2D")
    e.add_component(Transform(x=0.0, y=0.0))
    rb = e.add_component(Rigidbody2D(velocity_x=100.0, use_gravity=False, linear_damping=10.0))

    # With old (1 - damping * dt), dt=0.2 * 10 = 2.0 would clamp velocity to 0.0
    world.simulate(0.2)
    assert rb.velocity_x == pytest.approx(100.0 * math.exp(-2.0), rel=1e-5)

    world3d = World()
    ps3d = Physics3DSystem(gravity=Vector3.zero())
    world3d.add_system(ps3d)
    e3 = world3d.create_entity("Damped3D")
    e3.add_component(Transform3D(x=0.0, y=0.0, z=0.0))
    e3.add_component(BoxCollider3D(size=Vector3(1.0, 1.0, 1.0)))
    rb3 = e3.add_component(Rigidbody3D(velocity_x=100.0, use_gravity=False, linear_damping=10.0))

    world3d.simulate(0.2)
    assert rb3.velocity_x == pytest.approx(100.0 * math.exp(-2.0), rel=1e-5)


def test_3d_physics_solver_iterations_handles_stack():
    world = World()
    ps3d = Physics3DSystem(gravity=Vector3(0.0, -9.81, 0.0), solver_iterations=4)
    world.add_system(ps3d)

    floor = world.create_entity("Floor")
    floor.add_component(Transform3D(x=0.0, y=-0.5, z=0.0))
    floor.add_component(BoxCollider3D(size=Vector3(20.0, 1.0, 20.0)))
    floor.add_component(Rigidbody3D(body_type="static"))

    b1 = world.create_entity("Box1")
    b1.add_component(Transform3D(x=0.0, y=0.5, z=0.0))
    b1.add_component(BoxCollider3D(size=Vector3(1.0, 1.0, 1.0)))
    b1.add_component(Rigidbody3D(body_type="dynamic"))

    b2 = world.create_entity("Box2")
    b2.add_component(Transform3D(x=0.0, y=1.5, z=0.0))
    b2.add_component(BoxCollider3D(size=Vector3(1.0, 1.0, 1.0)))
    b2.add_component(Rigidbody3D(body_type="dynamic"))

    for _ in range(10):
        world.simulate(1.0 / 60.0)

    assert b1.get_component(Transform3D).y > -0.1
    assert b2.get_component(Transform3D).y > b1.get_component(Transform3D).y + 0.8
