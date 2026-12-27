@tool
extends Resource
class_name SWEnvironmentRegionMeshLibrary

## Pre-baked world-space geometry. One ArrayMesh (one material surface) per
## spatial region. All meshes are stored as subresources in one .res file.

@export var schema_version: int = 1
@export var source_database: SWEnvironmentPlacementDatabase
@export var source_spatial_index: SWEnvironmentSpatialIndex
@export var texture_array_data: SWEnvironmentTextureArrayData
@export var region_ids: PackedInt32Array = PackedInt32Array()
@export var region_meshes: Array[ArrayMesh] = []


func validate() -> PackedStringArray:
	var errors := PackedStringArray()
	if schema_version != 1:
		errors.append("Unsupported region-mesh library schema version: %d." % schema_version)
	if source_database == null:
		errors.append("Region-mesh library has no source placement database.")
	if source_spatial_index == null:
		errors.append("Region-mesh library has no source spatial index.")
	if texture_array_data == null:
		errors.append("Region-mesh library has no texture-array data.")
	if source_database == null or source_spatial_index == null or texture_array_data == null:
		return errors

	var database_errors := source_database.validate()
	for database_error in database_errors:
		errors.append("Database: " + database_error)
	var index_errors := source_spatial_index.validate(source_database)
	for index_error in index_errors:
		errors.append("Spatial index: " + index_error)
	var texture_errors := texture_array_data.validate()
	for texture_error in texture_errors:
		errors.append("Texture array: " + texture_error)
	if not errors.is_empty():
		return errors

	if region_ids.size() != region_meshes.size():
		errors.append("Region ID count (%d) does not match mesh count (%d)." % [region_ids.size(), region_meshes.size()])
	if region_ids.size() != source_spatial_index.regions.size():
		errors.append("Baked region count (%d) does not match spatial-index region count (%d)." % [region_ids.size(), source_spatial_index.regions.size()])

	var seen_ids: Dictionary = {}
	for mesh_index in region_meshes.size():
		var region_id := int(region_ids[mesh_index]) if mesh_index < region_ids.size() else -1
		if mesh_index < source_spatial_index.regions.size():
			var expected_region: SWEnvironmentSpatialRegion = source_spatial_index.regions[mesh_index]
			if expected_region == null:
				errors.append("Source spatial index has a null region at index %d." % mesh_index)
			elif region_id != expected_region.region_id:
				errors.append("Baked region order mismatch at mesh index %d: expected region %d, found %d." % [mesh_index, expected_region.region_id, region_id])
		if seen_ids.has(region_id):
			errors.append("Duplicate baked region ID: %d." % region_id)
		else:
			seen_ids[region_id] = true

		var mesh := region_meshes[mesh_index]
		if mesh == null:
			errors.append("Baked region %d has a null mesh." % region_id)
			continue
		if mesh.get_surface_count() != 1:
			errors.append("Baked region %d must contain exactly one surface, found %d." % [region_id, mesh.get_surface_count()])
			continue
		if mesh.surface_get_primitive_type(0) != Mesh.PRIMITIVE_TRIANGLES:
			errors.append("Baked region %d is not triangle geometry." % region_id)

	if errors.size() > 64:
		errors.resize(64)
		errors.append("Further region-mesh validation errors omitted.")
	return errors
