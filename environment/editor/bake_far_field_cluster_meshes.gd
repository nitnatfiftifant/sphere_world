@tool
extends EditorScript

## Bakes one compact far-field ArrayMesh per coarse cluster.
## Each source near-region contributes its next-to-deepest available built-in LOD index buffer.
## Regions without LOD data fall back to their unchanged base index buffer.
## Regions with one LOD use LOD1; regions without LOD use their base indices.
## Source meshes, LODs, spatial indexes, placements and collision data are read-only.

const FAR_INDEX_PATH := "res://environment/data/far_field_index.tres"
const NEAR_LIBRARY_PATH := "res://environment/data/region_mesh_library.res"
const OUTPUT_LIBRARY_PATH := "res://environment/data/far_field_mesh_library.res"
const REPORT_PATH := "res://environment/data/far_field_mesh_bake_report.txt"


func _run() -> void:
	var far_index := ResourceLoader.load(FAR_INDEX_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentFarFieldIndex
	var near_library := ResourceLoader.load(NEAR_LIBRARY_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentRegionMeshLibrary
	if far_index == null:
		push_error("[SW Far Field Bake] Could not load %s. Run build_far_field_index.gd first." % FAR_INDEX_PATH)
		return
	if near_library == null:
		push_error("[SW Far Field Bake] Could not load %s. Complete the near-region mesh bake first." % NEAR_LIBRARY_PATH)
		return

	var far_errors := far_index.validate()
	for message in far_errors:
		push_error("[SW Far Field Bake] Far-field index: " + message)
	if not far_errors.is_empty():
		return
	var near_errors := near_library.validate()
	for message in near_errors:
		push_error("[SW Far Field Bake] Near mesh library: " + message)
	if not near_errors.is_empty():
		return

	if far_index.source_spatial_index.resource_path != near_library.source_spatial_index.resource_path:
		push_error("[SW Far Field Bake] Far-field index and near mesh library use different spatial indexes.")
		return
	if far_index.source_database.resource_path != near_library.source_database.resource_path:
		push_error("[SW Far Field Bake] Far-field index and near mesh library use different placement databases.")
		return
	if far_index.source_spatial_index.regions.size() != near_library.region_meshes.size():
		push_error("[SW Far Field Bake] Near spatial-region count does not match the baked near mesh count.")
		return

	var region_importers: Array[ImporterMesh] = []
	var region_arrays: Array[Array] = []
	var regions_with_lod := 0
	var regions_without_lod := 0
	var total_source_base_triangles := 0
	var total_source_selected_triangles := 0

	for region_index in near_library.region_meshes.size():
		var source_mesh := near_library.region_meshes[region_index]
		if source_mesh == null or source_mesh.get_surface_count() != 1:
			push_error("[SW Far Field Bake] Near region %d is null or does not have exactly one surface." % region_index)
			return
		if source_mesh.surface_get_primitive_type(0) != Mesh.PRIMITIVE_TRIANGLES:
			push_error("[SW Far Field Bake] Near region %d is not triangle geometry." % region_index)
			return

		var arrays := source_mesh.surface_get_arrays(0)
		var array_errors := _validate_source_arrays(region_index, arrays)
		if not array_errors.is_empty():
			for message in array_errors:
				push_error("[SW Far Field Bake] " + message)
			return

		var importer_mesh := ImporterMesh.from_mesh(source_mesh)
		if importer_mesh == null or importer_mesh.get_surface_count() != 1:
			push_error("[SW Far Field Bake] Could not convert near region %d to ImporterMesh." % region_index)
			return

		var lod_count := importer_mesh.get_surface_lod_count(0)
		var base_indices: PackedInt32Array = arrays[Mesh.ARRAY_INDEX]
		var selected_indices := base_indices
		if lod_count > 0:
			var selected_lod_index := maxi(0, lod_count - 2)
			selected_indices = importer_mesh.get_surface_lod_indices(0, selected_lod_index)
			if selected_indices.is_empty() or selected_indices.size() % 3 != 0:
				push_error("[SW Far Field Bake] Near region %d has an invalid selected LOD index buffer." % region_index)
				return
			if selected_indices.size() > base_indices.size():
				push_error("[SW Far Field Bake] Near region %d selected LOD is larger than its base index buffer." % region_index)
				return
			regions_with_lod += 1
		else:
			regions_without_lod += 1

		var vertex_count := (arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array).size()
		if not _indices_are_valid(selected_indices, vertex_count):
			push_error("[SW Far Field Bake] Near region %d has an out-of-range index in the selected far geometry." % region_index)
			return

		region_importers.append(importer_mesh)
		region_arrays.append(arrays)
		total_source_base_triangles += int(base_indices.size() / 3)
		total_source_selected_triangles += int(selected_indices.size() / 3)

	if regions_with_lod <= 0:
		push_error("[SW Far Field Bake] No built-in LOD data could be read from the near mesh library. The source library was not modified.")
		return

	var far_library := SWEnvironmentFarFieldMeshLibrary.new()
	far_library.schema_version = 1
	far_library.source_far_field_index = far_index
	far_library.source_region_mesh_library = near_library

	var report := PackedStringArray()
	report.append("SphereWorld far-field cluster mesh bake")
	report.append("Source far-field index: %s" % FAR_INDEX_PATH)
	report.append("Source near-region mesh library: %s" % NEAR_LIBRARY_PATH)
	report.append("Selection: next-to-deepest available built-in LOD per near region; LOD1 used when only one exists; base indices used where no LOD exists")
	report.append("Vertex data: compacted to vertices referenced by selected indices")
	report.append("")

	var total_far_vertices := 0
	var total_far_triangles := 0
	var total_cluster_base_triangles := 0
	var maximum_cluster_vertices := 0
	var maximum_cluster_triangles := 0

	for cluster_index in far_index.clusters.size():
		var cluster := far_index.clusters[cluster_index]
		var build_result := _build_cluster_mesh(cluster, region_importers, region_arrays, near_library)
		var build_errors: PackedStringArray = build_result["errors"]
		if not build_errors.is_empty():
			for message in build_errors:
				push_error("[SW Far Field Bake] Cluster %03d: %s" % [cluster.cluster_id, message])
			return

		var cluster_mesh := build_result["mesh"] as ArrayMesh
		var vertex_count := int(build_result["vertices"])
		var base_triangle_count := int(build_result["base_triangles"])
		var far_triangle_count := int(build_result["far_triangles"])
		var lod_region_count := int(build_result["lod_regions"])
		var fallback_region_count := int(build_result["fallback_regions"])
		if cluster_mesh == null or cluster_mesh.get_surface_count() != 1:
			push_error("[SW Far Field Bake] Cluster %03d did not produce exactly one mesh surface." % cluster.cluster_id)
			return
		if vertex_count != cluster_mesh.surface_get_array_len(0):
			push_error("[SW Far Field Bake] Cluster %03d vertex count does not match its output mesh." % cluster.cluster_id)
			return
		if far_triangle_count * 3 != cluster_mesh.surface_get_array_index_len(0):
			push_error("[SW Far Field Bake] Cluster %03d index count does not match its output mesh." % cluster.cluster_id)
			return

		far_library.cluster_ids.append(cluster.cluster_id)
		far_library.cluster_meshes.append(cluster_mesh)
		far_library.cluster_vertex_counts.append(vertex_count)
		far_library.cluster_base_triangle_counts.append(base_triangle_count)
		far_library.cluster_far_triangle_counts.append(far_triangle_count)
		far_library.cluster_lod_region_counts.append(lod_region_count)
		far_library.cluster_fallback_region_counts.append(fallback_region_count)

		total_far_vertices += vertex_count
		total_far_triangles += far_triangle_count
		total_cluster_base_triangles += base_triangle_count
		maximum_cluster_vertices = maxi(maximum_cluster_vertices, vertex_count)
		maximum_cluster_triangles = maxi(maximum_cluster_triangles, far_triangle_count)

		report.append("Cluster %03d | placements=%d | near_regions=%d | vertices=%d | base_triangles=%d | far_triangles=%d | LOD_regions=%d | base_fallback_regions=%d" % [
			cluster.cluster_id,
			cluster.placement_indices.size(),
			cluster.source_region_ids.size(),
			vertex_count,
			base_triangle_count,
			far_triangle_count,
			lod_region_count,
			fallback_region_count,
		])

	if total_cluster_base_triangles != total_source_base_triangles:
		push_error("[SW Far Field Bake] Cluster source triangle total (%d) does not match near library (%d)." % [total_cluster_base_triangles, total_source_base_triangles])
		return
	if total_far_triangles != total_source_selected_triangles:
		push_error("[SW Far Field Bake] Far triangle total (%d) does not match the selected near-region LOD total (%d)." % [total_far_triangles, total_source_selected_triangles])
		return
	if total_far_triangles > total_source_base_triangles:
		push_error("[SW Far Field Bake] Far geometry unexpectedly contains more triangles than the source near geometry.")
		return

	var library_errors := far_library.validate()
	if not library_errors.is_empty():
		for message in library_errors:
			push_error("[SW Far Field Bake] Library validation: " + message)
		return

	var save_error := ResourceSaver.save(far_library, OUTPUT_LIBRARY_PATH)
	if save_error != OK:
		push_error("[SW Far Field Bake] Failed to save %s. Error code: %d." % [OUTPUT_LIBRARY_PATH, save_error])
		return

	var reloaded := ResourceLoader.load(OUTPUT_LIBRARY_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentFarFieldMeshLibrary
	if reloaded == null:
		push_error("[SW Far Field Bake] Far-field mesh library was saved but could not be reloaded.")
		return
	var reload_errors := reloaded.validate()
	if not reload_errors.is_empty():
		for message in reload_errors:
			push_error("[SW Far Field Bake] Reload validation: " + message)
		return

	var reloaded_vertices := 0
	var reloaded_triangles := 0
	var reloaded_surfaces := 0
	for mesh in reloaded.cluster_meshes:
		reloaded_vertices += mesh.surface_get_array_len(0)
		reloaded_triangles += int(mesh.surface_get_array_index_len(0) / 3)
		reloaded_surfaces += mesh.get_surface_count()
	if reloaded_vertices != total_far_vertices or reloaded_triangles != total_far_triangles:
		push_error("[SW Far Field Bake] Geometry totals changed after save/reload verification.")
		return
	if reloaded_surfaces != reloaded.cluster_meshes.size():
		push_error("[SW Far Field Bake] Expected exactly one surface per far-field cluster after reload.")
		return

	var reduction := 1.0 - float(total_far_triangles) / float(maxi(total_source_base_triangles, 1))
	report.append("")
	report.append("Summary:")
	report.append("Placements: %d" % far_index.source_database.get_instance_count())
	report.append("Near regions: %d" % near_library.region_meshes.size())
	report.append("Far clusters: %d" % reloaded.cluster_meshes.size())
	report.append("Far mesh surfaces: %d" % reloaded_surfaces)
	report.append("Source base triangles: %d" % total_source_base_triangles)
	report.append("Far triangles: %d" % total_far_triangles)
	report.append("Triangle reduction: %.2f%%" % (reduction * 100.0))
	report.append("Source regions using a generated LOD: %d" % regions_with_lod)
	report.append("Source regions falling back to base geometry: %d" % regions_without_lod)
	report.append("Compacted far vertices: %d" % reloaded_vertices)
	report.append("Maximum vertices in one cluster: %d" % maximum_cluster_vertices)
	report.append("Maximum triangles in one cluster: %d" % maximum_cluster_triangles)
	report.append("Validation: passed after save/reload")

	var report_file := FileAccess.open(REPORT_PATH, FileAccess.WRITE)
	if report_file == null:
		push_warning("[SW Far Field Bake] Mesh library saved, but report file could not be written.")
	else:
		report_file.store_string("\n".join(report) + "\n")
		report_file.close()

	EditorInterface.get_resource_filesystem().scan()
	print("[SW Far Field Bake] Build completed.")
	print("[SW Far Field Bake] Placements: %d | Near regions: %d | Far clusters: %d." % [
		far_index.source_database.get_instance_count(), near_library.region_meshes.size(), reloaded.cluster_meshes.size()
	])
	print("[SW Far Field Bake] Base triangles: %d | Far triangles: %d | Reduction: %.2f%%." % [
		total_source_base_triangles, total_far_triangles, reduction * 100.0
	])
	print("[SW Far Field Bake] Compacted vertices: %d | One surface per far cluster." % reloaded_vertices)
	print("[SW Far Field Bake] LOD regions: %d | Base fallbacks: %d." % [regions_with_lod, regions_without_lod])
	print("[SW Far Field Bake] Saved and verified: %s" % OUTPUT_LIBRARY_PATH)


func _validate_source_arrays(region_index: int, arrays: Array) -> PackedStringArray:
	var errors := PackedStringArray()
	if arrays.size() <= Mesh.ARRAY_INDEX:
		errors.append("Near region %d has an incomplete surface array." % region_index)
		return errors
	var vertices_value: Variant = arrays[Mesh.ARRAY_VERTEX]
	var normals_value: Variant = arrays[Mesh.ARRAY_NORMAL]
	var colors_value: Variant = arrays[Mesh.ARRAY_COLOR]
	var uvs_value: Variant = arrays[Mesh.ARRAY_TEX_UV]
	var uv2s_value: Variant = arrays[Mesh.ARRAY_TEX_UV2]
	var indices_value: Variant = arrays[Mesh.ARRAY_INDEX]
	if not (vertices_value is PackedVector3Array):
		errors.append("Near region %d is missing vertex data." % region_index)
	if not (normals_value is PackedVector3Array):
		errors.append("Near region %d is missing normal data." % region_index)
	if not (colors_value is PackedColorArray):
		errors.append("Near region %d is missing COLOR data required by the shared material." % region_index)
	if not (uvs_value is PackedVector2Array):
		errors.append("Near region %d is missing UV data required by the shared material." % region_index)
	if not (uv2s_value is PackedVector2Array):
		errors.append("Near region %d is missing UV2 data required by the shared material." % region_index)
	if not (indices_value is PackedInt32Array):
		errors.append("Near region %d is missing indexed triangle data." % region_index)
	if not errors.is_empty():
		return errors

	var vertex_count := (vertices_value as PackedVector3Array).size()
	if (normals_value as PackedVector3Array).size() != vertex_count:
		errors.append("Near region %d normal count does not match its vertex count." % region_index)
	if (colors_value as PackedColorArray).size() != vertex_count:
		errors.append("Near region %d COLOR count does not match its vertex count." % region_index)
	if (uvs_value as PackedVector2Array).size() != vertex_count:
		errors.append("Near region %d UV count does not match its vertex count." % region_index)
	if (uv2s_value as PackedVector2Array).size() != vertex_count:
		errors.append("Near region %d UV2 count does not match its vertex count." % region_index)
	var indices := indices_value as PackedInt32Array
	if indices.is_empty() or indices.size() % 3 != 0:
		errors.append("Near region %d has an invalid base index buffer." % region_index)
	return errors


func _indices_are_valid(indices: PackedInt32Array, vertex_count: int) -> bool:
	if indices.is_empty() or indices.size() % 3 != 0:
		return false
	for index in indices:
		if index < 0 or index >= vertex_count:
			return false
	return true


func _build_cluster_mesh(
	cluster: SWEnvironmentFarFieldCluster,
	region_importers: Array[ImporterMesh],
	region_arrays: Array[Array],
	near_library: SWEnvironmentRegionMeshLibrary
) -> Dictionary:
	var errors := PackedStringArray()
	var vertices := PackedVector3Array()
	var normals := PackedVector3Array()
	var colors := PackedColorArray()
	var uvs := PackedVector2Array()
	var uv2s := PackedVector2Array()
	var indices := PackedInt32Array()
	var base_triangles := 0
	var far_triangles := 0
	var lod_regions := 0
	var fallback_regions := 0

	for source_region_id in cluster.source_region_ids:
		if source_region_id < 0 or source_region_id >= region_importers.size():
			errors.append("Source near region ID %d is out of range." % source_region_id)
			continue
		if int(near_library.region_ids[source_region_id]) != source_region_id:
			errors.append("Source near region order mismatch at ID %d." % source_region_id)
			continue

		var source_arrays: Array = region_arrays[source_region_id]
		var source_vertices: PackedVector3Array = source_arrays[Mesh.ARRAY_VERTEX]
		var source_normals: PackedVector3Array = source_arrays[Mesh.ARRAY_NORMAL]
		var source_colors: PackedColorArray = source_arrays[Mesh.ARRAY_COLOR]
		var source_uvs: PackedVector2Array = source_arrays[Mesh.ARRAY_TEX_UV]
		var source_uv2s: PackedVector2Array = source_arrays[Mesh.ARRAY_TEX_UV2]
		var base_indices: PackedInt32Array = source_arrays[Mesh.ARRAY_INDEX]
		base_triangles += int(base_indices.size() / 3)

		var importer_mesh := region_importers[source_region_id]
		var lod_count := importer_mesh.get_surface_lod_count(0)
		var selected_indices := base_indices
		if lod_count > 0:
			var selected_lod_index := maxi(0, lod_count - 2)
			selected_indices = importer_mesh.get_surface_lod_indices(0, selected_lod_index)
			lod_regions += 1
		else:
			fallback_regions += 1
		if not _indices_are_valid(selected_indices, source_vertices.size()):
			errors.append("Source near region %d has invalid selected indices." % source_region_id)
			continue
		far_triangles += int(selected_indices.size() / 3)

		# LODs reference the original region vertices. Compact only the vertices
		# actually used by this selected index buffer before appending the region.
		var vertex_remap: Dictionary = {}
		for old_index_value in selected_indices:
			var old_index := int(old_index_value)
			if not vertex_remap.has(old_index):
				var new_index := vertices.size()
				vertex_remap[old_index] = new_index
				vertices.append(source_vertices[old_index])
				normals.append(source_normals[old_index])
				colors.append(source_colors[old_index])
				uvs.append(source_uvs[old_index])
				uv2s.append(source_uv2s[old_index])
			indices.append(int(vertex_remap[old_index]))

	if not errors.is_empty():
		return {"mesh": null, "vertices": 0, "base_triangles": 0, "far_triangles": 0, "lod_regions": 0, "fallback_regions": 0, "errors": errors}
	if vertices.is_empty() or indices.is_empty():
		return {"mesh": null, "vertices": 0, "base_triangles": 0, "far_triangles": 0, "lod_regions": 0, "fallback_regions": 0, "errors": PackedStringArray(["Cluster produced no renderable far geometry."])}

	var arrays: Array = []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = vertices
	arrays[Mesh.ARRAY_NORMAL] = normals
	arrays[Mesh.ARRAY_COLOR] = colors
	arrays[Mesh.ARRAY_TEX_UV] = uvs
	arrays[Mesh.ARRAY_TEX_UV2] = uv2s
	arrays[Mesh.ARRAY_INDEX] = indices

	var output_mesh := ArrayMesh.new()
	output_mesh.resource_name = "FarFieldCluster_%03d" % cluster.cluster_id
	output_mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	if output_mesh.get_surface_count() != 1:
		return {"mesh": null, "vertices": 0, "base_triangles": 0, "far_triangles": 0, "lod_regions": 0, "fallback_regions": 0, "errors": PackedStringArray(["ArrayMesh did not create exactly one surface."])}

	return {
		"mesh": output_mesh,
		"vertices": vertices.size(),
		"base_triangles": base_triangles,
		"far_triangles": far_triangles,
		"lod_regions": lod_regions,
		"fallback_regions": fallback_regions,
		"errors": errors,
	}
