"""3D skeletal animation component: clip playback + bone palette evaluation."""
from __future__ import annotations

from core.ecs import Component


class Animator3D(Component):
    """Drives skeletal animation for a sibling SkinnedMeshRenderer.

    The animator resolves its glTF asset from the SkinnedMeshRenderer on the
    same entity (or from ``mesh_path`` when set explicitly), samples the
    selected clip each frame, and exposes ``bone_matrices`` for the renderer.
    """

    def __init__(
        self,
        animation_name: str | None = None,
        clip_index: int = 0,
        speed: float = 1.0,
        loop: bool = True,
        play_on_start: bool = True,
        mesh_path: str | None = None,
    ):
        self.entity = None
        self.animation_name = animation_name
        self.clip_index = int(clip_index)
        self.speed = float(speed)
        self.loop = bool(loop)
        self.play_on_start = bool(play_on_start)
        self.mesh_path = mesh_path

        self.time = 0.0
        self.is_playing = bool(play_on_start)
        self.is_finished = False
        self.current_clip_name: str | None = None

        self._asset = None
        self._clip = None
        self._asset_path: str | None = None
        self._bone_matrices: list = []
        self._skin_palettes: list[list] = []
        self._world_matrices: list = []

    # -- Asset / clip resolution -------------------------------------------

    def _resolve_asset_path(self) -> str | None:
        if self.mesh_path:
            return self.mesh_path
        if self.entity is not None:
            from core.components.skinned_mesh import SkinnedMeshRenderer
            mesh = self.entity.get_component(SkinnedMeshRenderer)
            if mesh is not None:
                return mesh.mesh_path
        return None

    def _ensure_asset(self):
        path = self._resolve_asset_path()
        if not path or path == self._asset_path:
            return self._asset
        from core.mesh3d import load_gltf_asset
        self._asset = load_gltf_asset(path)
        self._asset_path = path if self._asset is not None else None
        self._clip = None
        return self._asset

    def get_clip(self):
        asset = self._ensure_asset()
        if asset is None:
            return None
        if self._clip is None:
            self._clip = asset.find_clip(self.animation_name, self.clip_index)
            if self._clip is not None:
                self.current_clip_name = self._clip.name
        return self._clip

    def get_clip_names(self) -> list[str]:
        asset = self._ensure_asset()
        if asset is None:
            return []
        return [c.name for c in asset.clips]

    # -- Playback ------------------------------------------------------------

    def play(self, reset: bool = True) -> None:
        self.is_playing = True
        self.is_finished = False
        if reset:
            self.time = 0.0

    def stop(self) -> None:
        self.is_playing = False

    def pause(self) -> None:
        self.is_playing = False

    def update(self, dt: float) -> None:
        """Advance playback and refresh the bone palette. Called by Animation3DSystem."""
        clip = self.get_clip()
        if clip is None:
            self._bone_matrices = []
            self._skin_palettes = []
            self._world_matrices = []
            return

        if self.is_playing:
            self.time += float(dt) * self.speed
            duration = max(0.0, float(clip.duration))
            if duration > 0.0:
                if self.time >= duration:
                    if self.loop:
                        self.time = self.time % duration
                    else:
                        self.time = duration
                        self.is_playing = False
                        self.is_finished = True
                elif self.time < 0.0:
                    self.time = 0.0

        eval_key = (id(clip), float(self.time))
        if not self.is_playing and getattr(self, "_last_eval_key", None) == eval_key and self._bone_matrices:
            return

        asset = self._ensure_asset()
        if asset is None:
            self._bone_matrices = []
            self._skin_palettes = []
            self._world_matrices = []
            self._last_eval_key = None
            return
        from core.math3d import Matrix4
        from core.mesh3d import compute_skin_palettes_from_worlds, compute_world_matrices
        worlds = compute_world_matrices(asset, clip, self.time)
        palettes = compute_skin_palettes_from_worlds(asset, worlds)
        self._world_matrices = [Matrix4(w) for w in worlds]
        self._skin_palettes = palettes
        self._bone_matrices = palettes[0] if palettes else []
        self._last_eval_key = eval_key

    def get_bone_palette(self, skin_index: int = 0) -> list:
        if 0 <= skin_index < len(self._skin_palettes):
            return self._skin_palettes[skin_index]
        return self._bone_matrices

    @property
    def world_matrices(self) -> list:
        return self._world_matrices

    @property
    def bone_matrices(self) -> list:
        return self._bone_matrices

    @property
    def bone_count(self) -> int:
        return len(self._bone_matrices)

    def on_destroy(self) -> None:
        self._bone_matrices = []
        self._skin_palettes = []
        self._world_matrices = []
