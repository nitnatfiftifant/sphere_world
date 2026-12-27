# SphereWorld

A first-person RPG set on the inner surface of a manually authored hollow spherical world.

The project currently targets Godot 4.8 (Forward+) with Jolt Physics. The Blender authoring/export workflow uses SphereWorld Add-on 1.3.2.

The default scene is `level/level.tscn`. The latest vegetation database renderer, collision manager and camera-aware near/far renderer have been tested in dedicated preview scenes, but have not yet replaced the legacy `MeshesTrees` setup in the main scene.

For the current repository snapshot, architecture status and the cleanup sequence, see [`doc/PROJECT_STATUS_RU.md`](doc/PROJECT_STATUS_RU.md) and [`doc/CLEANUP_PLAN_RU.md`](doc/CLEANUP_PLAN_RU.md).
