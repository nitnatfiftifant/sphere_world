@tool
extends EditorScript

## Builds a second, coarser spatial partition for distant environment clusters.
## Every cluster is made from complete near-render regions. The existing near
## index, baked meshes, LODs, species definitions and collision data are read-only.

const DATABASE_PATH := "res://environment/data/placement_database.tres"
const SPATIAL_INDEX_PATH := "res://environment/data/spatial_index.tres"
const OUTPUT_PATH := "res://environment/data/far_field_index.tres"
const REPORT_PATH := "res://environment/data/far_field_partition_report.txt"

const MAX_CLUSTER_PLACEMENTS := 256
const MAX_CLUSTER_ORIGIN_DIAGONAL := 400.0
const MAX_TREE_DEPTH := 32


func _run() -> void:
	var database := ResourceLoader.load(DATABASE_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentPlacementDatabase
	var spatial_index := ResourceLoader.load(SPATIAL_INDEX_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentSpatialIndex
	if database == null:
		push_error("[SW Far Field] Could not load placement database: %s." % DATABASE_PATH)
		return
	if spatial_index == null:
		push_error("[SW Far Field] Could not load near spatial index: %s." % SPATIAL_INDEX_PATH)
		return

	var database_errors := database.validate()
	for message in database_errors:
		push_error("[SW Far Field] Database: " + message)
	if not database_errors.is_empty():
		return
	var spatial_errors := spatial_index.validate(database)
	for message in spatial_errors:
		push_error("[SW Far Field] Near spatial index: " + message)
	if not spatial_errors.is_empty():
		return
	if not database.transforms_are_world_space:
		push_error("[SW Far Field] Placement transforms must be world-space.")
		return

	var placement_count := database.get_instance_count()
	var region_count := spatial_index.regions.size()
	var placement_origins := PackedVector3Array()
	placement_origins.resize(placement_count)
	for placement_index in placement_count:
		placement_origins[placement_index] = database.get_instance_transform(placement_index).origin

	var region_centers := PackedVector3Array()
	var region_placement_counts := PackedInt32Array()
	region_centers.resize(region_count)
	region_placement_counts.resize(region_count)
	for region_index in region_count:
		var region := spatial_index.regions[region_index]
		if region == null or region.placement_indices.is_empty():
			push_error("[SW Far Field] Near region %d is null or empty." % region_index)
			return
		var center := Vector3.ZERO
		for placement_index in region.placement_indices:
			center += placement_origins[placement_index]
		center /= float(region.placement_indices.size())
		region_centers[region_index] = center
		region_placement_counts[region_index] = region.placement_indices.size()

	var all_region_ids: Array[int] = []
	for region_index in region_count:
		all_region_ids.append(region_index)
	var region_groups: Array[PackedInt32Array] = []
	_split_region_group(
		all_region_ids,
		region_centers,
		region_placement_counts,
		placement_origins,
		spatial_index,
		region_groups,
		0
	)
	if region_groups.is_empty():
		push_error("[SW Far Field] Spatial partition produced no clusters.")
		return

	var far_index := SWEnvironmentFarFieldIndex.new()
	far_index.schema_version = 1
	far_index.source_database = database
	far_index.source_spatial_index = spatial_index
	far_index.max_cluster_placements = MAX_CLUSTER_PLACEMENTS
	far_index.max_cluster_origin_diagonal = MAX_CLUSTER_ORIGIN_DIAGONAL
	far_index.placement_cluster_ids.resize(placement_count)
	far_index.placement_cluster_ids.fill(-1)
	far_index.source_region_cluster_ids.resize(region_count)
	far_index.source_region_cluster_ids.fill(-1)

	for cluster_index in region_groups.size():
		var source_region_ids := region_groups[cluster_index]
		var cluster := SWEnvironmentFarFieldCluster.new()
		cluster.cluster_id = cluster_index
		cluster.source_region_ids = source_region_ids.duplicate()

		var has_visual_bounds := false
		var has_origin_bounds := false
		var visual_bounds := AABB()
		var origin_bounds := AABB()
		var placements := PackedInt32Array()
		for source_region_id in source_region_ids:
			var source_region := spatial_index.regions[source_region_id]
			if not has_visual_bounds:
				visual_bounds = source_region.bounds
				has_visual_bounds = true
			else:
				visual_bounds = visual_bounds.merge(source_region.bounds)
			far_index.source_region_cluster_ids[source_region_id] = cluster_index

			for placement_index in source_region.placement_indices:
				placements.append(placement_index)
				far_index.placement_cluster_ids[placement_index] = cluster_index
				var placement_origin := placement_origins[placement_index]
				if not has_origin_bounds:
					origin_bounds = AABB(placement_origin, Vector3.ZERO)
					has_origin_bounds = true
				else:
					origin_bounds = origin_bounds.expand(placement_origin)

		placements.sort()
		cluster.placement_indices = placements
		cluster.bounds = visual_bounds
		cluster.origin_bounds = origin_bounds
		far_index.clusters.append(cluster)

	var validation_errors := far_index.validate()
	if not validation_errors.is_empty():
		for message in validation_errors:
			push_error("[SW Far Field] Validation: " + message)
		return

	var save_error := ResourceSaver.save(far_index, OUTPUT_PATH)
	if save_error != OK:
		push_error("[SW Far Field] Failed to save %s. Error code: %d." % [OUTPUT_PATH, save_error])
		return

	var reloaded := ResourceLoader.load(OUTPUT_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentFarFieldIndex
	if reloaded == null:
		push_error("[SW Far Field] Index was saved but could not be reloaded.")
		return
	var reload_errors := reloaded.validate()
	if not reload_errors.is_empty():
		for message in reload_errors:
			push_error("[SW Far Field] Reload validation: " + message)
		return
	if reloaded.clusters.size() != region_groups.size():
		push_error("[SW Far Field] Cluster count changed after save/reload verification.")
		return

	var report_lines := _build_report(reloaded)
	var report_file := FileAccess.open(REPORT_PATH, FileAccess.WRITE)
	if report_file == null:
		push_warning("[SW Far Field] Index saved, but report file could not be written.")
	else:
		report_file.store_string("\n".join(report_lines) + "\n")
		report_file.close()

	EditorInterface.get_resource_filesystem().scan()
	print("[SW Far Field] Build completed.")
	print("[SW Far Field] Placements: %d | Near regions: %d | Far clusters: %d." % [placement_count, region_count, reloaded.clusters.size()])
	print("[SW Far Field] Cluster placement budget: %d | Origin-bounds diagonal: %.1f m." % [MAX_CLUSTER_PLACEMENTS, MAX_CLUSTER_ORIGIN_DIAGONAL])
	print("[SW Far Field] Validation: passed after save/reload.")
	print("[SW Far Field] Saved: %s" % OUTPUT_PATH)


func _split_region_group(
	region_ids: Array[int],
	region_centers: PackedVector3Array,
	region_placement_counts: PackedInt32Array,
	placement_origins: PackedVector3Array,
	spatial_index: SWEnvironmentSpatialIndex,
	output_groups: Array[PackedInt32Array],
	depth: int
) -> void:
	var metrics := _measure_region_group(region_ids, placement_origins, spatial_index)
	var placement_total := int(metrics["placement_count"])
	var origin_bounds: AABB = metrics["origin_bounds"]
	var origin_diagonal := origin_bounds.size.length()

	var within_budget := placement_total <= MAX_CLUSTER_PLACEMENTS and origin_diagonal <= MAX_CLUSTER_ORIGIN_DIAGONAL
	if within_budget or region_ids.size() <= 1:
		var packed_ids := PackedInt32Array()
		for region_id in region_ids:
			packed_ids.append(region_id)
		output_groups.append(packed_ids)
		return

	if depth >= MAX_TREE_DEPTH:
		push_error("[SW Far Field] Maximum tree depth reached with %d placements and %.1f m extent." % [placement_total, origin_diagonal])
		return

	var extent := origin_bounds.size
	var split_axis := 0
	if extent.y > extent.x:
		split_axis = 1
	if extent.z > extent[split_axis]:
		split_axis = 2

	var sorted_region_ids := region_ids.duplicate()
	sorted_region_ids.sort_custom(func(a: int, b: int) -> bool:
		var av := region_centers[a][split_axis]
		var bv := region_centers[b][split_axis]
		if is_equal_approx(av, bv):
			return a < b
		return av < bv
	)

	var left_placement_count := 0
	var split_index := 1
	for index in range(sorted_region_ids.size() - 1):
		left_placement_count += region_placement_counts[sorted_region_ids[index]]
		if left_placement_count * 2 >= placement_total:
			split_index = index + 1
			break
	split_index = clampi(split_index, 1, sorted_region_ids.size() - 1)

	var left_ids: Array[int] = []
	var right_ids: Array[int] = []
	for index in sorted_region_ids.size():
		if index < split_index:
			left_ids.append(sorted_region_ids[index])
		else:
			right_ids.append(sorted_region_ids[index])

	_split_region_group(left_ids, region_centers, region_placement_counts, placement_origins, spatial_index, output_groups, depth + 1)
	_split_region_group(right_ids, region_centers, region_placement_counts, placement_origins, spatial_index, output_groups, depth + 1)


func _measure_region_group(
	region_ids: Array[int],
	placement_origins: PackedVector3Array,
	spatial_index: SWEnvironmentSpatialIndex
) -> Dictionary:
	var origin_bounds := AABB()
	var has_origin := false
	var placement_count := 0
	for region_id in region_ids:
		var region := spatial_index.regions[region_id]
		placement_count += region.placement_indices.size()
		for placement_index in region.placement_indices:
			var origin := placement_origins[placement_index]
			if not has_origin:
				origin_bounds = AABB(origin, Vector3.ZERO)
				has_origin = true
			else:
				origin_bounds = origin_bounds.expand(origin)
	return {
		"placement_count": placement_count,
		"origin_bounds": origin_bounds,
	}


func _build_report(far_index: SWEnvironmentFarFieldIndex) -> PackedStringArray:
	var report := PackedStringArray()
	var occupancy: Array[int] = []
	var fine_region_counts: Array[int] = []
	var origin_diagonals: Array[float] = []
	var visual_diagonals: Array[float] = []
	var total_placements := 0

	report.append("SphereWorld far-field cluster partition")
	report.append("Source database: %s" % DATABASE_PATH)
	report.append("Source near spatial index: %s" % SPATIAL_INDEX_PATH)
	report.append("Placements: %d" % far_index.source_database.get_instance_count())
	report.append("Near regions: %d" % far_index.source_spatial_index.regions.size())
	report.append("Maximum placements per cluster: %d" % far_index.max_cluster_placements)
	report.append("Maximum placement-origin bounds diagonal: %.1f m" % far_index.max_cluster_origin_diagonal)
	report.append("")

	for cluster in far_index.clusters:
		var species_set: Dictionary = {}
		for placement_index in cluster.placement_indices:
			species_set[int(far_index.source_database.species_ids[placement_index])] = true
		var count := cluster.placement_indices.size()
		var fine_count := cluster.source_region_ids.size()
		var origin_diagonal := cluster.origin_bounds.size.length()
		var visual_diagonal := cluster.bounds.size.length()
		total_placements += count
		occupancy.append(count)
		fine_region_counts.append(fine_count)
		origin_diagonals.append(origin_diagonal)
		visual_diagonals.append(visual_diagonal)
		report.append("Cluster %03d | placements=%d | near_regions=%d | species=%d | origin_diagonal=%.1f m | visual_bounds_diagonal=%.1f m" % [
			cluster.cluster_id,
			count,
			fine_count,
			species_set.size(),
			origin_diagonal,
			visual_diagonal,
		])

	occupancy.sort()
	fine_region_counts.sort()
	origin_diagonals.sort()
	visual_diagonals.sort()
	report.append("")
	report.append("Summary:")
	report.append("Placements assigned: %d" % total_placements)
	report.append("Far clusters: %d" % far_index.clusters.size())
	report.append("Placements per cluster min/median/p90/max/average: %d / %d / %d / %d / %.2f" % [
		occupancy[0],
		_percentile_int(occupancy, 0.5),
		_percentile_int(occupancy, 0.9),
		occupancy[occupancy.size() - 1],
		float(total_placements) / float(maxi(occupancy.size(), 1)),
	])
	report.append("Near regions per cluster median/max: %d / %d" % [
		_percentile_int(fine_region_counts, 0.5),
		fine_region_counts[fine_region_counts.size() - 1],
	])
	report.append("Origin-bounds diagonal median/p90/max: %.1f / %.1f / %.1f m" % [
		_percentile_float(origin_diagonals, 0.5),
		_percentile_float(origin_diagonals, 0.9),
		origin_diagonals[origin_diagonals.size() - 1],
	])
	report.append("Visual-bounds diagonal median/p90/max: %.1f / %.1f / %.1f m" % [
		_percentile_float(visual_diagonals, 0.5),
		_percentile_float(visual_diagonals, 0.9),
		visual_diagonals[visual_diagonals.size() - 1],
	])
	report.append("Validation: passed after save/reload")
	return report


func _percentile_int(values: Array[int], fraction: float) -> int:
	var index := clampi(int(floor(float(values.size() - 1) * fraction)), 0, values.size() - 1)
	return values[index]


func _percentile_float(values: Array[float], fraction: float) -> float:
	var index := clampi(int(floor(float(values.size() - 1) * fraction)), 0, values.size() - 1)
	return values[index]
