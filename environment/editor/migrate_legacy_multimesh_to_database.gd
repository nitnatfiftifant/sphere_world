@tool
extends EditorScript

## One-shot, non-destructive migration from the current level.tscn MultiMeshes.
## It creates typed species definitions and a compact placement database.
## It never changes level.tscn or deletes the legacy Generated node.

const SPECIES_LIBRARY_PATH := "res://environment/data/species_library.tres"
const PLACEMENT_DATABASE_PATH := "res://environment/data/placement_database.tres"
const REPORT_PATH := "res://environment/data/migration_report.txt"

const BUSH_KEYS := [
	"Bush01", "Bush02", "Bush03", "Bush04",
	"Bush05", "Bush06", "Bush07", "Bush08",
]
const TREE_KEYS := [
	"Tree01", "Tree02", "Tree03", "Tree04", "Tree05", "Tree06",
	"Tree07", "Tree08", "Tree09", "Tree10", "Tree11", "Tree12",
	"Tree13", "Tree14", "Tree15", "Tree16", "Tree17", "Tree18",
	"Tree19", "Tree20", "Tree21", "Tree22", "Tree23", "Tree24",
	"Tree25", "Tree26", "Tree27", "Tree28", "Tree29", "Tree30",
	"Tree31", "Tree32", "Tree33", "Tree34", "Tree35", "Tree36",
]

const TREE_TRUNK_RADIUS := 0.18
const TREE_TRUNK_HEIGHT := 4.0


