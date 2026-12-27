@tool
extends EditorScript

## Builds a deterministic adaptive 3D kd-tree over the migrated placement data.
## A leaf is accepted only when BOTH its placement count and spatial extent are
## within budget. This keeps render regions spatially compact instead of merely
## limiting the number of placements in each region.
## This only creates environment/data/spatial_index.tres and its report. It does
## not edit level.tscn, Generated, or the original placement database.

const DATABASE_PATH := "res://environment/data/placement_database.tres"
const OUTPUT_PATH := "res://environment/data/spatial_index.tres"
const REPORT_PATH := "res://environment/data/spatial_partition_report.txt"
const MAX_REGION_PLACEMENTS := 80
const MAX_REGION_POINT_DIAGONAL := 160.0
const MAX_TREE_DEPTH := 32


func _run() -> void:
	var database := ResourceLoader.load(DATABASE_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentPlacementDatabase
	if database == null:
		push_error("[SW Environment] Could not load placement database: %s." % DATABASE_PATH)
		return

	var database_errors := database.validate()
	if not database_errors.is_empty():
		for error_text in database_errors:
			push_error("[SW Environment] Placement database: " + error_text)
		return

	if not database.transforms_are_world_space:
		push_error("[SW Environment] Spatial partition requires world-space placement transforms.")
		return

	var placement_count := database.get_instance_count()
	var points := PackedVector3Array()
	points.resize(placement_count)
	for placement_index in placement_count:
		points[placement_index] = database.get_instance_transform(placement_index).origin

	var indices: Array[int] = []
	indices.resize(placement_count)
	for placement_index in placement_count:
		indices[placement_index] = placement_index

	var leaf_indices: Array[PackedInt32Array] = []
	_split_region(indices, points, database.stable_ids, leaf_indices, 0)
	if leaf_indices.is_empty():
		push_error("[SW Environment] Spatial partition produced no regions.")
		return

	var spatial_index := SWEnvironmentSpatialIndex.new()
	spatial_index.schema_version = 1
	spatial_index.source_database = database
	spatial_index.max_region_placements = MAX_REGION_PLACEMENTS
	spatial_index.placement_region_ids.resize(placement_count)

	var occupancy_values: Array[int] = []
	var mesh_diagonal_values: Array[float] = []
	var point_diagonal_values: Array[float] = []
	var report_lines := PackedStringArray()
	report_lines.append("SphereWorld adaptive spatial partition")
	report_lines.append("Source database: %s" % DATABASE_PATH)
	report_lines.append("Placements: %d" % placement_count)
	report_lines.append("Target maximum placements per region: %d" % MAX_REGION_PLACEMENTS)
	report_lines.append("Target maximum placement-origin bounds diagonal: %.1f m" % MAX_REGION_POINT_DIAGONAL)
	report_lines.append("")

	for region_index in leaf_indices.size():
		var region_placements := leaf_indices[region_index]
		var region := SWEnvironmentSpatialRegion.new()
		region.region_id = region_index
		region.placement_indices = region_placements
		region.bounds = _calculate_region_world_bounds(database, region_placements)
		spatial_index.regions.append(region)

		for placement_index in region_placements:
			spatial_index.placement_region_ids[placement_index] = region_index

		var unique_species: Dictionary = {}
		for placement_index in region_placements:
			unique_species[int(database.species_ids[placement_index])] = true

		var mesh_diagonal := region.bounds.size.length()
		var point_diagonal := _calculate_point_bounds(points, _to_int_array(region_placements)).size.length()
		occupancy_values.append(region_placements.size())
		mesh_diagonal_values.append(mesh_diagonal)
		point_diagonal_values.append(point_diagonal)
		report_lines.append("Region %03d | placements=%d | species=%d | origin_diagonal=%.1f m | mesh_bounds_diagonal=%.1f m | mesh_bounds_size=(%.1f, %.1f, %.1f)" % [
			region_index,
			region_placements.size(),
			unique_species.size(),
			point_diagonal,
			mesh_diagonal,
			region.bounds.size.x,
			region.bounds.size.y,
			region.bounds.size.z,
		])

	var index_errors := spatial_index.validate(database)
	if not index_errors.is_empty():
		for error_text in index_errors:
			push_error("[SW Environment] Spatial index: " + error_text)
		return

	var output_directory := ProjectSettings.globalize_path("res://environment/data")
	var directory_error := DirAccess.make_dir_recursive_absolute(output_directory)
	if directory_error != OK:
		push_error("[SW Environment] Could not create environment/data. Error code: %d." % directory_error)
		return

	var save_error := ResourceSaver.save(spatial_index, OUTPUT_PATH)
	if save_error != OK:
		push_error("[SW Environment] Failed to save spatial index. Error code: %d." % save_error)
		return

	var reloaded := ResourceLoader.load(OUTPUT_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentSpatialIndex
	if reloaded == null:
		push_error("[SW Environment] Spatial index was saved but could not be reloaded.")
		return
	var reload_errors := reloaded.validate(database)
	if not reload_errors.is_empty():
		for error_text in reload_errors:
			push_error("[SW Environment] Reload validation: " + error_text)
		return
	if reloaded.regions.size() != leaf_indices.size():
		push_error("[SW Environment] Region count changed during save/reload verification.")
		return

	occupancy_values.sort()
	mesh_diagonal_values.sort()
	point_diagonal_values.sort()
	var occupancy_total := 0
	for value in occupancy_values:
		occupancy_total += value
	var average_occupancy := float(occupancy_total) / float(maxi(occupancy_values.size(), 1))
	var median_index := int(occupancy_values.size() / 2)
	var p90_index := mini(int(floor(float(mesh_diagonal_values.size() - 1) * 0.9)), mesh_diagonal_values.size() - 1)
	var median_mesh_diagonal := mesh_diagonal_values[median_index]
	var p90_mesh_diagonal := mesh_diagonal_values[p90_index]
	var max_mesh_diagonal := mesh_diagonal_values[mesh_diagonal_values.size() - 1]
	var median_point_diagonal := point_diagonal_values[median_index]
	var max_point_diagonal := point_diagonal_values[point_diagonal_values.size() - 1]

	report_lines.append("")
	report_lines.append("Summary:")
	report_lines.append("Regions: %d" % reloaded.regions.size())
	report_lines.append("Occupancy min/median/max: %d / %d / %d" % [occupancy_values[0], occupancy_values[median_index], occupancy_values[occupancy_values.size() - 1]])
	report_lines.append("Occupancy average: %.2f" % average_occupancy)
	report_lines.append("Placement-origin bounds diagonal median/max: %.1f / %.1f m" % [median_point_diagonal, max_point_diagonal])
	report_lines.append("Full mesh bounds diagonal median / p90 / max: %.1f / %.1f / %.1f m" % [median_mesh_diagonal, p90_mesh_diagonal, max_mesh_diagonal])
	report_lines.append("Validation: passed after save/reload")

	var report_file := FileAccess.open(REPORT_PATH, FileAccess.WRITE)
	if report_file == null:
		push_warning("[SW Environment] Spatial index saved, but report file could not be written.")
	else:
		report_file.store_string("\n".join(report_lines) + "\n")
		report_file.close()

	print("[SW Environment] Spatial partition completed.")
	print("[SW Environment] Placements: %d | Regions: %d | Occupancy median: %d | average: %.1f." % [placement_count, reloaded.regions.size(), occupancy_values[median_index], average_occupancy])
	print("[SW Environment] Origin bounds diagonal median/max: %.1f / %.1f m." % [median_point_diagonal, max_point_diagonal])
	print("[SW Environment] Full mesh bounds diagonal median/p90/max: %.1f / %.1f / %.1f m." % [median_mesh_diagonal, p90_mesh_diagonal, max_mesh_diagonal])
	print("[SW Environment] Saved: %s" % OUTPUT_PATH)
	print("[SW Environment] Region assignment verified after save/reload.")


func _split_region(indices: Array[int], points: PackedVector3Array, stable_ids: PackedInt64Array, output: Array[PackedInt32Array], depth: int) -> void:
	if indices.is_empty():
		return
	var point_bounds := _calculate_point_bounds(points, indices)
	var within_count_budget := indices.size() <= MAX_REGION_PLACEMENTS
	var within_extent_budget := point_bounds.size.length() <= MAX_REGION_POINT_DIAGONAL
	if (within_count_budget and within_extent_budget) or depth >= MAX_TREE_DEPTH or indices.size() <= 1:
		var packed := PackedInt32Array()
		packed.resize(indices.size())
		for item_index in indices.size():
			packed[item_index] = indices[item_index]
		output.append(packed)
		return

	var axis := 0
	if point_bounds.size.y > point_bounds.size.x:
		axis = 1
	if point_bounds.size.z > point_bounds.size[axis]:
		axis = 2

	indices.sort_custom(func(first_index: int, second_index: int) -> bool:
		var first_value := _axis_value(points[first_index], axis)
		var second_value := _axis_value(points[second_index], axis)
		if first_value == second_value:
			return stable_ids[first_index] < stable_ids[second_index]
		return first_value < second_value
	)

	var middle := int(indices.size() / 2)
	if middle <= 0 or middle >= indices.size():
		var fallback := PackedInt32Array()
		for placement_index in indices:
			fallback.append(placement_index)
		output.append(fallback)
		return

	var left: Array[int] = []
	var right: Array[int] = []
	for item_index in indices.size():
		if item_index < middle:
			left.append(indices[item_index])
		else:
			right.append(indices[item_index])
	_split_region(left, points, stable_ids, output, depth + 1)
	_split_region(right, points, stable_ids, output, depth + 1)


func _axis_value(value: Vector3, axis: int) -> float:
	match axis:
		0:
			return value.x
		1:
			return value.y
		_:
			return value.z


func _calculate_point_bounds(points: PackedVector3Array, indices: Array[int]) -> AABB:
	var result := AABB(points[indices[0]], Vector3.ZERO)
	for item_index in range(1, indices.size()):
		result = result.expand(points[indices[item_index]])
	return result


func _to_int_array(values: PackedInt32Array) -> Array[int]:
	var result: Array[int] = []
	for value in values:
		result.append(value)
	return result


func _calculate_region_world_bounds(database: SWEnvironmentPlacementDatabase, region_placements: PackedInt32Array) -> AABB:
	var result := AABB()
	var has_bounds := false
	var library := database.species_library

	for placement_index in region_placements:
		var definition := library.get_species_by_id(database.species_ids[placement_index])
		if definition == null or definition.near_mesh == null:
			continue
		var mesh_bounds := definition.near_mesh.get_aabb()
		var placement_transform := database.get_instance_transform(placement_index)
		for corner_index in 8:
			var corner := mesh_bounds.position + Vector3(
				mesh_bounds.size.x if (corner_index & 1) != 0 else 0.0,
				mesh_bounds.size.y if (corner_index & 2) != 0 else 0.0,
				mesh_bounds.size.z if (corner_index & 4) != 0 else 0.0
			)
			var world_corner := placement_transform * corner
			if not has_bounds:
				result = AABB(world_corner, Vector3.ZERO)
				has_bounds = true
			else:
				result = result.expand(world_corner)

	if not has_bounds:
		return AABB()
	return result
