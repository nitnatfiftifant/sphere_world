@tool
extends Resource
class_name SWEnvironmentSpatialIndex

## Adaptive kd-tree leaf regions built from placement origins. This resource is
## independent from render batches and can later be reused by collision queries.

@export var schema_version: int = 1
@export var source_database: SWEnvironmentPlacementDatabase
@export var max_region_placements: int = 80
@export var regions: Array[SWEnvironmentSpatialRegion] = []
@export_storage var placement_region_ids: PackedInt32Array = PackedInt32Array()


func validate(database: SWEnvironmentPlacementDatabase = null) -> PackedStringArray:
	var errors := PackedStringArray()
	var source := database if database != null else source_database

	if schema_version != 1:
		errors.append("Unsupported spatial-index schema version: %d." % schema_version)
	if source == null:
		errors.append("Spatial index has no source placement database.")
		return errors
	if not source.transforms_are_world_space:
		errors.append("Spatial index requires world-space placement transforms.")
	if database != null and source_database != null and not source_database.resource_path.is_empty() and source_database.resource_path != database.resource_path:
		errors.append("Spatial index references a different placement database resource.")
	if regions.is_empty():
		errors.append("Spatial index contains no regions.")
	if max_region_placements <= 0:
		errors.append("max_region_placements must be positive.")

	var placement_count := source.get_instance_count()
	if placement_region_ids.size() != placement_count:
		errors.append("Placement-to-region map size mismatch: expected %d, found %d." % [placement_count, placement_region_ids.size()])
		return errors

	var seen := PackedByteArray()
	seen.resize(placement_count)
	for placement_index in placement_count:
		seen[placement_index] = 0

	for region_index in regions.size():
		var region := regions[region_index]
		if region == null:
			errors.append("Spatial index contains a null region at index %d." % region_index)
			continue
		if region.region_id != region_index:
			errors.append("Region order/ID mismatch at index %d: region_id=%d." % [region_index, region.region_id])
		if region.placement_indices.is_empty():
			errors.append("Region %d contains no placements." % region_index)
		if region.bounds.size.x < 0.0 or region.bounds.size.y < 0.0 or region.bounds.size.z < 0.0:
			errors.append("Region %d has invalid bounds." % region_index)

		for placement_index in region.placement_indices:
			if placement_index < 0 or placement_index >= placement_count:
				errors.append("Region %d contains out-of-range placement index %d." % [region_index, placement_index])
				continue
			if seen[placement_index] != 0:
				errors.append("Placement %d is assigned to more than one region." % placement_index)
			else:
				seen[placement_index] = 1
			if placement_region_ids[placement_index] != region_index:
				errors.append("Placement %d has inconsistent region mapping." % placement_index)

	for placement_index in placement_count:
		if seen[placement_index] == 0:
			errors.append("Placement %d is not assigned to a spatial region." % placement_index)
			if errors.size() > 32:
				errors.append("Further spatial-index validation errors omitted.")
				break

	return errors
