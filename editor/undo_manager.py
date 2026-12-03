from core.components import Transform, Transform3D, SpriteRenderer
from core.components import TilemapComponent

class Command:
    def execute(self):
        raise NotImplementedError
    
    def undo(self):
        raise NotImplementedError
    
    def redo(self):
        self.execute()

class UndoManager:
    def __init__(self, main_window=None):
        self.undo_stack = []
        self.redo_stack = []
        self.max_stack = 50
        self.main_window = main_window

    def _notify_scene_changed(self):
        mw = self.main_window
        if mw is not None and hasattr(mw, "mark_scene_dirty"):
            mw.mark_scene_dirty()

    def push(self, command):
        self.undo_stack.append(command)
        self.redo_stack.clear()
        if len(self.undo_stack) > self.max_stack:
            self.undo_stack.pop(0)
        self._notify_scene_changed()
        # print(f"Pushed command: {type(command).__name__}")

    def undo(self):
        if not self.undo_stack:
            return
        
        command = self.undo_stack.pop()
        try:
            command.undo()
            self.redo_stack.append(command)
            # print(f"Undid {type(command).__name__}")
            if self.main_window:
                self.main_window.hierarchy_dock.refresh()
                # Update inspector if selection matches
                if self.main_window.inspector_dock.current_entities:
                    # Re-set entities to refresh UI values
                    self.main_window.inspector_dock.set_entities(self.main_window.inspector_dock.current_entities)
                vp = getattr(self.main_window, "viewport", None)
                if vp is not None and hasattr(vp, "mark_dirty"):
                    vp.mark_dirty()
                self._notify_scene_changed()
        except Exception as e:
            print(f"Undo failed: {e}")

    def redo(self):
        if not self.redo_stack:
            return
            
        command = self.redo_stack.pop()
        try:
            command.redo()
            self.undo_stack.append(command)
            # print(f"Redid {type(command).__name__}")
            if self.main_window:
                self.main_window.hierarchy_dock.refresh()
                if self.main_window.inspector_dock.current_entities:
                    self.main_window.inspector_dock.set_entities(self.main_window.inspector_dock.current_entities)
                vp = getattr(self.main_window, "viewport", None)
                if vp is not None and hasattr(vp, "mark_dirty"):
                    vp.mark_dirty()
                self._notify_scene_changed()
        except Exception as e:
            print(f"Redo failed: {e}")

class DeleteEntitiesCommand(Command):
    def __init__(self, world, entities):
        self.world = world
        self.entities = list(entities) # Copy list
        self.indices = [] # List of (entity, parent, index_in_parent, index_in_world)
        self._restore = [] # (entity, parent, idx_parent, idx_world) for whole subtrees, parents first

        # Capture state for every entity in the deleted subtrees (destroy_entity
        # recursively removes children, so undo must restore them too).
        seen = set()

        def capture(entity, parent):
            if entity in seen:
                return
            seen.add(entity)
            idx_in_parent = -1
            if parent is not None and entity in parent.children:
                idx_in_parent = parent.children.index(entity)
            idx_in_world = -1
            entity_set = getattr(self.world, '_entity_set', None)
            in_world = entity_set is not None and entity in entity_set or (
                entity_set is None and entity in self.world.entities
            )
            if in_world:
                idx_map = getattr(self.world, '_entity_index', None)
                if idx_map is not None and entity in idx_map:
                    idx_in_world = idx_map[entity]
                else:
                    try:
                        idx_in_world = self.world.entities.index(entity)
                    except ValueError:
                        idx_in_world = -1
            self._restore.append({
                'entity': entity,
                'parent': parent,
                'idx_parent': idx_in_parent,
                'idx_world': idx_in_world,
            })
            for child in list(entity.children):
                capture(child, entity)

        for entity in self.entities:
            capture(entity, entity.parent)
            parent = entity.parent
            idx_in_parent = -1
            if parent:
                if entity in parent.children:
                    idx_in_parent = parent.children.index(entity)

            idx_in_world = -1
            if entity in getattr(self.world, '_entity_set', self.world.entities):
                idx_map = getattr(self.world, '_entity_index', None)
                if idx_map is not None and entity in idx_map:
                    idx_in_world = idx_map[entity]
                else:
                    idx_in_world = self.world.entities.index(entity)

            self.indices.append({
                'entity': entity,
                'parent': parent,
                'idx_parent': idx_in_parent,
                'idx_world': idx_in_world
            })

    def execute(self):
        # The actual deletion logic.
        # Note: If called from outside (e.g. key press), the deletion might happen there.
        # But for Redo, we need this.
        # And usually we construct command, execute it, then push.
        for item in self.indices:
            entity = item['entity']
            if entity in getattr(self.world, '_entity_set', self.world.entities):
                self.world.destroy_entity(entity)

    def undo(self):
        # Restore parents before children so hierarchy links resolve correctly.
        entity_set = getattr(self.world, '_entity_set', None)

        for item in self._restore:
            entity = item['entity']
            if entity_set is not None and entity in entity_set:
                continue
            if entity_set is None and entity in self.world.entities:
                continue
            parent = item['parent']
            idx_parent = item['idx_parent']
            idx_world = item['idx_world']

            # Add back to world
            if idx_world >= 0 and idx_world <= len(self.world.entities):
                self.world.entities.insert(idx_world, entity)
            else:
                self.world.entities.append(entity)
            self.world._register_entity(entity)
            self.world._sync_entity_indices()

            # Re-register components and groups so systems/queries see the entity
            for component in entity.components.values():
                self.world.on_component_added(entity, component)
            for group in entity.groups:
                self.world.on_entity_group_changed(entity, group, added=True)

            # Add back to parent
            if parent is not None and parent is not entity:
                entity.parent = parent
                if entity not in parent.children:
                    if idx_parent >= 0 and idx_parent <= len(parent.children):
                        parent.children.insert(idx_parent, entity)
                    else:
                        parent.children.append(entity)
            else:
                entity.parent = None

    def redo(self):
        self.execute()

