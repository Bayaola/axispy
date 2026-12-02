"""Named input action mapping.

Decouples gameplay logic from specific keys/buttons so rebinding is trivial.

Usage::

    from core.input_map import InputMap
    import pygame

    # Register actions (typically at startup or from config)
    InputMap.register("jump", [pygame.K_SPACE, pygame.K_w])
    InputMap.register("fire", [pygame.K_f])

    # Query in scripts
    if InputMap.is_pressed("jump"):
        ...
    if InputMap.is_just_pressed("jump"):
        ...

Actions can also be loaded from ``project.config`` via
``InputMap.load_from_config(config_dict)`` where the config contains::

    {
        "input_actions": {
            "jump": [32, 119],
            "fire": [102]
        }
    }
"""
from __future__ import annotations
import pygame

# Gamepad bindings are encoded as negative ints so they never collide with
# pygame keyboard key codes (which are always >= 0):
#   gamepad button N -> -(1_000_000 + N)
#   gamepad axis N   -> -(2_000_000 + N)
_JOY_BUTTON_BASE = 1_000_000
_JOY_AXIS_BASE = 2_000_000
_MAX_GAMEPAD_INDEX = 256
# An axis binding counts as "pressed" when |value| exceeds this threshold.
_GAMEPAD_AXIS_THRESHOLD = 0.5


def gamepad_button_code(button: int) -> int:
    """Return the ``InputMap`` binding code for gamepad button *button*.

    Use with the ``Input.JOY_*`` button constants, e.g.::

        InputMap.register("jump", [gamepad_button_code(Input.JOY_A)])
    """
    return -(_JOY_BUTTON_BASE + int(button))


def gamepad_axis_code(axis: int) -> int:
    """Return the ``InputMap`` binding code for gamepad axis *axis*.

    The binding reads as pressed when ``abs(Input.get_joy_axis(axis))``
    reaches 0.5. Use with the ``Input.JOY_*`` axis constants.
    """
    return -(_JOY_AXIS_BASE + int(axis))


def _decode_gamepad_binding(code: int):
    """Return ``("button"|"axis", index)`` for a gamepad binding code, else None."""
    if not isinstance(code, int) or code >= 0:
        return None
    magnitude = -code
    if _JOY_AXIS_BASE <= magnitude < _JOY_AXIS_BASE + _MAX_GAMEPAD_INDEX:
        return ("axis", magnitude - _JOY_AXIS_BASE)
    if _JOY_BUTTON_BASE <= magnitude < _JOY_BUTTON_BASE + _MAX_GAMEPAD_INDEX:
        return ("button", magnitude - _JOY_BUTTON_BASE)
    return None


