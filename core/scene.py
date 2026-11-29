from core.ecs import World
from core.components import Transform, CameraComponent, SpriteRenderer, Camera3D, Transform3D
from core.math3d import Vector3


class Scene:
    DIMENSION_2D = "2d"
    DIMENSION_3D = "3d"

    def __init__(self, name: str = "SampleScene", dimension: str = "2d"):
        self.name = name
        self.dimension = self.normalize_dimension(dimension)
        self.world = World()
        self._file_path: str = ""  # Path to the scene file when saved/loaded

    @staticmethod
    def normalize_dimension(value) -> str:
        dim = str(value or Scene.DIMENSION_2D).strip().lower()
        return Scene.DIMENSION_3D if dim == Scene.DIMENSION_3D else Scene.DIMENSION_2D

    @property
    def is_3d(self) -> bool:
        return self.dimension == Scene.DIMENSION_3D

    def setup_default(self):
        self.ensure_main_camera()

        cube = self.world.create_entity("Square")
        cube.add_component(Transform(x=400, y=300))
        cube.add_component(SpriteRenderer(color=(0, 200, 100), width=64, height=64))

        # Attach sample script
        from core.components.script import ScriptComponent
        import os
        script_path = os.path.join("projects", "default_project", "player_script.py")
        cube.add_component(ScriptComponent(script_path=script_path, class_name="PlayerController"))

    def ensure_main_camera(self, dimension: str | None = None):
        dim = self.normalize_dimension(dimension or self.dimension)
        for entity in self.world.entities:
            if entity.name != "Main Camera":
                continue
            if dim == Scene.DIMENSION_3D:
                camera = entity.get_component(Camera3D)
                if camera:
                    if not entity.get_component(Transform3D):
                        tr = Transform3D(x=0.0, y=2.0, z=8.0)
                        entity.add_component(tr)
                        tr.look_at(Vector3(0.0, 0.0, 0.0))
                    return entity
            else:
                camera = entity.get_component(CameraComponent)
                if camera:
                    if not entity.get_component(Transform):
                        entity.add_component(Transform(x=400, y=300))
                    return entity
        if dim == Scene.DIMENSION_3D:
            root = self.world.create_entity("Main Camera")
            tr = Transform3D(x=0.0, y=2.0, z=8.0)
            root.add_component(tr)
            tr.look_at(Vector3(0.0, 0.0, 0.0))
            root.add_component(Camera3D(active=True, priority=0))
            return root
        root = self.world.create_entity("Main Camera")
        root.add_component(Transform(x=400, y=300))
        root.add_component(CameraComponent(active=True, priority=0, zoom=1.0))
        return root

    def update(self, dt: float):
        self.world.update(dt)
