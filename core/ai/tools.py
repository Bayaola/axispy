"""Engine-specific tools that the AI agent can call to inspect the project."""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Optional


# ------------------------------------------------------------------
# Tool definitions (OpenAI function-calling format)
# ------------------------------------------------------------------

ENGINE_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_entities",
            "description": "List all entities in the current scene with their components.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of entities to return (default 50).",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_entity_info",
            "description": "Get detailed information about a specific entity by name, including all component properties.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "The name of the entity to inspect.",
                    },
                },
                "required": ["entity_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_script",
            "description": "Read the source code of a user script file from the project.",
            "parameters": {
                "type": "object",
                "properties": {
                    "script_path": {
                        "type": "string",
                        "description": "Path to the script file, relative to the project root (e.g. 'scripts/player.py').",
                    },
                },
                "required": ["script_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_script",
            "description": "Create or overwrite a script file directly. Use this instead of writing code in chat when the user asks you to script something. This will create the actual .py file in the project.",
            "parameters": {
                "type": "object",
                "properties": {
                    "script_path": {
                        "type": "string",
                        "description": "Path to the script file, relative to project root (e.g. 'scripts/player.py').",
                    },
                    "content": {
                        "type": "string",
                        "description": "The complete Python code to write to the file.",
                    },
                },
                "required": ["script_path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_script",
            "description": "Edit an existing script file by replacing specific text. Use for small modifications to existing scripts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "script_path": {
                        "type": "string",
                        "description": "Path to the script file, relative to project root.",
                    },
                    "old_text": {
                        "type": "string",
                        "description": "The text to replace (must be unique in the file).",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "The new text to insert.",
                    },
                },
                "required": ["script_path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_scene",
            "description": "Read the raw JSON content of a scene file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "scene_path": {
                        "type": "string",
                        "description": "Path to the scene file, relative to project root (e.g. 'scenes/main.scn').",
                    },
                },
                "required": ["scene_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_entity",
            "description": "Create a new entity in the scene by editing the scene file directly. Creates the entity in the hierarchy with specified components.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name for the new entity (must be unique).",
                    },
                    "components": {
                        "type": "object",
                        "description": "Component configuration dict. Keys are component names (Transform, SpriteRenderer, ScriptComponent, etc.), values are the component data.",
                    },
                    "layer": {
                        "type": "string",
                        "description": "Layer name (default: 'Default').",
                    },
                    "groups": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of physics groups to add the entity to.",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of tags to add to the entity.",
                    },
                    "parent_name": {
                        "type": "string",
                        "description": "Name of parent entity (optional, for creating child entities).",
                    },
                    "prefab_path": {
                        "type": "string",
                        "description": "Optional path to a .pfb prefab file to instantiate instead of building from 'components' (e.g. 'prefabs/enemy.pfb').",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the target .scn file (e.g. 'scenes/level2.scn'). Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_component_to_entity",
            "description": "Add a component to an existing entity by editing the scene file directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name of the entity to modify.",
                    },
                    "component_name": {
                        "type": "string",
                        "description": "Component type name (e.g. 'Rigidbody2D', 'BoxCollider2D', 'ScriptComponent').",
                    },
                    "component_data": {
                        "type": "object",
                        "description": "Component properties dict.",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the target .scn file. Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name", "component_name", "component_data"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_component_from_entity",
            "description": "Remove a component from an existing entity by editing the scene file directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name of the entity to modify.",
                    },
                    "component_name": {
                        "type": "string",
                        "description": "Component type name to remove (e.g. 'Rigidbody2D', 'BoxCollider2D').",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the target .scn file. Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name", "component_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_entity",
            "description": "Delete an entity (and its children) from a scene by editing the scene file directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name of the entity to delete.",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the target .scn file. Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_entity",
            "description": "Update entity-level properties (name, layer, groups, tags, visibility, physics processing, parent) in a scene. Only provided fields are changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name of the entity to update.",
                    },
                    "new_name": {
                        "type": "string",
                        "description": "New name for the entity.",
                    },
                    "layer": {
                        "type": "string",
                        "description": "New layer name.",
                    },
                    "groups": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Replacement list of physics groups.",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Replacement list of tags.",
                    },
                    "visible": {
                        "type": "boolean",
                        "description": "Whether the entity is visible.",
                    },
                    "process_physics": {
                        "type": "boolean",
                        "description": "Whether the entity processes physics.",
                    },
                    "parent_name": {
                        "type": "string",
                        "description": "Name of the new parent entity (reparents this entity).",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the target .scn file. Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "duplicate_entity",
            "description": "Duplicate an entity (including its children and components) into a scene.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name of the entity to duplicate.",
                    },
                    "new_name": {
                        "type": "string",
                        "description": "Optional name for the copy (defaults to a unique variant of the original name).",
                    },
                    "parent_name": {
                        "type": "string",
                        "description": "Optional parent for the copy (defaults to the original entity's parent).",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the target .scn file. Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_scene",
            "description": "Create a new .scn scene file, optionally populated with entities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "scene_path": {
                        "type": "string",
                        "description": "Path for the new scene file, relative to project root (e.g. 'scenes/level2.scn').",
                    },
                    "name": {
                        "type": "string",
                        "description": "Display name for the scene (defaults to the file name).",
                    },
                    "dimension": {
                        "type": "string",
                        "description": "Scene dimension: '2d' or '3d' (default '2d').",
                    },
                    "entities": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "components": {"type": "object"},
                                "layer": {"type": "string"},
                                "groups": {"type": "array", "items": {"type": "string"}},
                                "tags": {"type": "array", "items": {"type": "string"}},
                                "parent_name": {"type": "string"},
                            },
                        },
                        "description": "Optional list of entities to populate the scene with.",
                    },
                },
                "required": ["scene_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_prefab",
            "description": "Read a .pfb prefab file and return its JSON content (entity name, layer, groups, tags, components, children).",
            "parameters": {
                "type": "object",
                "properties": {
                    "prefab_path": {
                        "type": "string",
                        "description": "Path to the prefab file, relative to project root (e.g. 'prefabs/enemy.pfb').",
                    },
                },
                "required": ["prefab_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_prefab",
            "description": "Save an entity (including its children and components) from a scene as a .pfb prefab file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name of the entity to save as a prefab.",
                    },
                    "prefab_path": {
                        "type": "string",
                        "description": "Output path for the .pfb file, relative to project root (e.g. 'prefabs/enemy.pfb').",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the source .scn file. Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name", "prefab_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_assets",
            "description": "List asset files in the project grouped by category (images, audio, animations, prefabs, scenes, scripts, other).",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_asset_info",
            "description": "Inspect an asset file and return its metadata: image dimensions, audio duration/format, 3D model bounds and triangle counts, animation clip details, or file size for other types. Use this before referencing an asset when its properties matter.",
            "parameters": {
                "type": "object",
                "properties": {
                    "asset_path": {
                        "type": "string",
                        "description": "Path to the asset, relative to project root (e.g. 'assets/images/player.png', 'assets/sounds/jump.wav', 'models/enemy.glb').",
                    },
                },
                "required": ["asset_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_current_scene",
            "description": "Launch the currently open scene in the game runtime player. Use to test/play the scene the user is editing.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_game",
            "description": "Launch the whole game using the project's entry_scene from project.config. Requires entry_scene to be set (use update_project_config to set it, e.g. {'entry_scene': 'scenes/main.scn'}).",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_game",
            "description": "Stop the currently running game instance launched via run_current_scene or run_game. Waits for the process to actually exit and returns the final running/exit status — call this before reading final console output.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_console_output",
            "description": "Get recent console/runtime output from the editor (engine logs, Python stdout/stderr, and [PLAYER] game output including tracebacks). Games keep running until stopped — typical verify flow: run_current_scene/run_game, then get_console_output to check startup, stop_game, then get_console_output again for the final output/exit code. Set wait_seconds to wait for the game process to exit on its own (e.g. for short tests or crashes).",
            "parameters": {
                "type": "object",
                "properties": {
                    "max_lines": {
                        "type": "integer",
                        "description": "Maximum number of trailing log lines to return (default 500).",
                    },
                    "wait_seconds": {
                        "type": "number",
                        "description": "Seconds to wait for the game process to exit before returning output (default 0, max 120). Useful to catch crashes/tracebacks.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clear_console",
            "description": "Clear the editor console output.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_project_config",
            "description": "Update keys in project.config (e.g. game_name, resolution, display, layers, groups, input_actions). Only provided top-level keys are changed; dict values are merged one level deep.",
            "parameters": {
                "type": "object",
                "properties": {
                    "updates": {
                        "type": "object",
                        "description": "Dict of project.config keys and new values.",
                    },
                },
                "required": ["updates"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "modify_component",
            "description": "Modify properties of an existing component on an entity by editing the scene file directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Name of the entity to modify.",
                    },
                    "component_name": {
                        "type": "string",
                        "description": "Component type name.",
                    },
                    "property_updates": {
                        "type": "object",
                        "description": "Dict of property names and new values to update.",
                    },
                    "scene_path": {
                        "type": "string",
                        "description": "Optional path of the target .scn file. Defaults to the currently open scene.",
                    },
                },
                "required": ["entity_name", "component_name", "property_updates"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_scenes",
            "description": "List all scene files in the project.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_scripts",
            "description": "List all Python script files in the project.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_project_config",
            "description": "Get the project configuration (game name, resolution, layers, groups, input actions).",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_available_components",
            "description": "Get a list of all available component types that can be added to entities.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_info",
            "description": "Get information about currently active systems in the world.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_api_docs",
            "description": "Get detailed AxisPy Engine API documentation for a specific topic (physics, physics3d, rendering, rendering3d, lod, audio, ui, steering, tilemap, lighting, coroutines_tweens, state_machine, networking, save_load, math3d, patterns).",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {
                        "type": "string",
                        "description": "Topic name (e.g. 'physics', 'ui', 'rendering', 'networking').",
                    },
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_image",
            "description": "Generate an image asset (sprite, texture, icon, background, character design) using the configured AI media provider and save it into the project's assets/images folder. Use for any raster image the user asks to create.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Detailed description of the image to generate. Include style hints (e.g. 'pixel art', '16-bit', 'top-down').",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Optional output filename (without needing extension). Defaults to a slug of the prompt.",
                    },
                    "width": {
                        "type": "integer",
                        "description": "Image width in pixels (default 64). Use powers of two or multiples of 8 for pixel art.",
                    },
                    "height": {
                        "type": "integer",
                        "description": "Image height in pixels (default 64).",
                    },
                    "negative_prompt": {
                        "type": "string",
                        "description": "Optional things to exclude from the image (e.g. 'text, watermark, blurry').",
                    },
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_sprite_sheet",
            "description": "Generate a spritesheet (grid of animation frames) into assets/images. Best for walk/idle/attack cycles. Returns frame grid info usable with ResourceManager.slice_spritesheet or create_spritesheet_animation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Description of the character/object and the animation (e.g. 'blue slime enemy walk cycle, 4 frames').",
                    },
                    "columns": {
                        "type": "integer",
                        "description": "Number of columns in the grid (default 4).",
                    },
                    "rows": {
                        "type": "integer",
                        "description": "Number of rows in the grid (default 1).",
                    },
                    "frame_width": {
                        "type": "integer",
                        "description": "Width of each frame in pixels (default 32).",
                    },
                    "frame_height": {
                        "type": "integer",
                        "description": "Height of each frame in pixels (default 32).",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Optional output filename.",
                    },
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_sfx",
            "description": "Generate a sound effect (jump, coin, hit, explosion, UI click, etc.) and save it into assets/sounds. Describe the sound, not the object.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Description of the sound effect (e.g. 'retro coin pickup chime', 'laser shoot zap').",
                    },
                    "duration_seconds": {
                        "type": "number",
                        "description": "Approximate duration in seconds (default 1.0, max ~30).",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Optional output filename.",
                    },
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_music",
            "description": "Generate a music track/loop and save it into assets/musics. Describe the mood, genre and tempo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Description of the music (e.g. 'upbeat chiptune village theme', 'dark ambient dungeon loop').",
                    },
                    "duration_seconds": {
                        "type": "number",
                        "description": "Track length in seconds (default 15, max ~300).",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Optional output filename.",
                    },
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_spritesheet_animation",
            "description": "Create an animation controller (.actrl) and clip file(s) (.anim) for a spritesheet generated by generate_sprite_sheet, saved into the animations folder. Then attach it to an entity with AnimatorComponent(controller_path='animations/<name>.actrl').",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Animation name, e.g. 'slime_walk' (used for file names and the default state).",
                    },
                    "sheet_path": {
                        "type": "string",
                        "description": "Project-relative path of the spritesheet image (e.g. 'assets/images/slime_sheet.png').",
                    },
                    "frame_width": {
                        "type": "integer",
                        "description": "Frame width in pixels.",
                    },
                    "frame_height": {
                        "type": "integer",
                        "description": "Frame height in pixels.",
                    },
                    "fps": {
                        "type": "number",
                        "description": "Playback frames per second (default 12).",
                    },
                    "frame_count": {
                        "type": "integer",
                        "description": "Number of frames to use from the sheet (0 = all).",
                    },
                    "states": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "start_frame": {"type": "integer"},
                                "frame_count": {"type": "integer"},
                            },
                        },
                        "description": "Optional multiple animation states sharing the sheet (e.g. idle/walk/attack frame ranges).",
                    },
                    "loop": {
                        "type": "boolean",
                        "description": "Whether clips loop (default true).",
                    },
                },
                "required": ["name", "sheet_path", "frame_width", "frame_height"],
            },
        },
    },
]