class InputMap:
    """Static action-to-key/button mapping registry."""

    _actions: dict[str, list[int]] = {}
    _prev_keys: dict[int, bool] = {}
    _curr_keys: dict[int, bool] = {}
    _latched_pressed: set[int] = set()
    _latched_released: set[int] = set()

    @classmethod
    def register(cls, action: str, keys: list[int]):
        """Register or overwrite an action with a list of key codes.

        Keyboard keys use pygame key codes; gamepad buttons/axes use the
        codes returned by :func:`gamepad_button_code` / :func:`gamepad_axis_code`.
        """
        cls._actions[action] = list(keys)

    @classmethod
    def unregister(cls, action: str):
        """Remove an action."""
        cls._actions.pop(action, None)

    @classmethod
    def get_bindings(cls, action: str) -> list[int]:
        """Return the key codes bound to *action*, or an empty list."""
        return list(cls._actions.get(action, []))

    @classmethod
    def get_all_actions(cls) -> dict[str, list[int]]:
        """Return a copy of all registered actions."""
        return {k: list(v) for k, v in cls._actions.items()}

    @classmethod
    def clear(cls):
        """Remove all registered actions."""
        cls._actions.clear()
        cls._prev_keys.clear()
        cls._curr_keys.clear()
        cls._latched_pressed.clear()
        cls._latched_released.clear()

    # ------------------------------------------------------------------
    # Config loading
    # ------------------------------------------------------------------

    @classmethod
    def load_from_config(cls, config: dict):
        """Load actions from a config dict containing an ``input_actions`` key.

        Expected format::

            {"input_actions": {"jump": [32, 119], "fire": [102]}}
        """
        actions = config.get("input_actions")
        if not isinstance(actions, dict):
            return
        for action_name, key_list in actions.items():
            if isinstance(key_list, list):
                cls._actions[str(action_name)] = [int(k) for k in key_list]

    # ------------------------------------------------------------------
    # Per-frame update (call once per frame BEFORE queries)
    # ------------------------------------------------------------------

    @classmethod
    def update(cls, accumulate: bool = False, events: list | None = None):
        """Snapshot current keyboard state for just-pressed / just-released detection.

        Should be called once per render frame after ``Input.update()``. When
        *accumulate* is True (previous render frame ran zero simulation substeps),
        edge transitions are preserved until ``consume_step()`` runs.
        """
        if not accumulate:
            cls._prev_keys = dict(cls._curr_keys)
            cls._latched_pressed.clear()
            cls._latched_released.clear()

        if events:
            for event in events:
                etype = getattr(event, "type", None)
                key = getattr(event, "key", None)
                if key is None:
                    continue
                if etype == pygame.KEYDOWN and not getattr(event, "repeat", False):
                    cls._latched_pressed.add(key)
                elif etype == pygame.KEYUP:
                    cls._latched_released.add(key)

        try:
            from core.input import Input
            all_codes: set[int] = set()
            for bindings in cls._actions.values():
                all_codes.update(bindings)
            kbd_codes = [c for c in all_codes if _decode_gamepad_binding(c) is None]
            if Input._provider is not None:
                cls._curr_keys = {k: bool(Input.get_key(k)) for k in kbd_codes if k >= 0}
            else:
                keys = pygame.key.get_pressed()
                cls._curr_keys = {k: bool(keys[k]) for k in kbd_codes if 0 <= k < len(keys)}
            for code in all_codes:
                decoded = _decode_gamepad_binding(code)
                if decoded is None:
                    continue
                kind, index = decoded
                if kind == "button":
                    cls._curr_keys[code] = bool(Input.get_joy_button(index))
                else:
                    cls._curr_keys[code] = abs(Input.get_joy_axis(index)) >= _GAMEPAD_AXIS_THRESHOLD
        except Exception:
            pass

    @classmethod
    def consume_step(cls):
        """Advance edge-detection baseline after a fixed simulation step consumes inputs."""
        cls._prev_keys = dict(cls._curr_keys)
        cls._latched_pressed.clear()
        cls._latched_released.clear()

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    @classmethod
    def is_pressed(cls, action: str) -> bool:
        """Return True if any key bound to *action* is currently held down."""
        bindings = cls._actions.get(action)
        if not bindings:
            return False
        for key in bindings:
            if cls._curr_keys.get(key, False):
                return True
        return False

    @classmethod
    def is_just_pressed(cls, action: str) -> bool:
        """Return True if any key bound to *action* was pressed for the current step/frame."""
        bindings = cls._actions.get(action)
        if not bindings:
            return False
        for key in bindings:
            if (cls._curr_keys.get(key, False) and not cls._prev_keys.get(key, False)) or key in cls._latched_pressed:
                return True
        return False

    @classmethod
    def is_just_released(cls, action: str) -> bool:
        """Return True if any key bound to *action* was released for the current step/frame."""
        bindings = cls._actions.get(action)
        if not bindings:
            return False
        for key in bindings:
            if (not cls._curr_keys.get(key, False) and cls._prev_keys.get(key, False)) or key in cls._latched_released:
                return True
        return False

    @classmethod
    def get_action_strength(cls, action: str) -> float:
        """Return 1.0 if any key in *action* is pressed, else 0.0."""
        return 1.0 if cls.is_pressed(action) else 0.0