class DuplicateEntitiesCommand(Command):
    def __init__(self, world, new_entities):
        self.world = world
        self.new_entities = list(new_entities)
        # Capture full subtree in pre-order (parents before children) so redo
        # re-registers every child entity, component, group, and parent link.
        self._subtree = []
        seen = set()

        def _collect(ent):
            if ent in seen:
                return
            seen.add(ent)
            self._subtree.append((ent, ent.parent))
            for child in getattr(ent, "children", ()):
                _collect(child)

        for e in self.new_entities:
            _collect(e)

    def execute(self):
        entity_set = getattr(self.world, "_entity_set", None)
        for entity, parent in self._subtree:
            already_present = (
                entity in entity_set
                if entity_set is not None
                else entity in self.world.entities
            )
            if not already_present:
                self.world.entities.append(entity)
                self.world._register_entity(entity)
                self.world._sync_entity_indices()

                for component in entity.all_components():
                    self.world.on_component_added(entity, component)

                for group in entity.groups:
                    self.world.on_entity_group_changed(entity, group, added=True)

            if parent is not None and parent is not entity:
                if entity not in parent.children:
                    parent.add_child(entity)
            else:
                entity.parent = None

    def undo(self):
        for entity in self.new_entities:
            if entity in getattr(self.world, '_entity_set', self.world.entities):
                self.world.destroy_entity(entity)

    def redo(self):
        self.execute()


class CreateEntitiesCommand(DuplicateEntitiesCommand):
    """Undoable command for newly created/spawned entities (and their subtrees)."""
    pass


class RenameEntityCommand(Command):
    def __init__(self, world, entity, old_name: str, new_name: str):
        self.world = world
        self.entity = entity
        self.old_name = old_name
        self.new_name = new_name

    def _apply(self, name: str):
        if self.world and hasattr(self.world, "rename_entity"):
            self.world.rename_entity(self.entity, name)
        else:
            self.entity.name = name

    def execute(self):
        self._apply(self.new_name)

    def undo(self):
        self._apply(self.old_name)

    def redo(self):
        self.execute()

class TransformCommand(Command):
    def __init__(self, entities, initial_states, final_states):
        self.entities = entities
        self.initial_states = initial_states # List of dicts {'x':..., 'y':..., ...}
        self.final_states = final_states

    @staticmethod
    def _apply_colliders(state):
        # Collider dimension snapshots stored by the viewport so gizmo scale
        # drags can be undone/redoed together with the transform.
        if not state:
            return
        for comp, kind, vals in state.get('colliders') or ():
            if kind == 'box':
                comp.width, comp.height = vals[0], vals[1]
                comp.offset_x, comp.offset_y = vals[2], vals[3]
            elif kind == 'circle':
                comp.radius = vals[0]
                comp.offset_x, comp.offset_y = vals[1], vals[2]

    def undo(self):
        for i, entity in enumerate(self.entities):
            state = self.initial_states[i]
            t = entity.get_component(Transform)
            if t:
                t.x = state['x']
                t.y = state['y']
                t.rotation = state['rotation']
                t.scale_x = state['scale_x']
                t.scale_y = state['scale_y']
            self._apply_colliders(state)

    def redo(self):
        for i, entity in enumerate(self.entities):
            state = self.final_states[i]
            t = entity.get_component(Transform)
            if t:
                t.x = state['x']
                t.y = state['y']
                t.rotation = state['rotation']
                t.scale_x = state['scale_x']
                t.scale_y = state['scale_y']
            self._apply_colliders(state)

