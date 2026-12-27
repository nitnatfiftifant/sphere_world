@tool
extends Resource
class_name SWEnvironmentFarFieldIndex

## Coarse spatial hierarchy for far-field environment rendering.
## The existing spatial index remains the authoritative near-render/collision
## partition. Each source near region belongs to exactly one far-field cluster.

@export var schema_version: int = 1
@export var source_database: SWEnvironmentPlacementDatabase
@export var source_spatial_index: SWEnvironmentSpatialIndex
@export var max_cluster_placements: int = 256
@export var max_cluster_origin_diagonal: float = 400.0
@export var clusters: Array[SWEnvironmentFarFieldCluster] = []
@export_storage var placement_cluster_ids: PackedInt32Array = PackedInt32Array()
@export_storage var source_region_cluster_ids: PackedInt32Array = PackedInt32Array()


func validate() -> PackedStringArray:
	var errors := PackedStringArray()

	if schema_version != 1:
		errors.append("Unsupported far-field index schema version: %d." % schema_version)
	if source_database == null:
		errors.append("Far-field index has no source placement database.")
	if source_spatial_index == null:
		errors.append("Far-field index has no source spatial index.")
	if source_database == null or source_spatial_index == null:
		return errors

	if max_cluster_placements <= 0:
		errors.append("max_cluster_placements must be positive.")
	if max_cluster_origin_diagonal <= 0.0:
		errors.append("max_cluster_origin_diagonal must be positive.")

	var database_errors := source_database.validate()
	for message in database_errors:
		errors.append("Database: " + message)
	var spatial_errors := source_spatial_index.validate(source_database)
	for message in spatial_errors:
		errors.append("Spatial index: " + message)
	if not database_errors.is_empty() or not spatial_errors.is_empty():
		return errors

	if not source_database.resource_path.is_empty() and not source_spatial_index.source_database.resource_path.is_empty():
		if source_database.resource_path != source_spatial_index.source_database.resource_path:
			errors.append("Far-field index and source spatial index reference different placement databases.")

	var placement_count := source_database.get_instance_count()
	var near_region_count := source_spatial_index.regions.size()
	if placement_cluster_ids.size() != placement_count:
		errors.append("Placement-to-cluster map size mismatch: expected %d, found %d." % [placement_count, placement_cluster_ids.size()])
	if source_region_cluster_ids.size() != near_region_count:
		errors.append("Near-region-to-cluster map size mismatch: expected %d, found %d." % [near_region_count, source_region_cluster_ids.size()])
	if clusters.is_empty():
		errors.append("Far-field index contains no clusters.")
	if placement_cluster_ids.size() != placement_count or source_region_cluster_ids.size() != near_region_count:
		return errors

	var seen_placements := PackedByteArray()
	seen_placements.resize(placement_count)
	var seen_regions := PackedByteArray()
	seen_regions.resize(near_region_count)

	for cluster_index in clusters.size():
		var cluster := clusters[cluster_index]
		if cluster == null:
			errors.append("Far-field index contains a null cluster at index %d." % cluster_index)
			continue
		if cluster.cluster_id != cluster_index:
			errors.append("Cluster order/ID mismatch at index %d: cluster_id=%d." % [cluster_index, cluster.cluster_id])
		if cluster.source_region_ids.is_empty():
			errors.append("Cluster %d contains no source near regions." % cluster_index)
		if cluster.placement_indices.is_empty():
			errors.append("Cluster %d contains no placements." % cluster_index)
		if cluster.placement_indices.size() > max_cluster_placements:
			errors.append("Cluster %d exceeds the placement budget (%d > %d)." % [cluster_index, cluster.placement_indices.size(), max_cluster_placements])
		if cluster.origin_bounds.size.length() > max_cluster_origin_diagonal + 0.1:
			errors.append("Cluster %d exceeds the origin-bounds diagonal budget (%.2f m > %.2f m)." % [cluster_index, cluster.origin_bounds.size.length(), max_cluster_origin_diagonal])

		var expected_placement_count := 0
		var expected_origin_bounds := AABB()
		var expected_visual_bounds := AABB()
		var has_origin_bounds := false
		var has_visual_bounds := false
		var cluster_placement_set: Dictionary = {}

		for source_region_id in cluster.source_region_ids:
			if source_region_id < 0 or source_region_id >= near_region_count:
				errors.append("Cluster %d contains out-of-range source region ID %d." % [cluster_index, source_region_id])
				continue
			if seen_regions[source_region_id] != 0:
				errors.append("Source near region %d belongs to more than one far-field cluster." % source_region_id)
			else:
				seen_regions[source_region_id] = 1
			if source_region_cluster_ids[source_region_id] != cluster_index:
				errors.append("Source near region %d has an inconsistent far-cluster mapping." % source_region_id)

			var source_region := source_spatial_index.regions[source_region_id]
			if source_region == null:
				continue
			if not has_visual_bounds:
				expected_visual_bounds = source_region.bounds
				has_visual_bounds = true
			else:
				expected_visual_bounds = expected_visual_bounds.merge(source_region.bounds)

			for placement_index in source_region.placement_indices:
				if placement_index < 0 or placement_index >= placement_count:
					continue
				expected_placement_count += 1
				if cluster_placement_set.has(placement_index):
					errors.append("Cluster %d includes placement %d more than once through its source regions." % [cluster_index, placement_index])
				else:
					cluster_placement_set[placement_index] = true
				var placement_origin := source_database.get_instance_transform(placement_index).origin
				if not has_origin_bounds:
					expected_origin_bounds = AABB(placement_origin, Vector3.ZERO)
					has_origin_bounds = true
				else:
					expected_origin_bounds = expected_origin_bounds.expand(placement_origin)

		if cluster.placement_indices.size() != expected_placement_count:
			errors.append("Cluster %d placement count does not match the union of its source near regions." % cluster_index)
		if has_visual_bounds and not _aabb_contains(cluster.bounds, expected_visual_bounds, 0.1):
			errors.append("Cluster %d visual bounds do not contain all source near-region bounds." % cluster_index)
		if has_origin_bounds and not _aabb_contains(cluster.origin_bounds, expected_origin_bounds, 0.1):
			errors.append("Cluster %d origin bounds do not contain all placement origins." % cluster_index)

		var listed_placement_set: Dictionary = {}
		for placement_index in cluster.placement_indices:
			if placement_index < 0 or placement_index >= placement_count:
				errors.append("Cluster %d contains out-of-range placement index %d." % [cluster_index, placement_index])
				continue
			if listed_placement_set.has(placement_index):
				errors.append("Cluster %d contains duplicate placement index %d." % [cluster_index, placement_index])
			else:
				listed_placement_set[placement_index] = true
			if not cluster_placement_set.has(placement_index):
				errors.append("Cluster %d lists placement %d outside its source near regions." % [cluster_index, placement_index])
			if seen_placements[placement_index] != 0:
				errors.append("Placement %d belongs to more than one far-field cluster." % placement_index)
			else:
				seen_placements[placement_index] = 1
			if placement_cluster_ids[placement_index] != cluster_index:
				errors.append("Placement %d has an inconsistent far-cluster mapping." % placement_index)

	for source_region_id in near_region_count:
		if seen_regions[source_region_id] == 0:
			errors.append("Source near region %d is not assigned to a far-field cluster." % source_region_id)
	for placement_index in placement_count:
		if seen_placements[placement_index] == 0:
			errors.append("Placement %d is not assigned to a far-field cluster." % placement_index)

	if errors.size() > 128:
		errors.resize(128)
		errors.append("Further far-field index validation errors omitted.")
	return errors


func _aabb_contains(outer: AABB, inner: AABB, tolerance: float) -> bool:
	var outer_end := outer.position + outer.size
	var inner_end := inner.position + inner.size
	return (
		outer.position.x <= inner.position.x + tolerance
		and outer.position.y <= inner.position.y + tolerance
		and outer.position.z <= inner.position.z + tolerance
		and outer_end.x + tolerance >= inner_end.x
		and outer_end.y + tolerance >= inner_end.y
		and outer_end.z + tolerance >= inner_end.z
	)
