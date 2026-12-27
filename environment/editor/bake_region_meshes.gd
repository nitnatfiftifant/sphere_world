@tool
extends EditorScript

## Bakes one combined ArrayMesh per adaptive spatial region.
## Every source texture is encoded as a Texture2DArray layer index in UV2.y,
## so all species in a region share one material and one draw surface.
## Placement transforms are already world-space and are baked as world-space
## vertices. The runtime renderer is therefore top-level at the world origin.

const DATABASE_PATH := "res://environment/data/placement_database.tres"
const SPATIAL_INDEX_PATH := "res://environment/data/spatial_index.tres"
const TEXTURE_DATA_PATH := "res://environment/data/vegetation_texture_array_data.res"
const OUTPUT_LIBRARY_PATH := "res://environment/data/region_mesh_library.res"
const REPORT_PATH := "res://environment/data/region_mesh_bake_report.txt"


func _run() -> void:
	var database := ResourceLoader.load(DATABASE_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentPlacementDatabase
	var spatial_index := ResourceLoader.load(SPATIAL_INDEX_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentSpatialIndex
	var texture_data := ResourceLoader.load(TEXTURE_DATA_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentTextureArrayData

	if database == null:
		push_error("[SW Environment Bake] Could not load placement database: %s." % DATABASE_PATH)
		return
	if spatial_index == null:
		push_error("[SW Environment Bake] Could not load spatial index: %s. Run build_spatial_index.gd first." % SPATIAL_INDEX_PATH)
		return
	if texture_data == null:
		push_error("[SW Environment Bake] Could not load texture-array data: %s. Run build_environment_texture_array.gd first." % TEXTURE_DATA_PATH)
		return

	var database_errors := database.validate()
	for error_text in database_errors:
		push_error("[SW Environment Bake] Database: " + error_text)
	if not database_errors.is_empty():
		return
	var index_errors := spatial_index.validate(database)
	for error_text in index_errors:
		push_error("[SW Environment Bake] Spatial index: " + error_text)
	if not index_errors.is_empty():
		return
	var texture_errors := texture_data.validate()
	for error_text in texture_errors:
		push_error("[SW Environment Bake] Texture array: " + error_text)
	if not texture_errors.is_empty():
		return
	if not database.transforms_are_world_space:
		push_error("[SW Environment Bake] Placement transforms must be world-space.")
		return

	var texture_lookup := texture_data.build_lookup()
	var surface_cache_result := _build_species_surface_cache(database, texture_lookup)
	var cache_errors: PackedStringArray = surface_cache_result["errors"]
	if not cache_errors.is_empty():
		for error_text in cache_errors:
			push_error("[SW Environment Bake] " + error_text)
		return
	var surface_cache: Dictionary = surface_cache_result["cache"]

	var library := SWEnvironmentRegionMeshLibrary.new()
	library.schema_version = 1
	library.source_database = database
	library.source_spatial_index = spatial_index
	library.texture_array_data = texture_data

	var total_placements := 0
	var total_vertices := 0
	var total_indices := 0
	var maximum_region_vertices := 0
	var report_lines := PackedStringArray()
	report_lines.append("SphereWorld baked regional environment geometry")
	report_lines.append("Source database: %s" % DATABASE_PATH)
	report_lines.append("Source spatial index: %s" % SPATIAL_INDEX_PATH)
	report_lines.append("Texture array: %s" % TEXTURE_DATA_PATH)
	report_lines.append("Texture layers: %d" % texture_data.source_paths.size())
	report_lines.append("")

	for region_index in spatial_index.regions.size():
		var region := spatial_index.regions[region_index]
		var region_mesh_result := _build_region_mesh(database, region, surface_cache)
		var build_errors: PackedStringArray = region_mesh_result["errors"]
		if not build_errors.is_empty():
			for error_text in build_errors:
				push_error("[SW Environment Bake] Region %03d: %s" % [region.region_id, error_text])
			return

		var region_mesh := region_mesh_result["mesh"] as ArrayMesh
		var region_vertex_count := int(region_mesh_result["vertices"])
		var region_index_count := int(region_mesh_result["indices"])
		if region_mesh == null or region_mesh.get_surface_count() != 1:
			push_error("[SW Environment Bake] Region %03d did not produce exactly one mesh surface." % region.region_id)
			return

		library.region_ids.append(region.region_id)
		library.region_meshes.append(region_mesh)
		total_placements += region.placement_indices.size()
		total_vertices += region_vertex_count
		total_indices += region_index_count
		maximum_region_vertices = maxi(maximum_region_vertices, region_vertex_count)
		report_lines.append("Region %03d | placements=%d | vertices=%d | triangles=%d | bounds_diagonal=%.1f m" % [
			region.region_id,
			region.placement_indices.size(),
			region_vertex_count,
			int(region_index_count / 3),
			region.bounds.size.length(),
		])

	if total_placements != database.get_instance_count():
		push_error("[SW Environment Bake] Placement count mismatch: baked %d, database contains %d." % [total_placements, database.get_instance_count()])
		return
	if library.region_meshes.size() != spatial_index.regions.size():
		push_error("[SW Environment Bake] Region mesh count mismatch.")
		return

	var library_errors := library.validate()
	if not library_errors.is_empty():
		for error_text in library_errors:
			push_error("[SW Environment Bake] Library validation: " + error_text)
		return

	var save_error := ResourceSaver.save(library, OUTPUT_LIBRARY_PATH)
	if save_error != OK:
		push_error("[SW Environment Bake] Failed to save %s. Error code: %d." % [OUTPUT_LIBRARY_PATH, save_error])
		return

	var reloaded := ResourceLoader.load(OUTPUT_LIBRARY_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentRegionMeshLibrary
	if reloaded == null:
		push_error("[SW Environment Bake] Region mesh library was saved but could not be reloaded.")
		return
	var reload_errors := reloaded.validate()
	if not reload_errors.is_empty():
		for error_text in reload_errors:
			push_error("[SW Environment Bake] Reload validation: " + error_text)
		return

	var reloaded_vertices := 0
	var reloaded_surfaces := 0
	for mesh in reloaded.region_meshes:
		reloaded_surfaces += mesh.get_surface_count()
		var arrays := mesh.surface_get_arrays(0)
		var vertices_value: Variant = arrays[Mesh.ARRAY_VERTEX]
		if vertices_value is PackedVector3Array:
			reloaded_vertices += (vertices_value as PackedVector3Array).size()
	if reloaded_vertices != total_vertices:
		push_error("[SW Environment Bake] Vertex count changed after save/reload: %d -> %d." % [total_vertices, reloaded_vertices])
		return
	if reloaded_surfaces != reloaded.region_meshes.size():
		push_error("[SW Environment Bake] Expected exactly one surface per region after reload.")
		return

	report_lines.append("")
	report_lines.append("Summary:")
	report_lines.append("Placements: %d" % total_placements)
	report_lines.append("Regions: %d" % reloaded.region_meshes.size())
	report_lines.append("Regional meshes: %d" % reloaded.region_meshes.size())
	report_lines.append("Mesh surfaces: %d" % reloaded_surfaces)
	report_lines.append("Vertices: %d" % reloaded_vertices)
	report_lines.append("Triangles: %d" % int(total_indices / 3))
	report_lines.append("Maximum vertices in one region: %d" % maximum_region_vertices)
	report_lines.append("Validation: passed after save/reload")

	var report_file := FileAccess.open(REPORT_PATH, FileAccess.WRITE)
	if report_file == null:
		push_warning("[SW Environment Bake] Mesh library saved, but report file could not be written.")
	else:
		report_file.store_string("\n".join(report_lines) + "\n")
		report_file.close()

	EditorInterface.get_resource_filesystem().scan()
	print("[SW Environment Bake] Build completed.")
	print("[SW Environment Bake] Placements: %d | Regions: %d." % [total_placements, reloaded.region_meshes.size()])
	print("[SW Environment Bake] Regional meshes: %d | Mesh surfaces: %d." % [reloaded.region_meshes.size(), reloaded_surfaces])
	print("[SW Environment Bake] Vertices: %d | Triangles: %d | Max vertices/region: %d." % [reloaded_vertices, int(total_indices / 3), maximum_region_vertices])
	print("[SW Environment Bake] One shared texture-array material will serve every region.")
	print("[SW Environment Bake] Saved and verified: %s" % OUTPUT_LIBRARY_PATH)


func _build_species_surface_cache(database: SWEnvironmentPlacementDatabase, texture_lookup: Dictionary) -> Dictionary:
	var cache: Dictionary = {}
	var errors := PackedStringArray()
	var library := database.species_library
	if library == null:
		errors.append("Placement database has no SpeciesLibrary.")
		return {"cache": cache, "errors": errors}

	for definition in library.definitions:
		if definition == null or definition.near_mesh == null:
			continue
		var mesh := definition.near_mesh
		var species_surfaces: Array[Dictionary] = []
		var mesh_bounds := mesh.get_aabb()
		var height_range := maxf(mesh_bounds.size.y, 0.001)

		for surface_index in mesh.get_surface_count():
			if mesh.surface_get_primitive_type(surface_index) != Mesh.PRIMITIVE_TRIANGLES:
				errors.append("Species '%s', surface %d is not triangle geometry." % [String(definition.key), surface_index])
				continue
			var source_arrays := mesh.surface_get_arrays(surface_index)
			if source_arrays.is_empty():
				errors.append("Species '%s', surface %d has no mesh arrays." % [String(definition.key), surface_index])
				continue

			var source_vertices_value: Variant = source_arrays[Mesh.ARRAY_VERTEX]
			if not (source_vertices_value is PackedVector3Array):
				errors.append("Species '%s', surface %d has no PackedVector3Array vertices." % [String(definition.key), surface_index])
				continue
			var source_vertices: PackedVector3Array = source_vertices_value
			if source_vertices.is_empty():
				errors.append("Species '%s', surface %d contains no vertices." % [String(definition.key), surface_index])
				continue

			var material := mesh.surface_get_material(surface_index)
			var texture_path := SWEnvironmentTextureArrayData.WHITE_LAYER_KEY
			var alpha_threshold := 0.25
			if material != null:
				if not (material is BaseMaterial3D):
					errors.append("Species '%s', surface %d uses a material that is not BaseMaterial3D." % [String(definition.key), surface_index])
					continue
				var base_material := material as BaseMaterial3D
				if base_material.transparency == BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR:
					alpha_threshold = base_material.alpha_scissor_threshold
				elif base_material.transparency == BaseMaterial3D.TRANSPARENCY_DISABLED:
					alpha_threshold = 0.0
				else:
					errors.append("Species '%s', surface %d uses unsupported transparency mode %d. Only opaque and alpha-scissor materials are supported." % [String(definition.key), surface_index, base_material.transparency])
					continue
				if base_material.albedo_texture != null:
					texture_path = base_material.albedo_texture.resource_path

			if not texture_lookup.has(texture_path):
				errors.append("Species '%s', surface %d texture is missing from Texture2DArray: %s." % [String(definition.key), surface_index, texture_path])
				continue
			var texture_info: Dictionary = texture_lookup[texture_path]

			var source_normals := PackedVector3Array()
			var normals_value: Variant = source_arrays[Mesh.ARRAY_NORMAL]
			if normals_value is PackedVector3Array:
				source_normals = normals_value
			if source_normals.size() != source_vertices.size():
				source_normals.resize(source_vertices.size())
				for vertex_index in source_normals.size():
					source_normals[vertex_index] = Vector3.UP

			var source_uvs := PackedVector2Array()
			var uvs_value: Variant = source_arrays[Mesh.ARRAY_TEX_UV]
			if uvs_value is PackedVector2Array:
				source_uvs = uvs_value
			if source_uvs.size() != source_vertices.size():
				source_uvs.resize(source_vertices.size())
				for vertex_index in source_uvs.size():
					source_uvs[vertex_index] = Vector2.ZERO

			var source_indices := PackedInt32Array()
			var indices_value: Variant = source_arrays[Mesh.ARRAY_INDEX]
			if indices_value is PackedInt32Array:
				source_indices = indices_value
			if source_indices.is_empty():
				if source_vertices.size() % 3 != 0:
					errors.append("Species '%s', surface %d has a non-indexed vertex count that is not divisible by 3." % [String(definition.key), surface_index])
					continue
				for vertex_index in source_vertices.size():
					source_indices.append(vertex_index)
			if source_indices.size() % 3 != 0:
				errors.append("Species '%s', surface %d has an index count that is not divisible by 3." % [String(definition.key), surface_index])
				continue
			var invalid_index := false
			for source_index in source_indices:
				if source_index < 0 or source_index >= source_vertices.size():
					invalid_index = true
					break
			if invalid_index:
				errors.append("Species '%s', surface %d contains an out-of-range index." % [String(definition.key), surface_index])
				continue

			var height_weights := PackedFloat32Array()
			height_weights.resize(source_vertices.size())
			for vertex_index in source_vertices.size():
				height_weights[vertex_index] = clampf((source_vertices[vertex_index].y - mesh_bounds.position.y) / height_range, 0.0, 1.0)

			species_surfaces.append({
				"vertices": source_vertices,
				"normals": source_normals,
				"uvs": source_uvs,
				"indices": source_indices,
				"height_weights": height_weights,
				"texture_layer": int(texture_info["layer"]),
				"uv_scale": texture_info["uv_scale"],
				"uv_offset": texture_info["uv_offset"],
				"alpha_threshold": alpha_threshold,
			})

		if species_surfaces.is_empty():
			errors.append("Species '%s' has no usable triangle surfaces." % String(definition.key))
		else:
			cache[definition.species_id] = species_surfaces

	if not errors.is_empty():
		return {"cache": {}, "errors": errors}
	return {"cache": cache, "errors": errors}


func _build_region_mesh(database: SWEnvironmentPlacementDatabase, region: SWEnvironmentSpatialRegion, surface_cache: Dictionary) -> Dictionary:
	var errors := PackedStringArray()
	var vertices := PackedVector3Array()
	var normals := PackedVector3Array()
	var uvs := PackedVector2Array()
	var uv2s := PackedVector2Array()
	var colors := PackedColorArray()
	var indices := PackedInt32Array()

	for placement_index in region.placement_indices:
		var species_id := int(database.species_ids[placement_index])
		if not surface_cache.has(species_id):
			errors.append("Placement %d refers to species_id %d without cached geometry." % [placement_index, species_id])
			continue

		var placement_transform := database.get_instance_transform(placement_index)
		var determinant := placement_transform.basis.determinant()
		var normal_basis := placement_transform.basis.inverse().transposed() if absf(determinant) > 0.000001 else Basis.IDENTITY
		var species_surfaces: Array = surface_cache[species_id]

		for surface_data_value in species_surfaces:
			var surface_data: Dictionary = surface_data_value
			var source_vertices: PackedVector3Array = surface_data["vertices"]
			var source_normals: PackedVector3Array = surface_data["normals"]
			var source_uvs: PackedVector2Array = surface_data["uvs"]
			var source_indices: PackedInt32Array = surface_data["indices"]
			var height_weights: PackedFloat32Array = surface_data["height_weights"]
			var texture_layer := int(surface_data["texture_layer"])
			var uv_scale: Vector2 = surface_data["uv_scale"]
			var uv_offset: Vector2 = surface_data["uv_offset"]
			var alpha_threshold := float(surface_data["alpha_threshold"])
			var vertex_offset := vertices.size()

			for vertex_index in source_vertices.size():
				vertices.append(placement_transform * source_vertices[vertex_index])
				var transformed_normal := normal_basis * source_normals[vertex_index]
				if transformed_normal.length_squared() > 0.000001:
					transformed_normal = transformed_normal.normalized()
				else:
					transformed_normal = Vector3.UP
				normals.append(transformed_normal)
				uvs.append(source_uvs[vertex_index] * uv_scale + uv_offset)
				uv2s.append(Vector2(height_weights[vertex_index], float(texture_layer)))
				colors.append(Color(1.0, 1.0, 1.0, alpha_threshold))

			for source_index in source_indices:
				indices.append(vertex_offset + source_index)

	if not errors.is_empty():
		return {"mesh": null, "vertices": 0, "indices": 0, "errors": errors}
	if vertices.is_empty() or indices.is_empty():
		return {"mesh": null, "vertices": 0, "indices": 0, "errors": PackedStringArray(["Region has no renderable geometry."])}

	var arrays: Array = []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = vertices
	arrays[Mesh.ARRAY_NORMAL] = normals
	arrays[Mesh.ARRAY_COLOR] = colors
	arrays[Mesh.ARRAY_TEX_UV] = uvs
	arrays[Mesh.ARRAY_TEX_UV2] = uv2s
	arrays[Mesh.ARRAY_INDEX] = indices

	var region_mesh := ArrayMesh.new()
	region_mesh.resource_name = "EnvironmentRegion_%03d" % region.region_id
	region_mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	if region_mesh.get_surface_count() != 1:
		return {"mesh": null, "vertices": 0, "indices": 0, "errors": PackedStringArray(["ArrayMesh did not create exactly one surface."])}

	return {
		"mesh": region_mesh,
		"vertices": vertices.size(),
		"indices": indices.size(),
		"errors": errors,
	}
