@tool
extends EditorScript

## Adds Godot's built-in screen-space mesh LODs to the already baked regional
## ArrayMeshes. The source placement database, spatial index, species library,
## texture array and collision data are not modified.

const REGION_LIBRARY_PATH := "res://environment/data/region_mesh_library.res"
const REPORT_PATH := "res://environment/data/region_mesh_lod_report.txt"

## ImporterMesh uses meshoptimizer internally. These settings are conservative
## for foliage cards and low-poly trees; the result must still be inspected.
const NORMAL_MERGE_ANGLE := 25.0
const NORMAL_SPLIT_ANGLE := 60.0


func _run() -> void:
	var library := ResourceLoader.load(
		REGION_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentRegionMeshLibrary

	if library == null:
		push_error("[SW Environment LOD] Could not load region mesh library: %s." % REGION_LIBRARY_PATH)
		return

	var library_errors := library.validate()
	if not library_errors.is_empty():
		for error_text in library_errors:
			push_error("[SW Environment LOD] Library: " + error_text)
		return

	var processed_meshes: Array[ArrayMesh] = []
	var expected_lod_counts := PackedInt32Array()
	var expected_vertex_counts := PackedInt32Array()
	var expected_base_index_counts := PackedInt32Array()
	var region_report := PackedStringArray()
	var lod_triangle_totals: Array[int] = []
	var lod_base_triangle_totals: Array[int] = []
	var lod_screen_size_sums: Array[float] = []
	var lod_region_counts: Array[int] = []

	var total_base_triangles := 0
	var total_vertices := 0
	var regions_with_lods := 0
	var newly_generated_regions := 0
	var reused_existing_regions := 0

	region_report.append("SphereWorld regional mesh LOD report")
	region_report.append("Generator: ImporterMesh / meshoptimizer")
	region_report.append("Normal merge angle: %.2f degrees" % NORMAL_MERGE_ANGLE)
	region_report.append("Normal split angle: %.2f degrees" % NORMAL_SPLIT_ANGLE)
	region_report.append("")

	for mesh_index in library.region_meshes.size():
		var source_mesh: ArrayMesh = library.region_meshes[mesh_index]
		if source_mesh == null or source_mesh.get_surface_count() != 1:
			push_error("[SW Environment LOD] Region mesh at index %d is null or does not have exactly one surface." % mesh_index)
			return

		var source_vertex_count := source_mesh.surface_get_array_len(0)
		var source_index_count := source_mesh.surface_get_array_index_len(0)
		if source_vertex_count <= 0 or source_index_count <= 0 or source_index_count % 3 != 0:
			push_error("[SW Environment LOD] Region mesh at index %d has invalid base geometry." % mesh_index)
			return

		var importer_mesh := ImporterMesh.from_mesh(source_mesh)
		if importer_mesh == null or importer_mesh.get_surface_count() != 1:
			push_error("[SW Environment LOD] Could not convert region mesh at index %d to ImporterMesh." % mesh_index)
			return

		var existing_lod_count := importer_mesh.get_surface_lod_count(0)
		if existing_lod_count <= 0:
			importer_mesh.generate_lods(NORMAL_MERGE_ANGLE, NORMAL_SPLIT_ANGLE, [])

		var lod_count := importer_mesh.get_surface_lod_count(0)
		var output_mesh := importer_mesh.get_mesh()
		if output_mesh == null or output_mesh.get_surface_count() != 1:
			push_error("[SW Environment LOD] Failed to create an ArrayMesh for region index %d." % mesh_index)
			return

		if output_mesh.surface_get_array_len(0) != source_vertex_count:
			push_error("[SW Environment LOD] Base vertex count changed in region index %d." % mesh_index)
			return
		if output_mesh.surface_get_array_index_len(0) != source_index_count:
			push_error("[SW Environment LOD] Base index count changed in region index %d." % mesh_index)
			return

		var region_id := int(library.region_ids[mesh_index])
		var line := "Region %03d | vertices %d | base triangles %d | LOD levels %d" % [
			region_id,
			source_vertex_count,
			source_index_count / 3,
			lod_count,
		]

		if existing_lod_count > 0:
			reused_existing_regions += 1
		elif lod_count > 0:
			newly_generated_regions += 1

		if lod_count > 0:
			regions_with_lods += 1

		for lod_index in lod_count:
			var lod_indices := importer_mesh.get_surface_lod_indices(0, lod_index)
			if lod_indices.is_empty() or lod_indices.size() % 3 != 0:
				push_error("[SW Environment LOD] Region %d has an invalid LOD %d index buffer." % [region_id, lod_index])
				return
			if lod_indices.size() > source_index_count:
				push_error("[SW Environment LOD] Region %d LOD %d is larger than its base index buffer." % [region_id, lod_index])
				return

			var invalid_index := false
			for vertex_index in lod_indices:
				if vertex_index < 0 or vertex_index >= source_vertex_count:
					invalid_index = true
					break
			if invalid_index:
				push_error("[SW Environment LOD] Region %d LOD %d references an invalid vertex." % [region_id, lod_index])
				return

			while lod_triangle_totals.size() <= lod_index:
				lod_triangle_totals.append(0)
				lod_base_triangle_totals.append(0)
				lod_screen_size_sums.append(0.0)
				lod_region_counts.append(0)

			var lod_triangles := int(lod_indices.size() / 3)
			var screen_size := importer_mesh.get_surface_lod_size(0, lod_index)
			lod_triangle_totals[lod_index] += lod_triangles
			lod_base_triangle_totals[lod_index] += int(source_index_count / 3)
			lod_screen_size_sums[lod_index] += screen_size
			lod_region_counts[lod_index] += 1
			line += " | LOD%d %d tris @ screen %.4f" % [lod_index + 1, lod_triangles, screen_size]

		processed_meshes.append(output_mesh)
		expected_lod_counts.append(lod_count)
		expected_vertex_counts.append(source_vertex_count)
		expected_base_index_counts.append(source_index_count)
		total_vertices += source_vertex_count
		total_base_triangles += int(source_index_count / 3)
		region_report.append(line)

	if regions_with_lods <= 0:
		push_error("[SW Environment LOD] No regional LODs were generated. The source library was not modified.")
		return
	if processed_meshes.size() != library.region_meshes.size():
		push_error("[SW Environment LOD] Processed mesh count does not match the source library.")
		return

	library.region_meshes = processed_meshes
	var save_error := ResourceSaver.save(library, REGION_LIBRARY_PATH)
	if save_error != OK:
		push_error("[SW Environment LOD] Failed to save %s. Error code: %d." % [REGION_LIBRARY_PATH, save_error])
		return

	var reloaded := ResourceLoader.load(
		REGION_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentRegionMeshLibrary
	if reloaded == null:
		push_error("[SW Environment LOD] LOD library was saved but could not be reloaded.")
		return

	var reload_errors := reloaded.validate()
	if not reload_errors.is_empty():
		for error_text in reload_errors:
			push_error("[SW Environment LOD] Reload validation: " + error_text)
		return

	if reloaded.region_meshes.size() != expected_lod_counts.size():
		push_error("[SW Environment LOD] Region count changed after save/reload.")
		return

	var verified_lod_regions := 0
	var verified_vertices := 0
	var verified_base_triangles := 0
	for mesh_index in reloaded.region_meshes.size():
		var mesh: ArrayMesh = reloaded.region_meshes[mesh_index]
		if mesh == null or mesh.get_surface_count() != 1:
			push_error("[SW Environment LOD] Invalid mesh after reload at region index %d." % mesh_index)
			return
		if mesh.surface_get_array_len(0) != expected_vertex_counts[mesh_index]:
			push_error("[SW Environment LOD] Vertex count changed after reload at region index %d." % mesh_index)
			return
		if mesh.surface_get_array_index_len(0) != expected_base_index_counts[mesh_index]:
			push_error("[SW Environment LOD] Base index count changed after reload at region index %d." % mesh_index)
			return

		var reloaded_importer := ImporterMesh.from_mesh(mesh)
		if reloaded_importer == null or reloaded_importer.get_surface_count() != 1:
			push_error("[SW Environment LOD] Could not inspect reloaded LOD data at region index %d." % mesh_index)
			return
		var reloaded_lod_count := reloaded_importer.get_surface_lod_count(0)
		if reloaded_lod_count != expected_lod_counts[mesh_index]:
			push_error("[SW Environment LOD] LOD count changed after reload at region index %d: %d -> %d." % [mesh_index, expected_lod_counts[mesh_index], reloaded_lod_count])
			return
		if reloaded_lod_count > 0:
			verified_lod_regions += 1

		verified_vertices += mesh.surface_get_array_len(0)
		verified_base_triangles += int(mesh.surface_get_array_index_len(0) / 3)

	if verified_vertices != total_vertices or verified_base_triangles != total_base_triangles:
		push_error("[SW Environment LOD] Base geometry totals changed after save/reload.")
		return
	if verified_lod_regions != regions_with_lods:
		push_error("[SW Environment LOD] LOD region count changed after save/reload.")
		return

	region_report.append("")
	region_report.append("Summary:")
	region_report.append("Regions: %d" % reloaded.region_meshes.size())
	region_report.append("Regions with LOD: %d" % verified_lod_regions)
	region_report.append("Newly generated regions: %d" % newly_generated_regions)
	region_report.append("Regions reusing existing LOD: %d" % reused_existing_regions)
	region_report.append("Base vertices: %d" % verified_vertices)
	region_report.append("Base triangles: %d" % verified_base_triangles)
	for lod_index in lod_triangle_totals.size():
		var region_count := lod_region_counts[lod_index]
		var average_screen_size := lod_screen_size_sums[lod_index] / float(maxi(region_count, 1))
		var reduction := 1.0 - (float(lod_triangle_totals[lod_index]) / float(maxi(lod_base_triangle_totals[lod_index], 1)))
		region_report.append(
			"LOD %d: %d triangles across %d regions | average screen ratio %.4f | aggregate triangle reduction %.1f%%" % [
				lod_index + 1,
				lod_triangle_totals[lod_index],
				region_count,
				average_screen_size,
				reduction * 100.0,
			]
		)
	region_report.append("Validation: passed after save/reload")

	var report_file := FileAccess.open(REPORT_PATH, FileAccess.WRITE)
	if report_file == null:
		push_warning("[SW Environment LOD] LOD library saved, but report file could not be written.")
	else:
		report_file.store_string("\n".join(region_report) + "\n")
		report_file.close()

	EditorInterface.get_resource_filesystem().scan()
	print("[SW Environment LOD] Build completed.")
	print("[SW Environment LOD] Regions: %d | Regions with LOD: %d." % [reloaded.region_meshes.size(), verified_lod_regions])
	print("[SW Environment LOD] Base vertices: %d | Base triangles: %d." % [verified_vertices, verified_base_triangles])
	for lod_index in lod_triangle_totals.size():
		var region_count := lod_region_counts[lod_index]
		var average_screen_size := lod_screen_size_sums[lod_index] / float(maxi(region_count, 1))
		print("[SW Environment LOD] LOD %d: %d triangles across %d regions | average screen ratio %.4f." % [lod_index + 1, lod_triangle_totals[lod_index], region_count, average_screen_size])
	print("[SW Environment LOD] Saved and verified: %s" % REGION_LIBRARY_PATH)
