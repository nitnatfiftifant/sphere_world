# SphereWorld — Stage 10: Preserve Far Silhouettes + Dither Cross-Fade

Stage 9 confirmed that the runtime selector works, but exposed a visible near/far pop. There were two contributors:

1. The selector replaced a cluster's near meshes with one far mesh in a single frame.
2. The far bake used the deepest LOD in every region. That reduced 458,780 source triangles to 55,608 (87.88% reduction), or about 5.5 triangles per original placement on average. This can remove small branches and foliage cards, not merely simplify them.

Stage 10 addresses both without changing the existing near-region data or collisions.

## Files to replace

Replace all three files in the project:

- `environment/editor/bake_far_field_cluster_meshes.gd`
- `environment/runtime/sw_environment_far_field_renderer.gd`
- `environment/shaders/sw_environment_merged.gdshader`

The resource class, far-field index, near-region mesh library, spatial index, collision manager and preview scene are unchanged.

## Change 1: less aggressive far geometry

The far bake now selects the **next-to-deepest available built-in LOD** per near region:

- 1 LOD level: select LOD1.
- 2 levels: select LOD1, not LOD2.
- 3 levels: select LOD2, not LOD3.
- 4 levels: select LOD3, not LOD4.
- No LOD: keep the original base indices.

Based on the current `region_mesh_lod_report.txt`, this should produce about 129,532 far triangles instead of 55,608. That's still about 71.8% fewer triangles than the source geometry, but preserves considerably more of each tree's shape. The editor script calculates and validates the real result during the bake.

Run `environment/editor/bake_far_field_cluster_meshes.gd` after replacing it. It overwrites only `environment/data/far_field_mesh_library.res` and its report. It does not modify the source near meshes, LODs, spatial index, placements or collision profiles.

## Change 2: screen-space dither cross-fade

The runtime renderer now blends representations through complementary screen-space dither masks using per-instance scalar shader uniforms. Near and far representations share the same ShaderMaterial; no unique material is created per region or cluster.

- Projected cluster diameter >= 320 px: near geometry only.
- Projected cluster diameter <= 240 px: far geometry only.
- Between 240 and 320 px: near and far representations fade through complementary pixel masks.

The ordinary renderer's default per-instance fade is 1.0, so its appearance is unchanged. The collision manager remains fully independent from renderer visibility.

## Runtime test

1. Replace the three files above.
2. Run `environment/editor/bake_far_field_cluster_meshes.gd` via File -> Run.
3. Check `environment/data/far_field_mesh_bake_report.txt`: expect 288 far surfaces and roughly 129,532 triangles. The report must finish with validation passed after save/reload.
4. Reopen `environment/tests/environment_far_field_preview.tscn` and run it with F6.
5. F7 still cycles `AUTO -> FORCE_NEAR -> FORCE_FAR -> AUTO`.
6. In AUTO, move slowly through the transition band. Trees should change representation gradually rather than vanish in one frame.
7. Check FORCE_NEAR and FORCE_FAR separately. A few small branches may still be simplified at full far, but whole trees should not be missing from the source cluster geometry.

This update has not been run in the user's Godot environment. If the shader compiler or bake script reports an error, send the exact Output text before modifying any other project resources.