class Transform3DCommand(Command):
    def __init__(self, entities, initial_states, final_states):
        self.entities = list(entities)
        self.initial_states = initial_states
        self.final_states = final_states

    @staticmethod
    def _apply(entities, states):
        for i, entity in enumerate(entities):
            state = states[i]
            if not state:
                continue
            t = entity.get_component(Transform3D)
            if t is None:
                continue
            t.set_position(state["x"], state["y"], state["z"])
            t.rotation = state["rotation"]
            t.scale_x = state["scale_x"]
            t.scale_y = state["scale_y"]
            t.scale_z = state["scale_z"]

    def undo(self):
        self._apply(self.entities, self.initial_states)

    def redo(self):
        self._apply(self.entities, self.final_states)

class PropertyChangeCommand(Command):
    def __init__(self, entities, component_type, attr_name, old_values, new_value):
        self.entities = entities
        self.component_type = component_type
        self.attr_name = attr_name
        self.old_values = old_values # List of values corresponding to entities
        self.new_value = new_value   # Single value applied to all

    def undo(self):
        for i, entity in enumerate(self.entities):
            comp = entity.get_component(self.component_type)
            if comp:
                setattr(comp, self.attr_name, self.old_values[i])

    def redo(self):
        for entity in self.entities:
            comp = entity.get_component(self.component_type)
            if comp:
                setattr(comp, self.attr_name, self.new_value)

class PerEntityPropertyChangeCommand(Command):
    """Undoable property change where each entity gets its own new value.

    Used when editing one component of a vector-valued property (e.g. pivot.x)
    so the untouched components keep their per-entity values.
    """

    def __init__(self, entities, component_type, attr_name, old_values, new_values):
        self.entities = entities
        self.component_type = component_type
        self.attr_name = attr_name
        self.old_values = list(old_values)
        self.new_values = list(new_values)

    def undo(self):
        for entity, old in zip(self.entities, self.old_values):
            comp = entity.get_component(self.component_type)
            if comp:
                setattr(comp, self.attr_name, old)

    def redo(self):
        for entity, new in zip(self.entities, self.new_values):
            comp = entity.get_component(self.component_type)
            if comp:
                setattr(comp, self.attr_name, new)


class MultiPropertyChangeCommand(Command):
    def __init__(self, entities, component_type, attr_names, old_values_list, new_values):
        self.entities = entities
        self.component_type = component_type
        self.attr_names = attr_names
        self.old_values_list = old_values_list
        self.new_values = new_values

    def undo(self):
        for i, entity in enumerate(self.entities):
            comp = entity.get_component(self.component_type)
            if not comp:
                continue
            for attr_name, old_values in zip(self.attr_names, self.old_values_list):
                setattr(comp, attr_name, old_values[i])

    def redo(self):
        for entity in self.entities:
            comp = entity.get_component(self.component_type)
            if not comp:
                continue
            for attr_name, new_value in zip(self.attr_names, self.new_values):
                setattr(comp, attr_name, new_value)

class EntityPropertyChangeCommand(Command):
    def __init__(self, entities, getter, setter, old_values, new_value):
        self.entities = entities
        self.getter = getter
        self.setter = setter
        self.old_values = old_values
        self.new_value = new_value

    def undo(self):
        for i, entity in enumerate(self.entities):
            self.setter(entity, self.old_values[i])

    def redo(self):
        for entity in self.entities:
            self.setter(entity, self.new_value)


class TilemapEditCommand(Command):
    """
    Undoable set of tile edits for one tilemap layer.

    changes: list of (x, y, old_value, new_value)
    """

    def __init__(self, entity, layer_index: int, changes: list[tuple[int, int, int, int]]):
        self.entity = entity
        self.layer_index = int(layer_index)
        self.changes = [(int(x), int(y), int(old), int(new)) for (x, y, old, new) in (changes or [])]

    def _apply(self, use_new: bool):
        if not self.entity:
            return
        tilemap = self.entity.get_component(TilemapComponent)
        if not tilemap or not tilemap.layers:
            return
        idx = max(0, min(self.layer_index, len(tilemap.layers) - 1))
        layer = tilemap.layers[idx]
        for x, y, old_value, new_value in self.changes:
            # Use world coordinates for infinite expansion
            layer.set_world(x, y, new_value if use_new else old_value)

    def execute(self):
        self._apply(True)

    def undo(self):
        self._apply(False)

    def redo(self):
        self._apply(True)
