"""Animation3DSystem: advances Animator3D playback and computes bone palettes."""
from __future__ import annotations

from core.components.animator3d import Animator3D
from core.ecs import Entity, System


class Animation3DSystem(System):
    """Updates all Animator3D components each simulation step."""

    required_components = (Animator3D,)

    def update(self, dt: float, entities: list[Entity]) -> None:
        targets = entities
        if self.world is not None:
            try:
                targets = self.world.get_entities_with(Animator3D)
            except Exception:
                pass
        for entity in targets:
            animator = entity.get_component(Animator3D)
            if animator is None:
                continue
            animator.update(dt)
