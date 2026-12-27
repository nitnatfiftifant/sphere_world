@tool
extends Resource
class_name SWEnvironmentFarFieldMeshLibrary

## Baked low-detail meshes for the coarse far-field clusters.
## Each mesh is made from the deepest available LOD of every source near region.
## Vertex attributes are compacted to vertices referenced by those selected LODs.

@export var schema_version: int = 1
@export var source_far_field_index: SWEnvironmentFarFieldIndex
@export var source_region_mesh_library: SWEnvironmentRegionMeshLibrary
@export var cluster_ids: PackedInt32Array = PackedInt32Array()
@export var cluster_meshes: Array[ArrayMesh] = []
@export var cluster_vertex_counts: PackedInt32Array = PackedInt32Array()
@export var cluster_base_triangle_counts: PackedInt32Array = PackedInt32Array()
@export var cluster_far_triangle_counts: PackedInt32Array = PackedInt32Array()
@export var cluster_lod_region_counts: PackedInt32Array = PackedInt32Array()
@export var cluster_fallback_region_counts: PackedInt32Array = PackedInt32Array()


func validate() -> PackedStringArray:
	var errors := PackedStringArray()
	if schema_version != 1:
		errors.append("Unsupported far-field mesh library schema version: %d." % schema_version)
	if source_far_field_index == null:
		errors.append("Far-field mesh library has no source far-field index.")
	if source_region_mesh_library == null:
		errors.append("Far-field mesh library has no source near-region mesh library.")
	if source_far_field_index == null or source_region_mesh_library == null:
		return errors

	var far_index_errors := source_far_field_index.validate()
	for message in far_index_errors:
		errors.append("Far-field index: " + message)
	var near_library_errors := source_region_mesh_library.validate()
	for message in near_library_errors:
		errors.append("Near mesh library: " + message)
	if not far_index_errors.is_empty() or not near_library_errors.is_empty():
		return errors

	var source_index := source_far_field_index.source_spatial_index
	if source_region_mesh_library.source_spatial_index.resource_path != source_index.resource_path:
		errors.append("Far-field mesh library and near mesh library reference different spatial indexes.")
	if source_region_mesh_library.source_database.resource_path != source_far_field_index.source_database.resource_path:
		errors.append("Far-field mesh library and near mesh library reference different placement databases.")

	var expected_count := source_far_field_index.clusters.size()
	if cluster_ids.size() != expected_count:
		errors.append("Cluster ID count mismatch: expected %d, found %d." % [expected_count, cluster_ids.size()])
	if cluster_meshes.size() != expected_count:
		errors.append("Cluster mesh count mismatch: expected %d, found %d." % [expected_count, cluster_meshes.size()])
	if cluster_vertex_counts.size() != expected_count:
		errors.append("Cluster vertex-count array size mismatch.")
	if cluster_base_triangle_counts.size() != expected_count:
		errors.append("Cluster base-triangle array size mismatch.")
	if cluster_far_triangle_counts.size() != expected_count:
		errors.append("Cluster far-triangle array size mismatch.")
	if cluster_lod_region_counts.size() != expected_count:
		errors.append("Cluster LOD-region array size mismatch.")
	if cluster_fallback_region_counts.size() != expected_count:
		errors.append("Cluster fallback-region array size mismatch.")
	if (
		cluster_ids.size() != expected_count
		or cluster_meshes.size() != expected_count
		or cluster_vertex_counts.size() != expected_count
		or cluster_base_triangle_counts.size() != expected_count
		or cluster_far_triangle_counts.size() != expected_count
		or cluster_lod_region_counts.size() != expected_count
		or cluster_fallback_region_counts.size() != expected_count
	):
		return errors

	for cluster_index in expected_count:
		var expected_cluster := source_far_field_index.clusters[cluster_index]
		if expected_cluster == null:
			errors.append("Source far-field index has a null cluster at index %d." % cluster_index)
			continue
		if cluster_ids[cluster_index] != expected_cluster.cluster_id:
			errors.append("Cluster order/ID mismatch at mesh index %d." % cluster_index)

		var mesh := cluster_meshes[cluster_index]
		if mesh == null:
			errors.append("Far-field cluster %d has a null mesh." % expected_cluster.cluster_id)
			continue
		if mesh.get_surface_count() != 1:
			errors.append("Far-field cluster %d must contain exactly one surface." % expected_cluster.cluster_id)
			continue
		if mesh.surface_get_primitive_type(0) != Mesh.PRIMITIVE_TRIANGLES:
			errors.append("Far-field cluster %d is not triangle geometry." % expected_cluster.cluster_id)
		if mesh.surface_get_array_len(0) != cluster_vertex_counts[cluster_index]:
			errors.append("Far-field cluster %d vertex count does not match its report data." % expected_cluster.cluster_id)
		if mesh.surface_get_array_index_len(0) != cluster_far_triangle_counts[cluster_index] * 3:
			errors.append("Far-field cluster %d index count does not match its triangle count." % expected_cluster.cluster_id)
		if cluster_far_triangle_counts[cluster_index] <= 0:
			errors.append("Far-field cluster %d has no triangles." % expected_cluster.cluster_id)
		if cluster_far_triangle_counts[cluster_index] > cluster_base_triangle_counts[cluster_index]:
			errors.append("Far-field cluster %d has more triangles than its near source geometry." % expected_cluster.cluster_id)

	if errors.size() > 128:
		errors.resize(128)
		errors.append("Further far-field mesh validation errors omitted.")
	return errors
