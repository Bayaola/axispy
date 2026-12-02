from PyQt6.QtWidgets import QDockWidget, QTreeWidget, QTreeWidgetItem, QMenu, QFileDialog, QMessageBox, QAbstractItemView
from PyQt6.QtCore import Qt, QMimeData, QSize
from PyQt6.QtGui import QDrag, QKeySequence, QShortcut, QIcon, QPixmap
from core.components import CameraComponent, Camera3D
from core.serializer import SceneSerializer
from editor.undo_manager import DeleteEntitiesCommand, DuplicateEntitiesCommand, CreateEntitiesCommand, RenameEntityCommand
import qtawesome as qta
import tempfile, os
from editor.ui.engine_settings import theme_icon_color, theme_arrow_color

class HierarchyDock(QDockWidget):
    def __init__(self, scene, parent=None):
        super().__init__("Hierarchy", parent)
        self.scene = scene
        self.main_window = parent # Assuming parent is MainWindow
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(16, 16))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.open_context_menu)
        self.tree.itemChanged.connect(self.on_item_changed)

        self._rebuild_icons()
        self._apply_arrow_stylesheet()
        
        # Drag and drop settings
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.tree.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        
        # Override drag and drop events
        self.tree.dragEnterEvent = self.dragEnterEvent
        self.tree.dragMoveEvent = self.dragMoveEvent
        self.tree.dropEvent = self.dropEvent
        
        self.setWidget(self.tree)
        
        # Shortcuts
        self.delete_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.tree, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.delete_shortcut.activated.connect(self.delete_selected_entities)
        
        self.duplicate_shortcut = QShortcut(QKeySequence("Ctrl+D"), self.tree, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.duplicate_shortcut.activated.connect(self.duplicate_selected_entities)

        self._last_hierarchy_signature = None
        self.refresh()

    def _hierarchy_signature(self):
        """Structural fingerprint of the scene tree for refresh skipping."""
        if not self.scene:
            return None
        entries = []

        def walk(entity):
            entries.append((
                entity.id,
                entity.name,
                entity.parent.id if entity.parent is not None else None,
                bool(entity.get_component(CameraComponent)
                     or entity.get_component(Camera3D)),
                len(entity.children),
            ))
            for child in entity.children:
                walk(child)

        for entity in self.scene.world.entities:
            if entity.parent is None:
                walk(entity)
        return tuple(entries)

    def get_unique_name(self, name, parent_entity, exclude_entity=None):
        siblings = []
        if parent_entity:
            siblings = parent_entity.children
        else:
            # Root level siblings
            siblings = [e for e in self.scene.world.entities if e.parent is None]
            
        existing_names = set()
        for e in siblings:
            if exclude_entity and e == exclude_entity:
                continue
            existing_names.add(e.name)
        
        if name not in existing_names:
            return name
            
        # Try to find a suffix
        base_name = name
        counter = 1
        
        # Check if name already ends with a number
        import re
        match = re.search(r'\((\d+)\)$', name)
        if match:
            try:
                counter = int(match.group(1)) + 1
                base_name = name[:match.start()].strip()
            except ValueError:
                pass # Fallback to appending
            
        new_name = f"{base_name} ({counter})"
        while new_name in existing_names:
            counter += 1
            new_name = f"{base_name} ({counter})"
            
        return new_name

    _MODEL_DROP_EXTS = (".glb", ".gltf", ".obj")

    def _model_paths_from_mime(self, mime):
        if not mime or not mime.hasUrls():
            return []
        paths = []
        for url in mime.urls():
            local = url.toLocalFile()
            if local and local.lower().endswith(self._MODEL_DROP_EXTS):
                paths.append(local)
        return paths

    def _accepts_drop(self, mime) -> bool:
        if mime.hasUrls():
            return bool(self._model_paths_from_mime(mime))
        return mime.hasFormat("application/x-qabstractitemmodeldatalist")

    def dragEnterEvent(self, event):
        if self._accepts_drop(event.mimeData()):
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._accepts_drop(event.mimeData()):
            event.accept()
        else:
            event.ignore()

    def update_entity_name(self, entity) -> bool:
        """Update a single entity's tree item text without rebuilding the entire tree."""
        if not entity or not hasattr(self, "_item_map"):
            return False
        item = self._item_map.get(entity.id)
        if not item:
            return False
        try:
            if item.text(0) == entity.name:
                return True
            self.tree.blockSignals(True)
            item.setText(0, entity.name)
            self.tree.blockSignals(False)
            return True
        except RuntimeError:
            self.tree.blockSignals(False)
            return False

    def refresh(self):
        # Skip the full QTreeWidget teardown/rebuild when the scene structure
        # (ids, names, parents, order, camera flags) hasn't changed.
        signature = self._hierarchy_signature()
        if (signature is not None
                and signature == self._last_hierarchy_signature
                and self.tree.topLevelItemCount() > 0):
            return
        self._last_hierarchy_signature = signature

        # Store current selection
        selected_items = self.tree.selectedItems()
        selected_entity_ids = [item.data(0, Qt.ItemDataRole.UserRole) for item in selected_items]
        
        expansion_state = {}
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            current_item = stack.pop()
            if not current_item:
                continue
            entity_id = current_item.data(0, Qt.ItemDataRole.UserRole)
            if entity_id:
                expansion_state[entity_id] = current_item.isExpanded()
            for i in range(current_item.childCount()):
                stack.append(current_item.child(i))
        
        self.tree.blockSignals(True)
        self.tree.clear()
        
        # Keep a map of entities to tree items for quick selection
        self._item_map = {}
        
        if not self.scene:
            self.tree.blockSignals(False)
            return
            
        # Recursive function to add items
        def add_item(entity, parent_item=None):
            item = QTreeWidgetItem([entity.name])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled)
            item.setData(0, Qt.ItemDataRole.UserRole, entity.id)
            if entity.get_component(CameraComponent) or entity.get_component(Camera3D):
                item.setIcon(0, self._camera_icon)
            else:
                item.setIcon(0, self._entity_icon)
            self._item_map[entity.id] = item
            
            if entity.id in selected_entity_ids:
                item.setSelected(True)
            
            if parent_item:
                parent_item.addChild(item)
            else:
                self.tree.addTopLevelItem(item)
                
            for child in entity.children:
                add_item(child, item)
            
            item.setExpanded(expansion_state.get(entity.id, False))

        for entity in self.scene.world.entities:
            # Only add root entities (those without parent)
            if entity.parent is None:
                add_item(entity)
                
        self.tree.blockSignals(False)

    def _spawn_dropped_model(self, path: str, parent_entity=None):
        mw = self.main_window
        if mw is None or not hasattr(mw, "instantiate_model"):
            return
        mw.instantiate_model(path, parent=parent_entity)

    def _get_entity_from_item(self, item):
        if not item:
            return None
        entity_id = item.data(0, Qt.ItemDataRole.UserRole)
        if not entity_id:
            return None
        return self.scene.world.get_entity_by_id(entity_id)

    def dropEvent(self, event):
        # External file drop: spawn model entities, ignore other file types
        if event.mimeData().hasUrls():
            model_paths = self._model_paths_from_mime(event.mimeData())
            if not model_paths:
                event.ignore()
                return
            target_item = self.tree.itemAt(event.position().toPoint())
            target_entity = self._get_entity_from_item(target_item) if target_item else None
            for path in model_paths:
                self._spawn_dropped_model(path, target_entity)
            event.acceptProposedAction()
            return

        # Get the dragged item before Qt can interfere
        dragged_item = self.tree.currentItem()
        if not dragged_item:
            event.ignore()
            return
            
        # Get the target item (where it was dropped)
        target_item = self.tree.itemAt(event.position().toPoint())
        
        dragged_entity = self._get_entity_from_item(dragged_item)
        target_entity = self._get_entity_from_item(target_item)
        
        if not dragged_entity:
            event.ignore()
            return
        
        # Prevent dragging onto itself
        if target_entity and target_entity == dragged_entity:
            event.ignore()
            return
        
        # Prevent dragging onto its children (circular dependency)
        if target_entity:
            current = target_entity
            while current:
                if current == dragged_entity:
                    event.ignore()
                    return
                current = current.parent
        
        # Prevent dropping onto current parent (no-op)
        if target_entity == dragged_entity.parent:
            event.ignore()
            return

        # Prevent nesting UI canvases: a subtree containing a canvas cannot be
        # dropped under another canvas (or under one of its descendants)
        if target_entity is not None:
            from core.components.ui import find_ui_canvas, subtree_has_canvas
            if (subtree_has_canvas(dragged_entity)
                    and find_ui_canvas(target_entity) is not None):
                QMessageBox.warning(
                    self, "UI Canvas",
                    "A UI Canvas cannot be nested inside another UI Canvas.",
                )
                event.ignore()
                return

        # --- Perform the reparenting on the ECS side ---
        
        # Detach from old parent
        if dragged_entity.parent:
            dragged_entity.parent.remove_child(dragged_entity)
            
        if target_entity:
            target_entity.add_child(dragged_entity)
            
            # Inherit layer and groups from new parent
            dragged_entity.set_layer(target_entity.layer)
            dragged_entity.groups = set(target_entity.groups)
        else:
            # Dropped at root level
            dragged_entity.parent = None
            
        # Ensure name uniqueness in new location (exclude self from sibling check)
        new_name = self.get_unique_name(dragged_entity.name, target_entity, exclude_entity=dragged_entity)
        if new_name != dragged_entity.name:
            dragged_entity.name = new_name
        
        # Prevent Qt from doing its own internal move on the tree items
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        
        # Rebuild the tree entirely from the ECS data
        self.tree.blockSignals(True)
        self.refresh()
        # refresh() unblocks signals internally, re-block
        self.tree.blockSignals(True)
        
        # Expand the new parent so the moved entity is visible
        if target_entity and target_entity.id in self._item_map:
            self._item_map[target_entity.id].setExpanded(True)
        
        # Restore selection without triggering signals
        if dragged_entity.id in self._item_map:
            self.tree.clearSelection()
            self._item_map[dragged_entity.id].setSelected(True)
            self.tree.scrollToItem(self._item_map[dragged_entity.id])
        
        self.tree.blockSignals(False)
        self._mark_viewport_dirty()

    def _mark_viewport_dirty(self):
        vp = getattr(self.main_window, "viewport", None) if self.main_window else None
        if vp is not None and hasattr(vp, "mark_dirty"):
            vp.mark_dirty()

    def select_entities(self, entities):
        if not entities:
            self.tree.clearSelection()
            return

        if not isinstance(entities, list):
            entities = [entities]
            
        # Ensure item map exists
        if not hasattr(self, '_item_map'):
            return

        self.tree.blockSignals(True)
        self.tree.clearSelection()
        
        for entity in entities:
            if not entity:
                continue
            item = self._item_map.get(entity.id)
            if item:
                try:
                    item.setSelected(True)
                    # Scroll to the last selected item
                    self.tree.scrollToItem(item)
                except RuntimeError:
                    # Stale reference handling similar to before
                    pass
        
        self.tree.blockSignals(False)

    def select_entity(self, entity):
        # Wrapper for backward compatibility
        self.select_entities([entity] if entity else [])

    def on_item_changed(self, item, column):
        entity = self._get_entity_from_item(item)
        if entity:
            new_name = item.text(0)
            if entity.name != new_name:
                # Check for uniqueness in the same scope
                parent = entity.parent
                final_name = self.get_unique_name(new_name, parent, exclude_entity=entity)
                
                # If name was adjusted to be unique, update the item text
                if final_name != new_name:
                    self.tree.blockSignals(True)
                    item.setText(0, final_name)
                    self.tree.blockSignals(False)
                
                old_name = entity.name
                if self.scene and self.scene.world and hasattr(self.scene.world, "rename_entity"):
                    self.scene.world.rename_entity(entity, final_name)
                else:
                    entity.name = final_name
                if self.main_window and hasattr(self.main_window, "undo_manager"):
                    self.main_window.undo_manager.push(
                        RenameEntityCommand(self.scene.world if self.scene else None, entity, old_name, final_name)
                    )
                
                # Update inspector if it's the selected entity
                if self.main_window and hasattr(self.main_window, 'inspector_dock'):
                    inspector = self.main_window.inspector_dock
                    if hasattr(inspector, 'current_entities') and entity in inspector.current_entities:
                        inspector.refresh_name()
            
    def _scene_dimension(self) -> str:
        mw = self.main_window
        if mw is not None and hasattr(mw, "_scene_is_3d"):
            return "3d" if mw._scene_is_3d() else "2d"
        return getattr(self.scene, "dimension", "2d") if self.scene else "2d"

    def open_context_menu(self, position):
        menu = QMenu()

        create_menu = menu.addMenu(qta.icon("fa5s.plus", color="#78c878"), "Create")
        create_child_action = None
        duplicate_action = None

        # Check if an item is selected
        selected_items = self.tree.selectedItems()
        parent_entity = None
        if selected_items:
             if len(selected_items) == 1:
                 create_child_action = menu.addAction(qta.icon("fa5s.plus-circle", color="#64b4ff"), "Create Child Entity")
                 parent_entity = self._get_entity_from_item(selected_items[0])
             duplicate_action = menu.addAction(qta.icon("fa5s.clone", color="#c8c8c8"), "Duplicate")

        self._populate_create_submenu(create_menu, parent_entity)

        delete_action = menu.addAction(qta.icon("fa5s.trash-alt", color="#ff6b6b"), "Delete Selected Entities" if len(selected_items) > 1 else "Delete Entity")
        menu.addSeparator()
        save_prefab_action = menu.addAction(qta.icon("fa5s.cube", color="#64dc64"), "Save as Prefab")

        action = menu.exec(self.tree.viewport().mapToGlobal(position))

        if action == create_child_action:
            self.create_child_entity(selected_items[0])
        elif duplicate_action and action == duplicate_action:
            self.duplicate_selected_entities()
        elif action == delete_action:
            self.delete_selected_entities()
        elif action == save_prefab_action:
            self.save_as_prefab()

    def _populate_create_submenu(self, menu, parent_entity=None):
        from core.factories import creation_options
        dimension = self._scene_dimension()

        def add_options(parent_menu, options):
            for opt in options:
                icon = qta.icon(opt.get("icon", "fa5s.cube"), color="#78c878")
                if "submenu" in opt:
                    sub = parent_menu.addMenu(icon, opt["label"])
                    add_options(sub, opt["submenu"])
                else:
                    action = parent_menu.addAction(icon, opt["label"])
                    kind = opt["kind"]
                    args = tuple(opt.get("args", ()))
                    action.triggered.connect(
                        lambda checked=False, k=kind, a=args, p=parent_entity:
                            self._spawn_entity(k, a, p)
                    )

        add_options(menu, creation_options(dimension))

    def _spawn_entity(self, kind: str, args=(), parent_entity=None):
        from core import factories
        dimension = self._scene_dimension()
        kwargs = {}
        if kind in ("skinned_mesh", "mesh_object"):
            filt = "Wavefront OBJ (*.obj)" if kind == "mesh_object" else "glTF Models (*.glb *.gltf)"
            default_dir = getattr(self.main_window, "project_path", "") or ""
            path, _ = QFileDialog.getOpenFileName(self, "Select Model", default_dir, filt)
            if not path:
                return
            kwargs["mesh_path"] = path
        position = None
        ui_screen_space = kind == "ui" and (
            dimension == "2d" or (len(args) > 1 and args[1] == "screen")
        )
        if ui_screen_space:
            try:
                gw, gh = self.main_window.viewport.game_resolution
                position = (gw / 2.0, gh / 2.0)
            except Exception:
                pass
        try:
            entity = factories.spawn_by_kind(
                self.scene.world, kind, dimension, args=args,
                parent=parent_entity, position=position, **kwargs,
            )
        except Exception as e:
            QMessageBox.critical(self, "Create Failed", str(e))
            return
        entity.name = self.get_unique_name(entity.name, entity.parent)
        if self.main_window and hasattr(self.main_window, "undo_manager"):
            self.main_window.undo_manager.push(CreateEntitiesCommand(self.scene.world, [entity]))
        self.refresh()
        self.select_entity(entity)
        self._mark_viewport_dirty()
        if self.main_window and hasattr(self.main_window, "on_entity_selected"):
            self.main_window.on_entity_selected()

    def create_child_entity(self, parent_item):
        parent_entity = self._get_entity_from_item(parent_item)
        if not parent_entity:
            return

        from core import factories
        child = factories.create_empty(
            self.scene.world,
            name=self.get_unique_name("New Child", parent_entity),
            dimension=self._scene_dimension(),
        )
        parent_entity.add_child(child)
        if self.main_window and hasattr(self.main_window, "undo_manager"):
            self.main_window.undo_manager.push(CreateEntitiesCommand(self.scene.world, [child]))
        self.refresh()
        self._mark_viewport_dirty()

    def save_as_prefab(self):
        items = self.tree.selectedItems()
        if not items:
            return
            
        entity = self._get_entity_from_item(items[0])
        if not entity:
            return
            
        # Ask for location
        file_path, _ = QFileDialog.getSaveFileName(self, "Save Prefab", "", "Prefab Files (*.pfb)")
        if file_path:
            try:
                data = SceneSerializer.entity_to_json(entity)
                with open(file_path, "w") as f:
                    f.write(data)
                print(f"Prefab saved to {file_path}")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to save prefab: {e}")

    def create_entity(self):
        from core import factories
        entity = factories.create_empty(
            self.scene.world,
            name=self.get_unique_name("New Entity", None),
            dimension=self._scene_dimension(),
        )
        if self.main_window and hasattr(self.main_window, "undo_manager"):
            self.main_window.undo_manager.push(CreateEntitiesCommand(self.scene.world, [entity]))
        self.refresh()
        self._mark_viewport_dirty()

    def duplicate_selected_entities(self):
        items = self.tree.selectedItems()
        if not items:
            return

        selected_entities = []
        for item in items:
            ent = self._get_entity_from_item(item)
            if ent:
                selected_entities.append(ent)
        selected_set = set(selected_entities)
        # Skip descendants whose ancestor is also selected (duplicating the ancestor copies them).
        top_entities = []
        for ent in selected_entities:
            anc = ent.parent
            has_selected_ancestor = False
            while anc is not None:
                if anc in selected_set:
                    has_selected_ancestor = True
                    break
                anc = anc.parent
            if not has_selected_ancestor:
                top_entities.append(ent)

        new_selection = []
        for entity in top_entities:
            
            # Serialize to JSON then deserialize to create a deep copy
            data = SceneSerializer.entity_to_json(entity)
            
            # Parse the JSON and strip IDs
            import json
            entity_data = json.loads(data)
            
            def remove_ids(data):
                if "id" in data:
                    del data["id"]
                if "children" in data:
                    for child in data["children"]:
                        remove_ids(child)
            
            remove_ids(entity_data)
            
            # Ensure unique name
            original_name = entity_data.get("name", "Entity")
            parent = entity.parent
            new_name = self.get_unique_name(original_name, parent)
            entity_data["name"] = new_name
            
            # Deserialize
            # entity_from_json will automatically create a new entity in the world
            # and set up its components and children
            new_entity = SceneSerializer.entity_from_json(json.dumps(entity_data), self.scene.world)
            
            # Add to parent
            if parent:
                parent.add_child(new_entity)
            
            new_selection.append(new_entity)
            
        # Use UndoManager
        if hasattr(self.main_window, 'undo_manager'):
            cmd = DuplicateEntitiesCommand(self.scene.world, new_selection)
            # Entities are already created/added by entity_from_json, so execute logic is satisfied
            # But wait, DuplicateEntitiesCommand.execute() might add them again or we should just push
            self.main_window.undo_manager.push(cmd)

        self.refresh()
        self.select_entities(new_selection)
        
        # Notify main window
        if self.main_window and hasattr(self.main_window, 'on_entity_selected'):
            self.main_window.on_entity_selected()

    def delete_selected_entities(self):
        items = self.tree.selectedItems()
        if not items:
            return
            
        # Confirmation dialog
        count = len(items)
        reply = QMessageBox.question(self, "Delete Entities", 
                                   f"Are you sure you want to delete {count} entities?",
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, 
                                   QMessageBox.StandardButton.No)
                                   
        if reply == QMessageBox.StandardButton.No:
            return
            
        entities_to_delete = []
        for item in items:
            entity = self._get_entity_from_item(item)
            if entity:
                entities_to_delete.append(entity)
        protected_entities = [entity for entity in entities_to_delete if self._is_protected_entity(entity)]
        entities_to_delete = [entity for entity in entities_to_delete if not self._is_protected_entity(entity)]
        if protected_entities:
            QMessageBox.information(self, "Protected Entity", "Main Camera cannot be deleted.")
        if not entities_to_delete:
            return
                
        # Filter out entities whose parents are also selected
        final_list = []
        for entity in entities_to_delete:
            parent_selected = False
            current = entity.parent
            while current:
                if current in entities_to_delete:
                    parent_selected = True
                    break
                current = current.parent
            
            if not parent_selected:
                final_list.append(entity)
        
        # Use UndoManager
        if hasattr(self.main_window, 'undo_manager'):
            cmd = DeleteEntitiesCommand(self.scene.world, final_list)
            cmd.execute()
            self.main_window.undo_manager.push(cmd)
        else:
            for entity in final_list:
                self.scene.world.destroy_entity(entity)
            
        self.refresh()
        
        # Notify main window to clear selection and hide gizmo
        if self.main_window and hasattr(self.main_window, 'on_entity_selected'):
            self.main_window.on_entity_selected()

    def update_theme_icons(self):
        """Refresh all icons when the theme changes."""
        self._rebuild_icons()
        self._apply_arrow_stylesheet()
        self.refresh()

    def _rebuild_icons(self):
        c = theme_icon_color()
        self._entity_icon = qta.icon("fa5s.cube", color=c)
        self._camera_icon = qta.icon("fa5s.camera", color="#78c878")

    def _apply_arrow_stylesheet(self):
        ac = theme_arrow_color()
        arrow_right = qta.icon("fa5s.chevron-right", color=ac)
        arrow_down = qta.icon("fa5s.chevron-down", color=ac)
        tmp_dir = os.path.join(tempfile.gettempdir(), "techcrea_icons")
        os.makedirs(tmp_dir, exist_ok=True)
        closed_path = os.path.join(tmp_dir, "arrow_right.png")
        open_path = os.path.join(tmp_dir, "arrow_down.png")
        arrow_right.pixmap(12, 12).save(closed_path)
        arrow_down.pixmap(12, 12).save(open_path)
        closed_path_css = closed_path.replace("\\", "/")
        open_path_css = open_path.replace("\\", "/")
        self.tree.setStyleSheet(f"""
            QTreeWidget::branch::has-children::!has-siblings::closed,
            QTreeWidget::branch::closed::has-children::has-siblings {{
                image: url({closed_path_css});
            }}
            QTreeWidget::branch::open::has-children::!has-siblings,
            QTreeWidget::branch::open::has-children::has-siblings {{
                image: url({open_path_css});
            }}
        """)

    def _is_protected_entity(self, entity):
        if not entity:
            return False
        if entity.name != "Main Camera":
            return False
        if entity.get_component(CameraComponent) is not None:
            return True
        try:
            from core.components import Camera3D
            return entity.get_component(Camera3D) is not None
        except Exception:
            return False
