@tool
extends EditorScript

## Rebuilds the existing tree capsule profiles from each model's central trunk
## vertices. The tree shadow meshes contain a compact central trunk section,
## separated from the broad crossed foliage cards. This avoids guessed global
## trunk dimensions and preserves each model's own proportions.
##
## The script changes only environment/data/species_library.tres and writes a
## one-time backup before saving. It does not modify placement_database.tres,
## spatial_index.tres, level.tscn, or any render resources.

const SPECIES_LIBRARY_PATH := "res://environment/data/species_library.tres"
const BACKUP_PATH := "res://environment/data/species_library_before_tree_collision_rebuild.tres"

## The center trunk vertices lie within 15% of the mesh's largest horizontal
## AABB dimension, measured from the mesh origin. The 36 current tree shadow
## meshes consistently expose the central trunk as a 20-vertex cluster.
const CORE_RADIUS_RATIO := 0.15
const EXPECTED_CORE_VERTEX_COUNT := 20
const CORE_VERTEX_COUNT_TOLERANCE := 4
const RADIUS_SAFETY_MULTIPLIER := 1.03
const MIN_TRUNK_RADIUS := 0.05
const MIN_TRUNK_HEIGHT := 0.2


func _run() -> void:
	var library := ResourceLoader.load(
		SPECIES_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentSpeciesLibrary
	if library == null:
		push_error("[SW Environment Collision] Could not load species library: %s." % SPECIES_LIBRARY_PATH)
		return

	if not FileAccess.file_exists(BACKUP_PATH):
		var source_absolute := ProjectSettings.globalize_path(SPECIES_LIBRARY_PATH)
		var backup_absolute := ProjectSettings.globalize_path(BACKUP_PATH)
		var copy_error := DirAccess.copy_absolute(source_absolute, backup_absolute)
		if copy_error != OK:
			push_error("[SW Environment Collision] Could not create species-library backup. Error code: %d." % copy_error)
			return

	var changed_count := 0
	var errors := PackedStringArray()
	var report_lines := PackedStringArray()

	for species in library.definitions:
		if species == null:
			continue
		if species.collision_profile != SWEnvironmentSpecies.CollisionProfile.TRUNK_CAPSULE:
			continue
		if species.near_mesh == null:
			errors.append("%s has no near_mesh." % String(species.key))
			continue
		if species.collision_parts.size() != 1:
			errors.append("%s has %d collision parts; expected exactly one trunk capsule." % [String(species.key), species.collision_parts.size()])
			continue

		var part := species.collision_parts[0]
		if part == null:
			errors.append("%s has a null collision part." % String(species.key))
			continue

		var source_mesh: Mesh = species.near_mesh.shadow_mesh
		if source_mesh == null:
			source_mesh = species.near_mesh
		if source_mesh.get_surface_count() < 1:
			errors.append("%s has no surface in its trunk-analysis mesh." % String(species.key))
			continue

		var arrays := source_mesh.surface_get_arrays(0)
		if arrays.size() <= Mesh.ARRAY_VERTEX:
			errors.append("%s has no vertex array." % String(species.key))
			continue
		var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
		if vertices.is_empty():
			errors.append("%s has an empty vertex array." % String(species.key))
			continue

		var bounds := source_mesh.get_aabb()
		var horizontal_half_extent := maxf(bounds.size.x, bounds.size.z) * 0.5
		var core_radius_limit := horizontal_half_extent * (CORE_RADIUS_RATIO * 2.0)
		if core_radius_limit <= 0.0:
			errors.append("%s has invalid horizontal bounds." % String(species.key))
			continue

		var core_vertices: Array[Vector3] = []
		var max_radius := 0.0
		var min_y := INF
		var max_y := -INF
		for vertex in vertices:
			var radial_distance := Vector2(vertex.x, vertex.z).length()
			if radial_distance > core_radius_limit:
				continue
			core_vertices.append(vertex)
			max_radius = maxf(max_radius, radial_distance)
			min_y = minf(min_y, vertex.y)
			max_y = maxf(max_y, vertex.y)

		if abs(core_vertices.size() - EXPECTED_CORE_VERTEX_COUNT) > CORE_VERTEX_COUNT_TOLERANCE:
			errors.append("%s trunk-vertex count is %d (expected about %d); profile was not changed." % [String(species.key), core_vertices.size(), EXPECTED_CORE_VERTEX_COUNT])
			continue
		var trunk_height := max_y - min_y
		if max_radius < MIN_TRUNK_RADIUS or trunk_height < MIN_TRUNK_HEIGHT:
			errors.append("%s produced invalid trunk dimensions: radius %.3f, height %.3f." % [String(species.key), max_radius, trunk_height])
			continue

		var capsule := part.shape as CapsuleShape3D
		if capsule == null:
			capsule = CapsuleShape3D.new()
			part.shape = capsule

		capsule.radius = max_radius * RADIUS_SAFETY_MULTIPLIER
		# CapsuleShape3D.height is the full tip-to-tip height. Extending by one
		# radius at both ends keeps the capsule's full-radius cross-section at
		# the top and bottom of the modeled trunk.
		capsule.height = trunk_height + capsule.radius * 2.0
		part.local_transform = Transform3D(
			Basis.IDENTITY,
			Vector3(0.0, (min_y + max_y) * 0.5, 0.0)
		)
		part.inherits_instance_scale = true
		changed_count += 1
		report_lines.append("%s | trunk radius %.3f m | trunk span %.3f m | capsule height %.3f m | center Y %.3f m | core vertices %d" % [
			String(species.key), capsule.radius, trunk_height, capsule.height,
			part.local_transform.origin.y, core_vertices.size()
		])

	if not errors.is_empty():
		for message in errors:
			push_error("[SW Environment Collision] Profile rebuild: " + message)
		push_error("[SW Environment Collision] Nothing was saved because one or more tree profiles failed validation. Backup retained at %s." % BACKUP_PATH)
		return

	if changed_count <= 0:
		push_error("[SW Environment Collision] No TRUNK_CAPSULE species were found. Nothing was saved.")
		return

	var library_errors := library.validate()
	if not library_errors.is_empty():
		for message in library_errors:
			push_error("[SW Environment Collision] Library validation: " + message)
		return

	var save_error := ResourceSaver.save(library, SPECIES_LIBRARY_PATH)
	if save_error != OK:
		push_error("[SW Environment Collision] Could not save species library. Error code: %d." % save_error)
		return

	var reloaded := ResourceLoader.load(
		SPECIES_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentSpeciesLibrary
	if reloaded == null:
		push_error("[SW Environment Collision] Saved library could not be reloaded. Restore the backup if needed: %s." % BACKUP_PATH)
		return

	var verification_errors := reloaded.validate()
	if not verification_errors.is_empty():
		for message in verification_errors:
			push_error("[SW Environment Collision] Reload validation: " + message)
		return

	print("[SW Environment Collision] Tree collision profiles rebuilt from model trunk vertices.")
	print("[SW Environment Collision] Updated tree species: %d." % changed_count)
	print("[SW Environment Collision] Instance scale remains enabled; runtime manager applies each placement's visual scale.")
	print("[SW Environment Collision] Backup: %s" % BACKUP_PATH)
	for line in report_lines:
		print("[SW Environment Collision] " + line)
