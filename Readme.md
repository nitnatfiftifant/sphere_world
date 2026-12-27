# SphereWorld

A first-person RPG set on the inner surface of a manually authored hollow world. Local up points toward the world center; gravity points radially outward.

## Project baseline

- Godot 4.8, Forward+, Jolt Physics.
- Blender SphereWorld Add-on 1.3.2.
- The world is authored manually. Runtime geometry must not assume a simple closed spherical shell or a six-face cube-sphere layout.
- Surface IDs control terrain materials; Scatter tags are independent authoring data.
- The environment placement database, spatial renderer, far-field renderer and collision manager are currently validated in preview scenes. Production integration remains a separate step.

See [the Russian project status](doc/PROJECT_STATUS_RU.md), [technical architecture](doc/PROJECT_DESCRIPTION.md), [world design](doc/Дизайн%20мира.md), and [RPG-system draft](doc/RPG_SYSTEM.md).