# ------------------------------------------------------------------
# Tool executor
# ------------------------------------------------------------------

_IGNORED_DIRS = {"__pycache__", "venv", ".venv", "env", "node_modules", "build", "dist"}


class ToolExecutor:
    """Executes engine tools using callbacks wired to the editor state."""

    def __init__(self):
        self._scene_getter: Optional[Callable] = None
        self._project_path: str = ""
        self._selected_getter: Optional[Callable] = None
        self._scene_reload_callback: Optional[Callable] = None
        self._scene_mutator: Optional[Callable] = None
        self._runtime_handler: Optional[Callable] = None
        self._script_modified_callback: Optional[Callable[[str], None]] = None
        self._asset_generator: Optional[Any] = None
        self.action_tracker: Optional[Any] = None  # AIActionTracker instance

    def set_scene_getter(self, getter: Callable):
        self._scene_getter = getter

    def set_project_path(self, path: str):
        self._project_path = path or ""
        if self._asset_generator is not None:
            try:
                self._asset_generator.set_project_path(path or "")
            except Exception:
                pass

    def set_selected_entities_getter(self, getter: Callable):
        self._selected_getter = getter

    def set_scene_reload_callback(self, callback: Callable):
        """Set callback to trigger scene reload after file edits."""
        self._scene_reload_callback = callback

    def set_scene_mutator(self, callback: Callable[[str, Dict[str, Any]], Dict[str, Any]]):
        """Set a thread-safe callback for applying live scene mutations on the editor's main thread."""
        self._scene_mutator = callback

    def set_runtime_handler(self, callback: Callable[[str, Dict[str, Any]], Dict[str, Any]]):
        """Set a thread-safe callback for runtime actions (run/stop game, console output)."""
        self._runtime_handler = callback

    def set_script_modified_callback(self, callback: Callable[[str], None]):
        """Set callback invoked with absolute file path after write_script/edit_script."""
        self._script_modified_callback = callback

    def set_asset_generator(self, generator: Optional[Any]):
        """Set the AssetGenerator used by generate_* tools."""
        self._asset_generator = generator
        if generator is not None:
            try:
                generator.set_project_path(self._project_path)
                generator.pre_write_hook = (
                    lambda p: self.action_tracker.snapshot_file(p)
                    if self.action_tracker else None
                )
            except Exception:
                pass

    def _safe_project_path(self, rel_path: str) -> Optional[str]:
        """Resolve *rel_path* inside *self._project_path*, returning None on path traversal."""
        if not self._project_path or not rel_path:
            return None
        if os.path.isabs(rel_path):
            return None
        root = os.path.abspath(self._project_path)
        target = os.path.abspath(os.path.join(root, rel_path))
        try:
            if os.path.commonpath([root, target]) != root:
                return None
        except ValueError:
            return None
        return target

    def execute(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """Execute a tool by name and return the result as a string."""
        handler = getattr(self, f"_tool_{tool_name}", None)
        if handler is None:
            return json.dumps({"error": f"Unknown tool: {tool_name}"})
        try:
            result = handler(**arguments)
            return json.dumps(result, default=str, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"error": str(e)})

    # ------------------------------------------------------------------
    # Tool implementations
    # ------------------------------------------------------------------

    def _tool_list_entities(self, limit: int = 50) -> Dict[str, Any]:
        scene = self._get_scene()
        if not scene:
            return {"error": "No scene loaded."}

        entities = scene.world.entities[:limit]
        result = []
        for e in entities:
            comp_names = [type(c).__name__ for c in e.components.values()]
            result.append({
                "name": e.name,
                "layer": e.layer,
                "groups": list(e.groups),
                "tags": list(e.tags),
                "components": comp_names,
                "children": [c.name for c in e.children],
                "visible": e.is_visible(),
            })
        return {"entities": result, "total": len(scene.world.entities)}

    def _tool_get_entity_info(self, entity_name: str) -> Dict[str, Any]:
        scene = self._get_scene()
        if not scene:
            return {"error": "No scene loaded."}

        entity = scene.world.get_entity_by_name(entity_name)
        if not entity:
            return {"error": f"Entity '{entity_name}' not found."}

        components = {}
        for comp_type, comp in entity.components.items():
            props = self._extract_properties(comp)
            components[comp_type.__name__] = props

        return {
            "name": entity.name,
            "id": entity.id,
            "layer": entity.layer,
            "groups": list(entity.groups),
            "tags": list(entity.tags),
            "visible": entity.is_visible(),
            "parent": entity.parent.name if entity.parent else None,
            "children": [c.name for c in entity.children],
            "components": components,
        }

    def _tool_read_script(self, script_path: str) -> Dict[str, Any]:
        if not self._project_path:
            return {"error": "No project loaded."}

        full_path = self._safe_project_path(script_path)
        if not full_path:
            return {"error": f"Invalid script path (outside project): {script_path}"}
        if not os.path.exists(full_path):
            return {"error": f"Script not found: {script_path}"}
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                content = f.read()
            return {"path": script_path, "content": content}
        except Exception as e:
            return {"error": f"Failed to read script: {e}"}

    def _tool_list_scenes(self) -> Dict[str, Any]:
        if not self._project_path:
            return {"error": "No project loaded."}
        scenes = []
        for root, dirs, files in os.walk(self._project_path):
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in _IGNORED_DIRS]
            for f in files:
                if f.lower().endswith(".scn"):
                    rel = os.path.relpath(os.path.join(root, f), self._project_path)
                    scenes.append(rel.replace("\\", "/"))
        return {"scenes": scenes}

    def _tool_list_scripts(self) -> Dict[str, Any]:
        if not self._project_path:
            return {"error": "No project loaded."}
        scripts = []
        for root, dirs, files in os.walk(self._project_path):
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in _IGNORED_DIRS]
            for f in files:
                if f.endswith(".py") and not f.startswith("__"):
                    rel = os.path.relpath(os.path.join(root, f), self._project_path)
                    scripts.append(rel.replace("\\", "/"))
        return {"scripts": scripts}

    def _tool_get_project_config(self) -> Dict[str, Any]:
        if not self._project_path:
            return {"error": "No project loaded."}
        config_path = os.path.join(self._project_path, "project.config")
        if not os.path.exists(config_path):
            return {"error": "project.config not found."}
        try:
            with open(config_path, "r") as f:
                config = json.load(f)
            relevant = {}
            for key in ("game_name", "resolution", "display", "layers", "groups",
                        "input_actions", "lighting", "background_color"):
                if key in config:
                    relevant[key] = config[key]
            return relevant
        except Exception as e:
            return {"error": f"Failed to read config: {e}"}

    def _tool_get_available_components(self) -> Dict[str, Any]:
        """Get a list of all component types."""
        try:
            import core.components
            components = []
            for name in dir(core.components):
                if not name.startswith("_") and name[0].isupper():
                    components.append(name)
            return {"components": sorted(components)}
        except Exception as e:
            return {"error": f"Failed to get components: {e}"}

    def _tool_get_system_info(self) -> Dict[str, Any]:
        """Get information about active systems."""
        scene = self._get_scene()
        if not scene or not scene.world:
            return {"error": "No scene or world loaded."}
            
        systems = []
        for sys in scene.world.systems:
            systems.append({
                "name": type(sys).__name__,
                "priority": sys.priority,
                "phase": sys.update_phase
            })
            
        return {
            "system_count": len(systems),
            "systems": sorted(systems, key=lambda s: (s["phase"], s["priority"]))
        }

    def _tool_get_api_docs(self, topic: str) -> Dict[str, Any]:
        """Get detailed AxisPy Engine API documentation for a topic."""
        from core.ai.api_index import get_api_docs_topic
        return {"topic": topic, "docs": get_api_docs_topic(topic)}

    # ------------------------------------------------------------------
    # AI asset generation tools
    # ------------------------------------------------------------------

    def _require_asset_generator(self) -> Optional[Dict[str, Any]]:
        if self._asset_generator is None:
            return {"error": "AI asset generation is not available. "
                             "Ask the user to enable it in Engine Settings > AI > "
                             "AI Asset Generation."}
        return None

    def _tool_generate_image(self, prompt: str, filename: str = "",
                             width: int = 64, height: int = 64,
                             negative_prompt: str = "") -> Dict[str, Any]:
        """Generate an image asset into assets/images/."""
        err = self._require_asset_generator()
        if err:
            return err
        return self._asset_generator.generate_image(
            prompt, width=width, height=height,
            negative_prompt=negative_prompt, filename=filename,
        )

    def _tool_generate_sprite_sheet(self, prompt: str, columns: int = 4,
                                    rows: int = 1, frame_width: int = 32,
                                    frame_height: int = 32,
                                    filename: str = "") -> Dict[str, Any]:
        """Generate a spritesheet into assets/images/."""
        err = self._require_asset_generator()
        if err:
            return err
        return self._asset_generator.generate_sprite_sheet(
            prompt, columns=columns, rows=rows,
            frame_width=frame_width, frame_height=frame_height,
            filename=filename,
        )

    def _tool_generate_sfx(self, prompt: str, duration_seconds: float = 1.0,
                           filename: str = "") -> Dict[str, Any]:
        """Generate a sound effect into assets/sounds/."""
        err = self._require_asset_generator()
        if err:
            return err
        return self._asset_generator.generate_sfx(
            prompt, duration=duration_seconds, filename=filename,
        )

    def _tool_generate_music(self, prompt: str, duration_seconds: float = 15.0,
                             filename: str = "") -> Dict[str, Any]:
        """Generate a music track into assets/musics/."""
        err = self._require_asset_generator()
        if err:
            return err
        return self._asset_generator.generate_music(
            prompt, duration=duration_seconds, filename=filename,
        )

    def _tool_create_spritesheet_animation(self, name: str, sheet_path: str,
                                           frame_width: int, frame_height: int,
                                           fps: float = 12.0, frame_count: int = 0,
                                           states: list = None,
                                           loop: bool = True) -> Dict[str, Any]:
        """Create .anim clip(s) + .actrl controller for a spritesheet."""
        err = self._require_asset_generator()
        if err:
            return err
        return self._asset_generator.create_spritesheet_animation(
            name=name, sheet_path=sheet_path,
            frame_width=frame_width, frame_height=frame_height,
            fps=fps, frame_count=frame_count,
            states=states, loop=loop,
        )

    def _tool_write_script(self, script_path: str, content: str) -> Dict[str, Any]:
        """Create or overwrite a script file."""
        if not self._project_path:
            return {"error": "No project loaded."}
        full_path = self._safe_project_path(script_path)
        if not full_path:
            return {"error": f"Invalid script path (outside project): {script_path}"}
        try:
            if self.action_tracker:
                self.action_tracker.snapshot_file(full_path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(content)
            if self._script_modified_callback:
                try:
                    self._script_modified_callback(full_path)
                except Exception:
                    pass
            return {"success": True, "path": script_path, "message": f"Script written to {script_path}"}
        except Exception as e:
            return {"error": f"Failed to write script: {e}"}

    def _tool_edit_script(self, script_path: str, old_text: str, new_text: str) -> Dict[str, Any]:
        """Edit an existing script file."""
        if not self._project_path:
            return {"error": "No project loaded."}
        full_path = self._safe_project_path(script_path)
        if not full_path:
            return {"error": f"Invalid script path (outside project): {script_path}"}
        if not os.path.exists(full_path):
            return {"error": f"Script not found: {script_path}"}
        try:
            if self.action_tracker:
                self.action_tracker.snapshot_file(full_path)
            with open(full_path, "r", encoding="utf-8") as f:
                content = f.read()
            if old_text not in content:
                return {"error": "old_text not found in file"}
            content = content.replace(old_text, new_text, 1)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(content)
            if self._script_modified_callback:
                try:
                    self._script_modified_callback(full_path)
                except Exception:
                    pass
            return {
                "success": True,
                "path": script_path,
                "message": f"Script edited: {script_path}",
                "diff": {
                    "old_text": old_text,
                    "new_text": new_text
                }
            }
        except Exception as e:
            return {"error": f"Failed to edit script: {e}"}

    def _tool_read_scene(self, scene_path: str) -> Dict[str, Any]:
        """Read the raw JSON content of a scene file."""
        if not self._project_path:
            return {"error": "No project loaded."}
        full_path = self._safe_project_path(scene_path)
        if not full_path:
            return {"error": f"Invalid scene path (outside project): {scene_path}"}
        if not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path}"}
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                content = json.load(f)
            return {"path": scene_path, "content": content}
        except Exception as e:
            return {"error": f"Failed to read scene: {e}"}

    # ------------------------------------------------------------------
    # Scene-file helpers
    # ------------------------------------------------------------------

    def _resolve_scene_target(self, scene_path: Optional[str] = None) -> Dict[str, Any]:
        """Resolve which .scn file a mutation targets.

        Returns {"full_path", "is_current"} or {"error": ...}. When no
        scene_path is given, the currently open scene is targeted.
        """
        if scene_path:
            full = self._safe_project_path(scene_path)
            if not full:
                return {"error": f"Invalid scene path (outside project): {scene_path}"}
            return {"full_path": full,
                    "is_current": self._is_current_scene_file(full)}
        scene = self._get_scene()
        file_path = getattr(scene, '_file_path', None) if scene else None
        if not file_path:
            # No scene file: mutations can still go through the live-scene
            # mutator; the file fallback will report the missing path.
            return {"full_path": None, "is_current": True}
        full = file_path if os.path.isabs(file_path) else os.path.join(self._project_path, file_path)
        return {"full_path": full, "is_current": True}

    def _is_current_scene_file(self, full_path: str) -> bool:
        scene = self._get_scene()
        cur = getattr(scene, '_file_path', None) if scene else None
        if not cur:
            return False
        cur_full = cur if os.path.isabs(cur) else os.path.join(self._project_path, cur)
        return (os.path.normcase(os.path.abspath(full_path))
                == os.path.normcase(os.path.abspath(cur_full)))

    def _read_json_file(self, full_path: str) -> Dict[str, Any]:
        with open(full_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _write_json_file(self, full_path: str, data: Dict[str, Any]):
        if self.action_tracker and os.path.exists(full_path):
            self.action_tracker.snapshot_file(full_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        if full_path.lower().endswith(".scn") and self._is_current_scene_file(full_path):
            self._reload_scene(full_path)

    def _new_entity_id(self, taken: set = None) -> str:
        import random
        taken = taken or set()
        while True:
            eid = f"ent_{random.randint(100000, 999999)}"
            if eid not in taken:
                return eid

    def _find_entity_data(self, scene_data: Dict[str, Any], name: str):
        for e in scene_data.get("entities", []):
            if e.get("name") == name:
                return e
        return None

    def _subtree_ids(self, scene_data: Dict[str, Any], entity_data: Dict[str, Any]) -> set:
        """IDs of entity_data plus all descendants (via 'parent' id links)."""
        root_id = entity_data.get("id")
        if not root_id:
            return set()
        ids = {root_id}
        frontier = {root_id}
        while frontier:
            next_frontier = set()
            for e in scene_data.get("entities", []):
                if e.get("parent") in frontier and e.get("id") not in ids:
                    ids.add(e.get("id"))
                    next_frontier.add(e.get("id"))
            frontier = next_frontier
        return ids

    @staticmethod
    def _in_subtree(entity_data: Dict[str, Any], e: Dict[str, Any], subtree_ids: set) -> bool:
        if entity_data.get("id"):
            return e.get("id") in subtree_ids
        return e is entity_data

    def _prefab_to_flat_entities(self, prefab_data: Dict[str, Any], parent_id=None,
                                 taken_ids: set = None) -> list:
        """Convert a nested .pfb entity dict into flat .scn entity entries."""
        taken_ids = taken_ids or set()
        entries = []
        eid = self._new_entity_id(taken_ids)
        taken_ids.add(eid)
        comps = dict(prefab_data.get("components") or {})
        if "Transform" not in comps and "Transform3D" not in comps:
            comps["Transform"] = {"x": 0, "y": 0, "rotation": 0,
                                  "scale_x": 1.0, "scale_y": 1.0}
        entries.append({
            "id": eid,
            "name": prefab_data.get("name", "Prefab"),
            "layer": prefab_data.get("layer", "Default"),
            "groups": list(prefab_data.get("groups") or []),
            "tags": list(prefab_data.get("tags") or []),
            "parent": parent_id,
            "visible": bool(prefab_data.get("visible", True)),
            "process_physics": bool(prefab_data.get("process_physics", True)),
            "components": comps,
        })
        for child in prefab_data.get("children") or []:
            entries.extend(self._prefab_to_flat_entities(child, eid, taken_ids))
        return entries

    def _flat_entity_to_prefab(self, scene_data: Dict[str, Any],
                               entity_data: Dict[str, Any]) -> Dict[str, Any]:
        """Convert a flat .scn entity entry (with descendants) to nested .pfb format."""
        eid = entity_data.get("id")
        children = [e for e in scene_data.get("entities", [])
                    if eid and e.get("parent") == eid]
        return {
            "name": entity_data.get("name", "Entity"),
            "layer": entity_data.get("layer", "Default"),
            "groups": list(entity_data.get("groups") or []),
            "tags": list(entity_data.get("tags") or []),
            "visible": bool(entity_data.get("visible", True)),
            "process_physics": bool(entity_data.get("process_physics", True)),
            "components": dict(entity_data.get("components") or {}),
            "children": [self._flat_entity_to_prefab(scene_data, c) for c in children],
        }

    @staticmethod
    def _unique_name(base: str, taken: set) -> str:
        if base not in taken:
            return base
        i = 1
        while f"{base}_{i}" in taken:
            i += 1
        return f"{base}_{i}"

    # ------------------------------------------------------------------
    # Entity / scene mutation tools
    # ------------------------------------------------------------------

    def _tool_create_entity(self, entity_name: str, components: Dict[str, Any] = None,
                            layer: str = "Default", groups: List[str] = None,
                            tags: List[str] = None, parent_name: str = None,
                            prefab_path: str = None, scene_path: str = None) -> Dict[str, Any]:
        """Create a new entity in a scene (optionally from a .pfb prefab)."""
        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        if self._scene_mutator and target["is_current"]:
            return self._scene_mutator("create_entity", {
                "entity_name": entity_name,
                "components": dict(components or {}),
                "layer": layer,
                "groups": list(groups) if groups else [],
                "tags": list(tags) if tags else [],
                "parent_name": parent_name,
                "prefab_path": prefab_path,
            })

        full_path = target["full_path"]
        if not full_path or not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
        try:
            scene_data = self._read_json_file(full_path)
            entities = scene_data.setdefault("entities", [])
            taken_ids = {e.get("id") for e in entities if e.get("id")}
            taken_names = {e.get("name") for e in entities}

            parent_id = None
            if parent_name:
                parent_data = self._find_entity_data(scene_data, parent_name)
                if not parent_data:
                    return {"error": f"Parent entity '{parent_name}' not found."}
                parent_id = parent_data.get("id")

            if prefab_path:
                pfull = self._safe_project_path(prefab_path)
                if not pfull or not os.path.exists(pfull):
                    return {"error": f"Prefab not found: {prefab_path}"}
                prefab_data = self._read_json_file(pfull)
                new_entries = self._prefab_to_flat_entities(
                    prefab_data, parent_id, taken_ids)
                root = new_entries[0]
                root["name"] = self._unique_name(entity_name, taken_names)
                if layer != "Default":
                    root["layer"] = layer
                if groups:
                    root["groups"] = list(groups)
                if tags:
                    root["tags"] = list(tags)
                entity_name = root["name"]
            else:
                if entity_name in taken_names:
                    return {"error": f"Entity '{entity_name}' already exists."}
                comps = dict(components or {})
                if "Transform" not in comps and "Transform3D" not in comps:
                    comps["Transform"] = {"x": 0, "y": 0, "rotation": 0,
                                          "scale_x": 1.0, "scale_y": 1.0}
                new_entries = [{
                    "id": self._new_entity_id(taken_ids),
                    "name": entity_name,
                    "layer": layer,
                    "groups": list(groups) if groups else [],
                    "tags": list(tags) if tags else [],
                    "parent": parent_id,
                    "visible": True,
                    "process_physics": True,
                    "components": comps,
                }]

            entities.extend(new_entries)
            self._write_json_file(full_path, scene_data)

            return {
                "success": True,
                "entity_name": entity_name,
                "id": new_entries[0]["id"],
                "message": f"Entity '{entity_name}' created in scene."
            }
        except Exception as e:
            return {"error": f"Failed to create entity: {e}"}

    def _tool_add_component_to_entity(self, entity_name: str, component_name: str,
                                       component_data: Dict[str, Any],
                                       scene_path: str = None) -> Dict[str, Any]:
        """Add a component to an existing entity."""
        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        if self._scene_mutator and target["is_current"]:
            return self._scene_mutator("add_component", {
                "entity_name": entity_name,
                "component_name": component_name,
                "component_data": dict(component_data or {}),
            })

        full_path = target["full_path"]
        if not full_path or not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
        try:
            scene_data = self._read_json_file(full_path)

            entity_data = self._find_entity_data(scene_data, entity_name)
            if not entity_data:
                return {"error": f"Entity '{entity_name}' not found."}

            if "components" not in entity_data:
                entity_data["components"] = {}
            entity_data["components"][component_name] = component_data

            self._write_json_file(full_path, scene_data)

            return {
                "success": True,
                "message": f"Component '{component_name}' added to '{entity_name}'."
            }
        except Exception as e:
            return {"error": f"Failed to add component: {e}"}

    def _tool_remove_component_from_entity(self, entity_name: str,
                                           component_name: str,
                                           scene_path: str = None) -> Dict[str, Any]:
        """Remove a component from an existing entity."""
        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        if self._scene_mutator and target["is_current"]:
            return self._scene_mutator("remove_component", {
                "entity_name": entity_name,
                "component_name": component_name,
            })

        full_path = target["full_path"]
        if not full_path or not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
        try:
            scene_data = self._read_json_file(full_path)

            entity_data = self._find_entity_data(scene_data, entity_name)
            if not entity_data:
                return {"error": f"Entity '{entity_name}' not found."}
            components = entity_data.get("components") or {}
            if component_name not in components:
                return {"error": f"Component '{component_name}' not found on '{entity_name}'."}
            del components[component_name]

            self._write_json_file(full_path, scene_data)

            return {
                "success": True,
                "message": f"Component '{component_name}' removed from '{entity_name}'."
            }
        except Exception as e:
            return {"error": f"Failed to remove component: {e}"}

    def _tool_modify_component(self, entity_name: str, component_name: str,
                               property_updates: Dict[str, Any],
                               scene_path: str = None) -> Dict[str, Any]:
        """Modify properties of an existing component."""
        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        if self._scene_mutator and target["is_current"]:
            return self._scene_mutator("modify_component", {
                "entity_name": entity_name,
                "component_name": component_name,
                "property_updates": dict(property_updates or {}),
            })

        full_path = target["full_path"]
        if not full_path or not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
        try:
            scene_data = self._read_json_file(full_path)

            entity_data = self._find_entity_data(scene_data, entity_name)
            if not entity_data:
                return {"error": f"Entity '{entity_name}' not found."}
            components = entity_data.get("components") or {}
            if component_name not in components:
                return {"error": f"Component '{component_name}' not found on '{entity_name}'."}

            for key, value in (property_updates or {}).items():
                components[component_name][key] = value

            self._write_json_file(full_path, scene_data)

            return {
                "success": True,
                "message": f"Component '{component_name}' on '{entity_name}' modified."
            }
        except Exception as e:
            return {"error": f"Failed to modify component: {e}"}

    def _tool_delete_entity(self, entity_name: str,
                            scene_path: str = None) -> Dict[str, Any]:
        """Delete an entity and its children from a scene."""
        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        if self._scene_mutator and target["is_current"]:
            return self._scene_mutator("delete_entity", {
                "entity_name": entity_name,
            })

        full_path = target["full_path"]
        if not full_path or not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
        try:
            scene_data = self._read_json_file(full_path)
            entity_data = self._find_entity_data(scene_data, entity_name)
            if not entity_data:
                return {"error": f"Entity '{entity_name}' not found."}

            subtree_ids = self._subtree_ids(scene_data, entity_data)
            before = len(scene_data.get("entities", []))
            scene_data["entities"] = [
                e for e in scene_data.get("entities", [])
                if not self._in_subtree(entity_data, e, subtree_ids)
            ]
            removed = before - len(scene_data["entities"])

            self._write_json_file(full_path, scene_data)
            return {
                "success": True,
                "message": f"Entity '{entity_name}' and {removed - 1} child entity(ies) deleted."
            }
        except Exception as e:
            return {"error": f"Failed to delete entity: {e}"}

    def _tool_update_entity(self, entity_name: str, new_name: str = None,
                            layer: str = None, groups: List[str] = None,
                            tags: List[str] = None, visible: bool = None,
                            process_physics: bool = None,
                            parent_name: str = None,
                            scene_path: str = None) -> Dict[str, Any]:
        """Update entity-level properties in a scene."""
        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        if self._scene_mutator and target["is_current"]:
            return self._scene_mutator("update_entity", {
                "entity_name": entity_name,
                "new_name": new_name,
                "layer": layer,
                "groups": list(groups) if groups is not None else None,
                "tags": list(tags) if tags is not None else None,
                "visible": visible,
                "process_physics": process_physics,
                "parent_name": parent_name,
            })

        full_path = target["full_path"]
        if not full_path or not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
        try:
            scene_data = self._read_json_file(full_path)
            entity_data = self._find_entity_data(scene_data, entity_name)
            if not entity_data:
                return {"error": f"Entity '{entity_name}' not found."}

            entities = scene_data.get("entities", [])
            if new_name is not None and new_name != entity_data.get("name"):
                taken = {e.get("name") for e in entities if e is not entity_data}
                if new_name in taken:
                    return {"error": f"Entity '{new_name}' already exists."}
                entity_data["name"] = new_name
            if layer is not None:
                entity_data["layer"] = layer
            if groups is not None:
                entity_data["groups"] = list(groups)
            if tags is not None:
                entity_data["tags"] = list(tags)
            if visible is not None:
                entity_data["visible"] = bool(visible)
            if process_physics is not None:
                entity_data["process_physics"] = bool(process_physics)
            if parent_name is not None:
                if parent_name == "":
                    entity_data["parent"] = None
                else:
                    parent_data = self._find_entity_data(scene_data, parent_name)
                    if not parent_data:
                        return {"error": f"Parent entity '{parent_name}' not found."}
                    # Cycle check: new parent must not be this entity or a descendant
                    by_id = {e.get("id"): e for e in entities if e.get("id")}
                    cursor = parent_data
                    cyclic = False
                    while cursor is not None:
                        if cursor is entity_data:
                            cyclic = True
                            break
                        cursor = by_id.get(cursor.get("parent"))
                    if cyclic:
                        return {"error": "Cannot parent an entity under itself or its descendant."}
                    entity_data["parent"] = parent_data.get("id")

            self._write_json_file(full_path, scene_data)
            return {
                "success": True,
                "message": f"Entity '{entity_name}' updated."
            }
        except Exception as e:
            return {"error": f"Failed to update entity: {e}"}

    def _tool_duplicate_entity(self, entity_name: str, new_name: str = None,
                               parent_name: str = None,
                               scene_path: str = None) -> Dict[str, Any]:
        """Duplicate an entity (with children) into a scene."""
        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        if self._scene_mutator and target["is_current"]:
            return self._scene_mutator("duplicate_entity", {
                "entity_name": entity_name,
                "new_name": new_name,
                "parent_name": parent_name,
            })

        full_path = target["full_path"]
        if not full_path or not os.path.exists(full_path):
            return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
        try:
            import copy
            scene_data = self._read_json_file(full_path)
            entity_data = self._find_entity_data(scene_data, entity_name)
            if not entity_data:
                return {"error": f"Entity '{entity_name}' not found."}

            subtree_ids = self._subtree_ids(scene_data, entity_data)
            subtree = [e for e in scene_data.get("entities", [])
                       if self._in_subtree(entity_data, e, subtree_ids)]

            entities = scene_data.setdefault("entities", [])
            taken_ids = {e.get("id") for e in entities if e.get("id")}
            taken_names = {e.get("name") for e in entities}

            # Resolve target parent for the copy root
            if parent_name:
                parent_data = self._find_entity_data(scene_data, parent_name)
                if not parent_data:
                    return {"error": f"Parent entity '{parent_name}' not found."}
                new_parent_id = parent_data.get("id")
            else:
                new_parent_id = entity_data.get("parent")

            copies = copy.deepcopy(subtree)
            id_map = {}
            for c in copies:
                old_id = c.get("id")
                new_id = self._new_entity_id(taken_ids)
                taken_ids.add(new_id)
                c["id"] = new_id
                if old_id:
                    id_map[old_id] = new_id

            # Rewire parent references inside the copied subtree
            for c in copies:
                old_parent = c.get("parent")
                if old_parent in id_map:
                    c["parent"] = id_map[old_parent]

            # The copy of the requested entity becomes the subtree root
            # and gets the resolved parent (param or original parent).
            root_idx = subtree.index(entity_data)
            root_copy = copies[root_idx]
            root_copy["parent"] = new_parent_id

            base_name = new_name or entity_data.get("name", "Entity")
            root_copy["name"] = self._unique_name(base_name, taken_names)

            entities.extend(copies)
            self._write_json_file(full_path, scene_data)

            return {
                "success": True,
                "entity_name": root_copy["name"],
                "id": root_copy["id"],
                "message": f"Entity '{entity_name}' duplicated as '{root_copy['name']}'."
            }
        except Exception as e:
            return {"error": f"Failed to duplicate entity: {e}"}

    def _tool_create_scene(self, scene_path: str, name: str = None,
                           dimension: str = "2d",
                           entities: List[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Create a new .scn scene file, optionally populated with entities."""
        if not self._project_path:
            return {"error": "No project loaded."}
        full_path = self._safe_project_path(scene_path)
        if not full_path:
            return {"error": f"Invalid scene path (outside project): {scene_path}"}
        if not full_path.lower().endswith(".scn"):
            return {"error": "Scene path must end with .scn"}
        if os.path.exists(full_path):
            return {"error": f"Scene already exists: {scene_path}"}

        try:
            taken_ids = set()
            flat = []
            for item in entities or []:
                ename = item.get("name") or "Entity"
                comps = dict(item.get("components") or {})
                if "Transform" not in comps and "Transform3D" not in comps:
                    comps["Transform"] = {"x": 0, "y": 0, "rotation": 0,
                                          "scale_x": 1.0, "scale_y": 1.0}
                eid = self._new_entity_id(taken_ids)
                taken_ids.add(eid)
                flat.append({
                    "id": eid,
                    "name": ename,
                    "layer": item.get("layer", "Default"),
                    "groups": list(item.get("groups") or []),
                    "tags": list(item.get("tags") or []),
                    "visible": bool(item.get("visible", True)),
                    "process_physics": bool(item.get("process_physics", True)),
                    "components": comps,
                    "_parent_name": item.get("parent_name"),
                })

            by_name = {e["name"]: e for e in flat}
            for e in flat:
                pname = e.pop("_parent_name")
                e["parent"] = by_name[pname]["id"] if pname and pname in by_name else None

            scene_data = {
                "name": name or os.path.splitext(os.path.basename(scene_path))[0],
                "dimension": dimension,
                "layers": ["Default"],
                "entities": flat,
            }
            if self.action_tracker and os.path.exists(full_path):
                self.action_tracker.snapshot_file(full_path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w", encoding="utf-8") as f:
                json.dump(scene_data, f, indent=4)

            return {
                "success": True,
                "scene_path": scene_path.replace("\\", "/"),
                "entities_created": len(flat),
                "message": f"Scene '{scene_path}' created with {len(flat)} entities."
            }
        except Exception as e:
            return {"error": f"Failed to create scene: {e}"}

    def _tool_read_prefab(self, prefab_path: str) -> Dict[str, Any]:
        """Read a .pfb prefab file."""
        full_path = self._safe_project_path(prefab_path)
        if not full_path:
            return {"error": f"Invalid prefab path (outside project): {prefab_path}"}
        if not os.path.exists(full_path):
            return {"error": f"Prefab not found: {prefab_path}"}
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                content = json.load(f)
            return {"path": prefab_path, "content": content}
        except Exception as e:
            return {"error": f"Failed to read prefab: {e}"}

    def _tool_save_prefab(self, entity_name: str, prefab_path: str,
                          scene_path: str = None) -> Dict[str, Any]:
        """Save an entity (with children) from a scene as a .pfb prefab."""
        if not self._project_path:
            return {"error": "No project loaded."}
        pfull = self._safe_project_path(prefab_path)
        if not pfull:
            return {"error": f"Invalid prefab path (outside project): {prefab_path}"}

        target = self._resolve_scene_target(scene_path)
        if target.get("error"):
            return {"error": target["error"]}

        try:
            if self._scene_mutator and target["is_current"]:
                res = self._scene_mutator("get_entity_prefab", {
                    "entity_name": entity_name,
                })
                if isinstance(res, dict) and res.get("error"):
                    return res
                prefab_json = res.get("prefab_json") if isinstance(res, dict) else None
                if not prefab_json:
                    return {"error": "Failed to serialize entity as prefab."}
                prefab_data = json.loads(prefab_json)
            else:
                full_path = target["full_path"]
                if not os.path.exists(full_path):
                    return {"error": f"Scene not found: {scene_path or full_path or 'current scene'}"}
                scene_data = self._read_json_file(full_path)
                entity_data = self._find_entity_data(scene_data, entity_name)
                if not entity_data:
                    return {"error": f"Entity '{entity_name}' not found."}
                prefab_data = self._flat_entity_to_prefab(scene_data, entity_data)

            if self.action_tracker and os.path.exists(pfull):
                self.action_tracker.snapshot_file(pfull)
            os.makedirs(os.path.dirname(pfull), exist_ok=True)
            with open(pfull, "w", encoding="utf-8") as f:
                json.dump(prefab_data, f, indent=4)

            return {
                "success": True,
                "prefab_path": prefab_path.replace("\\", "/"),
                "message": f"Entity '{entity_name}' saved as prefab '{prefab_path}'."
            }
        except Exception as e:
            return {"error": f"Failed to save prefab: {e}"}

    def _tool_list_assets(self) -> Dict[str, Any]:
        """List project asset files grouped by category."""
        if not self._project_path:
            return {"error": "No project loaded."}
        categories = {
            "images": {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".svg", ".webp", ".tga"},
            "audio": {".wav", ".ogg", ".mp3", ".flac"},
            "animations": {".anim", ".actrl"},
            "prefabs": {".pfb"},
            "scenes": {".scn"},
            "scripts": {".py"},
            "fonts": {".ttf", ".otf"},
            "models": {".obj", ".glb", ".gltf", ".fbx"},
        }
        found = {cat: [] for cat in categories}
        found["other"] = []
        counts = {cat: 0 for cat in found}
        cap = 200
        for root, dirs, files in os.walk(self._project_path):
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in _IGNORED_DIRS]
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                cat = "other"
                for name, exts in categories.items():
                    if ext in exts:
                        cat = name
                        break
                rel = os.path.relpath(os.path.join(root, f), self._project_path).replace("\\", "/")
                counts[cat] += 1
                if len(found[cat]) < cap:
                    found[cat].append(rel)
        result = {}
        for cat, paths in found.items():
            if not counts[cat]:
                continue
            entry = {"count": counts[cat], "files": paths}
            if counts[cat] > cap:
                entry["truncated"] = f"showing first {cap}"
            result[cat] = entry
        return {"categories": result}

    def _tool_get_asset_info(self, asset_path: str) -> Dict[str, Any]:
        """Return metadata for an asset file (image size, audio duration, model bounds, etc.)."""
        if not self._project_path:
            return {"error": "No project loaded."}
        full_path = self._safe_project_path(asset_path)
        if not full_path or not os.path.isfile(full_path):
            return {"error": f"Asset not found: {asset_path}"}
        try:
            from core.ai.asset_inspector import inspect_asset
            info = inspect_asset(full_path)
        except Exception as e:
            return {"error": f"Failed to inspect asset: {e}"}
        info["path"] = asset_path.replace("\\", "/")
        return info

    # ------------------------------------------------------------------
    # Runtime tools (run/verify loop)
    # ------------------------------------------------------------------

    def _ai_runtime(self, action: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self._runtime_handler is None:
            return {"error": "Runtime control is only available inside the editor."}
        try:
            return self._runtime_handler(action, dict(payload or {}))
        except Exception as e:
            return {"error": f"Runtime request failed: {e}"}

    def _tool_run_current_scene(self) -> Dict[str, Any]:
        return self._ai_runtime("run_current_scene")

    def _tool_run_game(self) -> Dict[str, Any]:
        return self._ai_runtime("run_game")

    def _tool_stop_game(self) -> Dict[str, Any]:
        result = self._ai_runtime("stop_game")
        if "error" in result:
            return result

        # Wait for the process to actually exit so the caller gets a
        # definitive status and the console has drained the final output.
        import time
        deadline = time.monotonic() + 10.0
        status = {"player_running": None, "returncode": None}
        while time.monotonic() < deadline:
            snap = self._ai_runtime("console_snapshot", {"max_lines": 1})
            if "error" in snap:
                break
            status = {"player_running": snap.get("player_running"),
                      "returncode": snap.get("returncode")}
            if not snap.get("player_running"):
                break
            time.sleep(0.3)
        result.update(status)
        if status.get("player_running"):
            result["message"] += " (still shutting down)"
        return result

    def _tool_clear_console(self) -> Dict[str, Any]:
        return self._ai_runtime("clear_console")

    def _tool_get_console_output(self, max_lines: int = 500,
                                 wait_seconds: float = 0.0) -> Dict[str, Any]:
        """Get recent console output, optionally waiting for the game to exit."""
        import time
        try:
            wait = min(max(float(wait_seconds or 0.0), 0.0), 120.0)
        except (TypeError, ValueError):
            wait = 0.0
        try:
            lines = max(1, int(max_lines or 500))
        except (TypeError, ValueError):
            lines = 500

        result = self._ai_runtime("console_snapshot", {"max_lines": lines})
        if "error" in result:
            return result
        if wait <= 0 or not result.get("player_running"):
            return result

        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            time.sleep(0.5)
            result = self._ai_runtime("console_snapshot", {"max_lines": lines})
            if "error" in result or not result.get("player_running"):
                break
        result["waited_seconds"] = round(wait - max(0.0, deadline - time.monotonic()), 2)
        return result

    def _tool_update_project_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Update keys in project.config."""
        if not self._project_path:
            return {"error": "No project loaded."}
        config_path = os.path.join(self._project_path, "project.config")
        if not os.path.exists(config_path):
            return {"error": "project.config not found."}
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
            for key, value in (updates or {}).items():
                if isinstance(value, dict) and isinstance(config.get(key), dict):
                    merged = dict(config[key])
                    merged.update(value)
                    config[key] = merged
                else:
                    config[key] = value
            if self.action_tracker:
                self.action_tracker.snapshot_file(config_path)
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
            return {
                "success": True,
                "updated_keys": list((updates or {}).keys()),
                "message": "project.config updated."
            }
        except Exception as e:
            return {"error": f"Failed to update project config: {e}"}

    def _reload_scene(self, full_path: str):
        """Helper to trigger scene reload in the editor."""
        if self._scene_reload_callback:
            try:
                self._scene_reload_callback(full_path)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_scene(self):
        if self._scene_getter:
            try:
                return self._scene_getter()
            except Exception:
                return None
        return None

    def _extract_properties(self, comp) -> Dict[str, Any]:
        """Extract serializable properties from a component."""
        skip = {"entity", "instance", "started", "image", "_module_key",
                "_loaded_script_path", "_loaded_class_name", "_loaded_mtime",
                "_coroutine_manager", "_tween_manager", "_events",
                "_previous_transform_state", "_current_transform_state"}
        props = {}
        for key in dir(comp):
            if key.startswith("_") or key in skip:
                continue
            try:
                val = getattr(comp, key)
                if callable(val):
                    continue
                # Make serializable
                if hasattr(val, '__dict__'):
                    val = str(val)
                props[key] = val
            except Exception:
                pass
        return props
