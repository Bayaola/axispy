import pytest
from core.ecs import Entity, Component
from conftest import SimpleComponent, AnotherComponent, DestroyableComponent


class TestEntityCreation:
    """Tests for entity creation and basic properties."""
    
    def test_entity_has_unique_id(self):
        """Each entity should have a unique ID."""
        entity1 = Entity("Entity1")
        entity2 = Entity("Entity2")
        assert entity1.id != entity2.id
    
    def test_entity_name(self):
        """Entity should store its name."""
        entity = Entity("MyEntity")
        assert entity.name == "MyEntity"
    
    def test_entity_default_name(self):
        """Entity should have default name if not provided."""
        entity = Entity()
        assert entity.name == "GameObject"
    
    def test_entity_repr(self):
        """Entity should have a readable string representation."""
        entity = Entity("TestEntity")
        repr_str = repr(entity)
        assert "TestEntity" in repr_str
        assert "Entity" in repr_str


class TestEntityComponents:
    """Tests for component management on entities."""
    
    def test_add_component(self, entity):
        """Should be able to add a component to an entity."""
        component = SimpleComponent(42)
        entity.add_component(component)
        assert entity.get_component(SimpleComponent) is component
    
    def test_get_component(self, entity):
        """Should retrieve added component by type."""
        component = SimpleComponent(100)
        entity.add_component(component)
        retrieved = entity.get_component(SimpleComponent)
        assert retrieved is component
        assert retrieved.value == 100
    
    def test_get_nonexistent_component(self, entity):
        """Should return None for non-existent component."""
        result = entity.get_component(SimpleComponent)
        assert result is None
    
    def test_remove_component(self, entity):
        """Should be able to remove a component."""
        component = SimpleComponent()
        entity.add_component(component)
        entity.remove_component(SimpleComponent)
        assert entity.get_component(SimpleComponent) is None
    
    def test_remove_nonexistent_component(self, entity):
        """Removing non-existent component should not raise."""
        entity.remove_component(SimpleComponent)
    
    def test_multiple_components(self, entity):
        """Entity should support multiple different component types."""
        comp1 = SimpleComponent(1)
        comp2 = AnotherComponent("test")
        entity.add_component(comp1)
        entity.add_component(comp2)
        
        assert entity.get_component(SimpleComponent) is comp1
        assert entity.get_component(AnotherComponent) is comp2
    
    def test_get_components_by_base_type(self, entity):
        """Should retrieve all components of a type including subclasses."""
        class BaseComp(Component):
            pass
        
        class DerivedComp(BaseComp):
            pass
        
        base = BaseComp()
        derived = DerivedComp()
        entity.add_component(base)
        entity.add_component(derived)
        
        components = entity.get_components(BaseComp)
        assert len(components) == 2
        assert base in components
        assert derived in components


class TestEntityHierarchy:
    """Tests for parent-child entity relationships."""
    
    def test_add_child(self, world):
        """Should be able to add a child entity."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        
        assert child in parent.children
        assert child.parent is parent
    
    def test_remove_child(self, world):
        """Should be able to remove a child entity."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        parent.remove_child(child)
        
        assert child not in parent.children
        assert child.parent is None
    
    def test_get_child_by_name(self, world):
        """Should retrieve child by name."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        
        retrieved = parent.get_child("Child")
        assert retrieved is child
    
    def test_get_nonexistent_child(self, world):
        """Should return None for non-existent child."""
        parent = world.create_entity("Parent")
        result = parent.get_child("NonExistent")
        assert result is None
    
    def test_get_children(self, world):
        """Should return list of children."""
        parent = world.create_entity("Parent")
        child1 = world.create_entity("Child1")
        child2 = world.create_entity("Child2")
        parent.add_child(child1)
        parent.add_child(child2)
        
        children = parent.get_children()
        assert len(children) == 2
        assert child1 in children
        assert child2 in children
    
    def test_get_children_copy(self, world):
        """Should return a copy of children list."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        
        children_copy = parent.get_children_copy()
        children_copy.append(world.create_entity("Fake"))
        
        assert len(parent.children) == 1


class TestEntityGroups:
    """Tests for entity group management."""
    
    def test_add_group(self, world):
        """Should be able to add entity to a group."""
        entity = world.create_entity("Entity")
        entity.add_group("Enemies")
        assert entity.has_group("Enemies")
    
    def test_remove_group(self, world):
        """Should be able to remove entity from a group."""
        entity = world.create_entity("Entity")
        entity.add_group("Enemies")
        entity.remove_group("Enemies")
        assert not entity.has_group("Enemies")
    
    def test_has_group(self, world):
        """Should check if entity is in a group."""
        entity = world.create_entity("Entity")
        assert not entity.has_group("Enemies")
        entity.add_group("Enemies")
        assert entity.has_group("Enemies")
    
    def test_multiple_groups(self, world):
        """Entity should support multiple groups."""
        entity = world.create_entity("Entity")
        entity.add_group("Enemies")
        entity.add_group("Visible")
        
        assert entity.has_group("Enemies")
        assert entity.has_group("Visible")