func _run() -> void:
	var scene_root := EditorInterface.get_edited_scene_root()
	if scene_root == null:
		push_error("[SW Environment] Open level.tscn in the editor before running this script.")
		return

	if FileAccess.file_exists(SPECIES_LIBRARY_PATH) or FileAccess.file_exists(PLACEMENT_DATABASE_PATH):
		push_error("[SW Environment] Output already exists. Nothing was overwritten. Move the existing output files before running migration again.")
		return

	var meshes_trees_nodes: Array[Node] = []
	_collect_nodes_named(scene_root, "MeshesTrees", meshes_trees_nodes)
	if meshes_trees_nodes.size() != 1:
		push_error("[SW Environment] Expected exactly one node named MeshesTrees, found %d." % meshes_trees_nodes.size())
		return

	var meshes_trees := meshes_trees_nodes[0] as Node3D
	if meshes_trees == null:
		push_error("[SW Environment] MeshesTrees is not a Node3D.")
		return

	var palette := meshes_trees.get_node_or_null("Palette") as Node3D
	var generated := meshes_trees.get_node_or_null("Generated") as Node3D
	if palette == null or generated == null:
		push_error("[SW Environment] MeshesTrees must contain direct child nodes named Palette and Generated.")
		return

	var palette_by_key: Dictionary = {}
	for child in palette.get_children():
		if not (child is MeshInstance3D):
			continue
		var model := child as MeshInstance3D
		if model.mesh == null:
			continue
		var key := String(model.name)
		if palette_by_key.has(key):
			push_error("[SW Environment] Duplicate model key in Palette: %s." % key)
			return
		palette_by_key[key] = model

	if palette_by_key.is_empty():
		push_error("[SW Environment] Palette contains no MeshInstance3D models.")
		return

	var sorted_keys: Array = palette_by_key.keys()
	sorted_keys.sort()

	var species_library := SWEnvironmentSpeciesLibrary.new()
	var species_id_by_key: Dictionary = {}
	var report_lines := PackedStringArray()
	var report_counts: Dictionary = {}
	var next_species_id := 1

	for key_value in sorted_keys:
		var key := String(key_value)
		var model := palette_by_key[key] as MeshInstance3D
		var definition := SWEnvironmentSpecies.new()
		definition.species_id = next_species_id
		definition.key = StringName(key)
		definition.category = SWEnvironmentSpecies.Category.VEGETATION
		definition.near_mesh = model.mesh
		definition.visibility_importance = SWEnvironmentSpecies.VisibilityImportance.ORDINARY
		definition.shadow_policy = SWEnvironmentSpecies.ShadowPolicy.NEVER
		definition.far_emissive_enabled = false

		if BUSH_KEYS.has(key):
			definition.collision_profile = SWEnvironmentSpecies.CollisionProfile.PRIMITIVE
			var bounds := model.mesh.get_aabb()
			var box := BoxShape3D.new()
			box.size = Vector3(
				maxf(bounds.size.x, 0.05),
				maxf(bounds.size.y, 0.05),
				maxf(bounds.size.z, 0.05)
			)
			var bush_part := SWEnvironmentCollisionPart.new()
			bush_part.shape = box
			bush_part.local_transform = Transform3D(Basis.IDENTITY, bounds.position + bounds.size * 0.5)
			bush_part.inherits_instance_scale = true
			definition.collision_parts.append(bush_part)
		elif TREE_KEYS.has(key):
			definition.collision_profile = SWEnvironmentSpecies.CollisionProfile.TRUNK_CAPSULE
			var capsule := CapsuleShape3D.new()
			capsule.radius = TREE_TRUNK_RADIUS
			capsule.height = TREE_TRUNK_HEIGHT
			var trunk_part := SWEnvironmentCollisionPart.new()
			trunk_part.shape = capsule
			trunk_part.local_transform = Transform3D(Basis.IDENTITY, Vector3(0.0, TREE_TRUNK_HEIGHT * 0.5, 0.0))
			trunk_part.inherits_instance_scale = false
			definition.collision_parts.append(trunk_part)
		else:
			push_error("[SW Environment] Model '%s' has no explicit initial type/collision mapping. Migration stopped." % key)
			return

		species_library.definitions.append(definition)
		species_id_by_key[key] = next_species_id
		report_counts[key] = 0
		next_species_id += 1

	var library_errors := species_library.validate()
	if not library_errors.is_empty():
		for error_text in library_errors:
			push_error("[SW Environment] Species library: " + error_text)
		return

	var database := SWEnvironmentPlacementDatabase.new()
	database.source_scene_path = scene_root.scene_file_path
	database.transforms_are_world_space = true
	database.species_library = species_library

	var per_species_local_index: Dictionary = {}
	var total_instances := 0
	var skipped_nodes := 0

	for child in generated.get_children():
		if not (child is MultiMeshInstance3D):
			skipped_nodes += 1
			continue

		var mmi := child as MultiMeshInstance3D
		var multimesh := mmi.multimesh
		if multimesh == null or multimesh.mesh == null or multimesh.instance_count <= 0:
			push_error("[SW Environment] Invalid or empty MultiMesh node: %s." % mmi.name)
			return
		if multimesh.transform_format != MultiMesh.TRANSFORM_3D:
			push_error("[SW Environment] MultiMesh '%s' does not use TRANSFORM_3D." % mmi.name)
			return

		var key := String(mmi.get_meta("scatter_mesh_name", ""))
		if key.is_empty() or not species_id_by_key.has(key):
			push_error("[SW Environment] MultiMesh '%s' has a missing or unknown scatter_mesh_name: '%s'." % [mmi.name, key])
			return

		var palette_model := palette_by_key[key] as MeshInstance3D
		if multimesh.mesh != palette_model.mesh and multimesh.mesh.resource_path != palette_model.mesh.resource_path:
			push_error("[SW Environment] Mesh mismatch for '%s'. Palette and Generated do not reference the same mesh resource." % key)
			return

		var species_id := int(species_id_by_key[key])
		var local_index := int(per_species_local_index.get(key, 0))
		for instance_index in range(multimesh.instance_count):
			var world_transform := mmi.global_transform * multimesh.get_instance_transform(instance_index)
			if not _transform_is_finite(world_transform):
				push_error("[SW Environment] Non-finite transform in '%s' at instance %d." % [mmi.name, instance_index])
				return

			# Species IDs are assigned from the sorted, explicit Palette keys.
			# The lower 32 bits preserve the original order within that species.
			var stable_id: int = (species_id << 32) | local_index
			database.append_placement(species_id, stable_id, world_transform)
			local_index += 1
			total_instances += 1

		per_species_local_index[key] = local_index
		report_counts[key] = int(report_counts[key]) + multimesh.instance_count

	if total_instances <= 0:
		push_error("[SW Environment] No placements were found under Generated.")
		return

	var database_errors := database.validate()
	if not database_errors.is_empty():
		for error_text in database_errors:
			push_error("[SW Environment] Placement database: " + error_text)
		return

	var output_directory := ProjectSettings.globalize_path("res://environment/data")
	var directory_error := DirAccess.make_dir_recursive_absolute(output_directory)
	if directory_error != OK:
		push_error("[SW Environment] Could not create output directory. Error code: %d." % directory_error)
		return

	var library_save_error := ResourceSaver.save(species_library, SPECIES_LIBRARY_PATH)
	if library_save_error != OK:
		push_error("[SW Environment] Failed to save species library. Error code: %d." % library_save_error)
		return

	var saved_library := ResourceLoader.load(SPECIES_LIBRARY_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentSpeciesLibrary
	if saved_library == null:
		push_error("[SW Environment] Species library was saved but could not be loaded again.")
		return
	database.species_library = saved_library

	var database_save_error := ResourceSaver.save(database, PLACEMENT_DATABASE_PATH)
	if database_save_error != OK:
		push_error("[SW Environment] Species library was saved, but placement database save failed. Error code: %d." % database_save_error)
		return

	var reloaded_database := ResourceLoader.load(PLACEMENT_DATABASE_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentPlacementDatabase
	if reloaded_database == null:
		push_error("[SW Environment] Placement database was saved but could not be loaded again.")
		return

	var reloaded_errors := reloaded_database.validate()
	if not reloaded_errors.is_empty():
		for error_text in reloaded_errors:
			push_error("[SW Environment] Reload validation: " + error_text)
		return
	if reloaded_database.get_instance_count() != total_instances:
		push_error("[SW Environment] Reload count mismatch: wrote %d, read %d." % [total_instances, reloaded_database.get_instance_count()])
		return
	if not _float_buffers_match(database.transforms, reloaded_database.transforms):
		push_error("[SW Environment] Transform buffer changed during save/reload verification.")
		return

	report_lines.append("SphereWorld environment placement migration")
	report_lines.append("Source scene: %s" % scene_root.scene_file_path)
	report_lines.append("Species: %d" % species_library.definitions.size())
	report_lines.append("Placements: %d" % total_instances)
	report_lines.append("Skipped non-MultiMesh child nodes: %d" % skipped_nodes)
	report_lines.append("")
	report_lines.append("Per-species placement counts:")
	for key_value in sorted_keys:
		var key := String(key_value)
		report_lines.append("%s: %d" % [key, int(report_counts[key])])

	var report_file := FileAccess.open(REPORT_PATH, FileAccess.WRITE)
	if report_file != null:
		report_file.store_string("\n".join(report_lines) + "\n")
		report_file.close()

	print("[SW Environment] Migration completed.")
	print("[SW Environment] Species: %d | Placements: %d | Skipped non-MultiMesh child nodes: %d." % [species_library.definitions.size(), total_instances, skipped_nodes])
	print("[SW Environment] Saved: %s" % SPECIES_LIBRARY_PATH)
	print("[SW Environment] Saved: %s" % PLACEMENT_DATABASE_PATH)
	print("[SW Environment] Transform buffer verified after save/reload.")
	print("[SW Environment] Legacy Generated node and level.tscn were not modified.")


func _collect_nodes_named(root: Node, wanted_name: String, output: Array[Node]) -> void:
	if String(root.name) == wanted_name:
		output.append(root)
	for child in root.get_children():
		_collect_nodes_named(child, wanted_name, output)


func _transform_is_finite(value: Transform3D) -> bool:
	var b := value.basis
	var o := value.origin
	return (
		is_finite(b.x.x) and is_finite(b.x.y) and is_finite(b.x.z)
		and is_finite(b.y.x) and is_finite(b.y.y) and is_finite(b.y.z)
		and is_finite(b.z.x) and is_finite(b.z.y) and is_finite(b.z.z)
		and is_finite(o.x) and is_finite(o.y) and is_finite(o.z)
	)


func _float_buffers_match(first: PackedFloat32Array, second: PackedFloat32Array) -> bool:
	if first.size() != second.size():
		return false
	for value_index in first.size():
		if first[value_index] != second[value_index]:
			return false
	return true
