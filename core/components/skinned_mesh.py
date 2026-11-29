"""Skinned 3D mesh renderer component for glTF skeletal meshes."""
from __future__ import annotations

from core.ecs import Component


class SkinnedMeshRenderer(Component):
    """Renders a skinned glTF (.glb/.gltf) mesh, deformed by a sibling Animator3D."""

    def __init__(
        self,
        mesh_path: str | None = None,
        mesh_name: str | None = None,
        texture_path: str | None = None,
        color: tuple[int, int, int] = (255, 255, 255),
        visible: bool = True,
        double_sided: bool = False,
        cast_shadows: bool = True,
        receive_shadows: bool = True,
        use_checker_fallback: bool = False,
    ):
        self.entity = None
        self.mesh_path = mesh_path
        self.mesh_name = mesh_name
        self.texture_path = texture_path
        self.color = (int(color[0]), int(color[1]), int(color[2]))
        self.visible = bool(visible)
        self.double_sided = bool(double_sided)
        self.cast_shadows = bool(cast_shadows)
        self.receive_shadows = bool(receive_shadows)
        self.use_checker_fallback = bool(use_checker_fallback)
        self._asset = None
        self._loaded_path: str | None = None

    def get_asset(self):
        """Return the cached GltfAsset for mesh_path (or None)."""
        if not self.mesh_path:
            return None
        if self._loaded_path != self.mesh_path:
            from core.mesh3d import load_gltf_asset
            self._asset = load_gltf_asset(self.mesh_path)
            self._loaded_path = self.mesh_path
        return self._asset

    def get_mesh(self):
        asset = self.get_asset()
        if asset is None:
            return None
        return asset.find_mesh(self.mesh_name)
