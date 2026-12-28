SphereWorld water / movement / tree runtime update
=================================================

This update is based on the current main branch files inspected on 2026-12-28.
It does NOT modify level.tscn, player.tscn, water_surface_material.tres,
underwater_post_process_material.tres, species_library.tres, or placement_database.tres.

REPLACE these existing files:

  level/level.gd
  code/character_controller.gd
  systems/water/shaders/water_surface.gdshader
  systems/water/water_controller.gd
  systems/water/water_controller.tscn

ADD this new file:

  environment/runtime/sw_tree_collision_manager.gd

No manual node insertion is needed. The existing level.gd script is attached to
the root of level.tscn. It now:

  - applies unshaded, double-sided material overrides to the existing tree and
    bush MultiMesh surfaces in the editor and at runtime;
  - creates the WaterController at runtime without assigning or replacing the
    water mesh's ShaderMaterial;
  - disables the old generic tree collider pool and installs the replacement
    manager that reads the current Generated MultiMeshes and the per-species
    collision profiles.

Water material:
  - Keep your existing manual material assignment on SW Water Authoring.
  - Keep water_surface_material.tres exactly as it is. All current values in it
    are preserved.
  - A new shader uniform `surface_opacity` defaults to 0.34. It is separate
    from shallow_color.a/deep_color.a so the inside of the shell is not forced
    to render fully opaque. It can be adjusted in the ShaderMaterial inspector.
  - The underwater post-process material is not modified. The new controller
    displays it through a CanvasLayer with BackBufferCopy (full viewport),
    above the existing Panini and PSX layers.

Water interaction:
  - No Area3D, VHACD, generated collision volume, surface classification, or
    material assignment is used.
  - The controller reads the inner/outer radial bounds of the existing thick
    spherical water mesh. It uses this radial band for swimming and camera
    underwater state.
  - Space swims toward the inner shell boundary. Shift dives outward while in
    water. WASD controls tangential movement.

Jump:
  - Existing scene overrides are untouched. In particular sprint_speed,
    jump_velocity, and GravityCharacter.align_speed remain as serialized in
    level.tscn.
  - The controller adds a 0.16 s jump buffer, 0.18 s coyote time, and 1.2 m
    floor snap. It also calls apply_floor_snap while falling/grounded.

Trees:
  - Source meshes/material resources are not edited. Per-instance surface
    overrides preserve albedo textures, alpha scissor, UV settings, and vertex
    color settings while switching to unshaded + cull-disabled rendering.
  - Tree colliders are built from SWEnvironmentSpecies.collision_parts and
    inherit each MultiMesh instance's actual scale.
  - Bush species with CollisionProfile.NONE remain collisionless.
  - The replacement manager reads the current Generated MultiMeshes. It does
    not read the currently stale placement_database.tres.

Install by copying the files to the paths above, then reopen level.tscn.
No Blender re-export or scatter regeneration is required for these changes.