class TestEntityTags:
    """Tests for entity tag management."""
    
    def test_add_tag(self, entity):
        """Should be able to add a tag to an entity."""
        entity.add_tag("boss")
        assert entity.has_tag("boss")
    
    def test_remove_tag(self, entity):
        """Should be able to remove a tag from an entity."""
        entity.add_tag("boss")
        entity.remove_tag("boss")
        assert not entity.has_tag("boss")
    
    def test_has_tag(self, entity):
        """Should check if entity has a tag."""
        assert not entity.has_tag("boss")
        entity.add_tag("boss")
        assert entity.has_tag("boss")
    
    def test_multiple_tags(self, entity):
        """Entity should support multiple tags."""
        entity.add_tag("boss")
        entity.add_tag("flying")
        
        assert entity.has_tag("boss")
        assert entity.has_tag("flying")


class TestEntityVisibility:
    """Tests for entity visibility control."""
    
    def test_entity_visible_by_default(self, entity):
        """Entity should be visible by default."""
        assert entity.is_visible()
    
    def test_hide_entity(self, entity):
        """Should be able to hide an entity."""
        entity.hide()
        assert not entity.is_visible()
    
    def test_show_entity(self, entity):
        """Should be able to show a hidden entity."""
        entity.hide()
        entity.show()
        assert entity.is_visible()
    
    def test_hide_propagates_to_children(self, world):
        """Hiding parent should hide children."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        
        parent.hide()
        assert not parent.is_visible()
        assert not child.is_visible()
    
    def test_show_propagates_to_children(self, world):
        """Showing parent should show children."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        parent.hide()
        
        parent.show()
        assert parent.is_visible()
        assert child.is_visible()


class TestEntityPhysicsProcessing:
    """Tests for entity physics processing control."""
    
    def test_physics_processing_enabled_by_default(self, entity):
        """Physics processing should be enabled by default."""
        assert entity.is_physics_processing()
    
    def test_disable_physics_processing(self, entity):
        """Should be able to disable physics processing."""
        entity.process_physics(False)
        assert not entity.is_physics_processing()
    
    def test_enable_physics_processing(self, entity):
        """Should be able to enable physics processing."""
        entity.process_physics(False)
        entity.process_physics(True)
        assert entity.is_physics_processing()
    
    def test_physics_processing_propagates_to_children(self, world):
        """Physics processing change should propagate to children."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        
        parent.process_physics(False)
        assert not parent.is_physics_processing()
        assert not child.is_physics_processing()


class TestEntityLayer:
    """Tests for entity layer management."""
    
    def test_entity_default_layer(self, entity):
        """Entity should have 'Default' layer by default."""
        assert entity.layer == "Default"
    
    def test_set_layer(self, entity):
        """Should be able to set entity layer."""
        entity.set_layer("UI")
        assert entity.layer == "UI"
    
    def test_set_layer_propagates_to_children(self, world):
        """Setting layer should propagate to children."""
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        parent.add_child(child)
        
        parent.set_layer("UI")
        assert parent.layer == "UI"
        assert child.layer == "UI"


class TestEntityDestroy:
    """Tests for entity destruction."""
    
    def test_destroy_entity_without_world(self):
        """Destroying entity without world should return False."""
        entity = Entity("Orphan")
        result = entity.destroy()
        assert result is False
    
    def test_destroy_entity_with_world(self, world):
        """Destroying entity with world should return True."""
        entity = world.create_entity("ToDestroy")
        result = entity.destroy()
        assert result is True
        assert entity not in world.entities
        assert entity.world is None
        assert entity.destroy() is False

    def test_reregister_entity_restores_world(self, world):
        """Re-registering an entity (e.g. Undo) should restore entity.world."""
        entity = world.create_entity("Restorable")
        entity.destroy()
        assert entity.world is None
        world.entities.append(entity)
        world._register_entity(entity)
        assert entity.world is world


class TestTransformDoubleBuffering:
    def test_simulate_reuses_snapshot_dicts_and_static_tuples(self, world):
        from core.components import Transform

        static_ent = world.create_entity("Static")
        static_ent.add_component(Transform(x=10.0, y=20.0))
        mover = world.create_entity("Mover")
        mover_tr = Transform(x=0.0, y=0.0)
        mover.add_component(mover_tr)

        world.sync_interpolation_state()
        buffer_ids = {id(world._transform_prev_states), id(world._transform_curr_states)}
        assert len(buffer_ids) == 2
        static_tuple_id = id(world._transform_curr_states[static_ent.id])

        for step in range(1, 6):
            mover_tr.x = float(step * 10)
            world.simulate(0.016)
            assert id(world._transform_prev_states) in buffer_ids
            assert id(world._transform_curr_states) in buffer_ids
            assert world._transform_prev_states is not world._transform_curr_states
            assert id(world._transform_curr_states[static_ent.id]) == static_tuple_id

        mid = world.get_interpolated_transform(mover, 0.5)
        assert mid[0] == pytest.approx(45.0)


class TestLazyTransformPropagation:
    """Verify lazy Transform propagation matches eager math without redundant walks."""

    @staticmethod
    def _eager_reference_step(state, op, arg):
        import math
        cx, cy, rot, sx, sy = state["c"]
        gx, gy, grot, gsx, gsy = state["g"]
        px, py, prot, psx, psy = state["p"]

        def apply_to_desc(dx, dy, d_rot, srx, sry, piv_x, piv_y, x, y, r, lsx, lsy):
            vx = (x - piv_x) * srx
            vy = (y - piv_y) * sry
            if d_rot != 0:
                rad = math.radians(d_rot)
                ca, sa = math.cos(rad), math.sin(rad)
                vx, vy = vx * ca - vy * sa, vx * sa + vy * ca
            nx = piv_x + dx + vx
            ny = piv_y + dy + vy
            nr = (r + d_rot) % 360 if d_rot != 0 else r
            nsx = lsx * srx if srx != 1.0 else lsx
            nsy = lsy * sry if sry != 1.0 else lsy
            return nx, ny, nr, nsx, nsy

        if op == "x":
            dx, dy, ox = arg - px, 0.0, px
            px = arg
            dx_rot, srx, sry, piv_x, piv_y = 0.0, 1.0, 1.0, ox, py
        elif op == "y":
            dx, dy, oy = 0.0, arg - py, py
            py = arg
            dx_rot, srx, sry, piv_x, piv_y = 0.0, 1.0, 1.0, px, oy
        elif op == "rot":
            dx, dy = 0.0, 0.0
            dx_rot = arg - prot
            prot = arg % 360
            srx, sry, piv_x, piv_y = 1.0, 1.0, px, py
        elif op == "sx":
            dx, dy, dx_rot = 0.0, 0.0, 0.0
            srx = arg / psx if psx != 0 else 1.0
            sry = 1.0
            psx = arg
            piv_x, piv_y = px, py
        elif op == "sy":
            dx, dy, dx_rot = 0.0, 0.0, 0.0
            srx = 1.0
            sry = arg / psy if psy != 0 else 1.0
            psy = arg
            piv_x, piv_y = px, py
        elif op == "translate":
            dx, dy = arg
            piv_x, piv_y = px, py
            px += dx
            py += dy
            dx_rot, srx, sry = 0.0, 1.0, 1.0
        state["p"] = (px, py, prot, psx, psy)
        ocx, ocy = cx, cy
        cx, cy, rot, sx, sy = apply_to_desc(
            dx, dy, dx_rot, srx, sry, piv_x, piv_y, cx, cy, rot, sx, sy
        )
        state["c"] = (cx, cy, rot, sx, sy)
        gx, gy, grot, gsx, gsy = apply_to_desc(
            cx - ocx, cy - ocy, dx_rot, srx, sry, ocx, ocy, gx, gy, grot, gsx, gsy
        )
        state["g"] = (gx, gy, grot, gsx, gsy)

    def test_lazy_deferral_and_exact_equivalence_through_hierarchy(self, world, monkeypatch):
        import math
        from core.components import Transform

        Transform._pending_count = 0
        parent = world.create_entity("Parent")
        child = world.create_entity("Child")
        grand = world.create_entity("Grand")
        sibling = world.create_entity("Sibling")
        sibling_child = world.create_entity("SiblingChild")

        pt = parent.add_component(Transform(10.0, -5.0, rotation=15.0, scale_x=1.5, scale_y=2.0))
        ct = child.add_component(Transform(25.0, 10.0, rotation=30.0, scale_x=0.5, scale_y=1.2))
        gt = grand.add_component(Transform(40.0, -12.0, rotation=270.0, scale_x=2.0, scale_y=0.75))
        st = sibling.add_component(Transform(-5.0, 14.0, rotation=45.0, scale_x=1.0, scale_y=1.0))
        sct = sibling_child.add_component(Transform(-15.0, 20.0, rotation=10.0, scale_x=1.0, scale_y=1.0))

        parent.add_child(child)
        parent.add_child(sibling)
        child.add_child(grand)
        sibling.add_child(sibling_child)

        flush_calls = []
        orig_flush = Transform._flush_children

        def tracked_flush(tr_self):
            flush_calls.append(tr_self.entity.name if tr_self.entity else None)
            return orig_flush(tr_self)

        monkeypatch.setattr(Transform, "_flush_children", tracked_flush)

        # Reference eager state
        ref = {
            "p": (10.0, -5.0, 15.0, 1.5, 2.0),
            "c": (25.0, 10.0, 30.0, 0.5, 1.2),
            "g": (40.0, -12.0, 270.0, 2.0, 0.75),
        }
        ops = [
            ("x", 35.0),
            ("y", 42.0),
            ("rot", 105.0),
            ("sx", 3.0),
            ("sy", 1.0),
            ("translate", (-12.5, 7.25)),
            ("rot", 220.0),
            ("sx", 1.25),
            ("y", -8.0),
        ]
        # Mutate parent many times — zero child flushes should occur yet
        for op, arg in ops:
            self._eager_reference_step(ref, op, arg)
            if op == "x":
                pt.x = arg
            elif op == "y":
                pt.y = arg
            elif op == "rot":
                pt.rotation = arg
            elif op == "sx":
                pt.scale_x = arg
            elif op == "sy":
                pt.scale_y = arg
            elif op == "translate":
                pt.translate(*arg)

        # Even reading parent itself does not flush children
        assert pt.x == pytest.approx(ref["p"][0])
        assert pt.y == pytest.approx(ref["p"][1])
        assert flush_calls == []
        assert Transform._pending_count == 1

        # Reading grandchild flushes Parent -> Child -> Grand, but NOT SiblingChild
        assert gt.x == pytest.approx(ref["g"][0], abs=1e-6)
        assert gt.y == pytest.approx(ref["g"][1], abs=1e-6)
        assert gt.rotation == pytest.approx(ref["g"][2], abs=1e-6)
        assert gt.scale_x == pytest.approx(ref["g"][3], abs=1e-6)
        assert gt.scale_y == pytest.approx(ref["g"][4], abs=1e-6)

        assert ct.x == pytest.approx(ref["c"][0], abs=1e-6)
        assert ct.y == pytest.approx(ref["c"][1], abs=1e-6)
        assert ct.rotation == pytest.approx(ref["c"][2], abs=1e-6)
        assert ct.scale_x == pytest.approx(ref["c"][3], abs=1e-6)
        assert ct.scale_y == pytest.approx(ref["c"][4], abs=1e-6)

        assert flush_calls == ["Parent", "Child"]
        # Sibling received Parent's flush and queued pending for SiblingChild
        assert Transform._pending_count == 1
        _ = sct.x
        assert Transform._pending_count == 0

    def test_interleaved_parent_child_mutation_and_reparenting(self, world):
        from core.components import Transform

        Transform._pending_count = 0
        p = world.create_entity("P")
        c = world.create_entity("C")
        g = world.create_entity("G")
        late = world.create_entity("Late")

        pt = p.add_component(Transform(0.0, 0.0))
        ct = c.add_component(Transform(10.0, 0.0))
        gt = g.add_component(Transform(20.0, 0.0))
        lt = late.add_component(Transform(5.0, 5.0))

        p.add_child(c)
        c.add_child(g)

        # Rotate parent 90 deg -> child should move to (0, 10), grand to (0, 20)
        pt.rotation = 90.0
        # Mutate child before anyone reads grand -> must preserve P-then-C order!
        ct.x += 5.0  # C moves from (0, 10) to (5, 10); G moves from (0, 20) to (5, 20)

        assert ct.x == pytest.approx(5.0, abs=1e-6)
        assert ct.y == pytest.approx(10.0, abs=1e-6)
        assert gt.x == pytest.approx(5.0, abs=1e-6)
        assert gt.y == pytest.approx(20.0, abs=1e-6)

        # Pending move before add_child must NOT affect newly added child
        pt.x = 100.0
        p.add_child(late)
        assert lt.x == pytest.approx(5.0, abs=1e-6)
        assert ct.x == pytest.approx(105.0, abs=1e-6)

        # Pending move before remove_child MUST flush to outgoing child, then detach
        pt.y = 50.0
        p.remove_child(late)
        assert lt.y == pytest.approx(55.0, abs=1e-6)
        pt.y = 500.0
        assert lt.y == pytest.approx(55.0, abs=1e-6)

        p.destroy()
        c.destroy()
        g.destroy()
        late.destroy()
        assert Transform._pending_count == 0

