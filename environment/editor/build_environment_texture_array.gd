@tool
extends EditorScript

## Packs all albedo textures used by the current SpeciesLibrary into one
## Texture2DArray. Images are kept at their original pixel density, capped at
## MAX_TEXTURE_SIDE, and padded to one common canvas without stretching.
## The saved UV transforms remap each model's original 0..1 UVs into its layer.

const DATABASE_PATH := "res://environment/data/placement_database.tres"
const OUTPUT_PATH := "res://environment/data/vegetation_texture_array_data.res"
const MAX_TEXTURE_SIDE := 512


func _run() -> void:
	var database := ResourceLoader.load(DATABASE_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentPlacementDatabase
	if database == null:
		push_error("[SW Environment Texture Array] Could not load placement database: %s." % DATABASE_PATH)
		return

	var database_errors := database.validate()
	if not database_errors.is_empty():
		for error_text in database_errors:
			push_error("[SW Environment Texture Array] Database: " + error_text)
		return

	var collection := _collect_texture_paths(database)
	var collection_errors: PackedStringArray = collection["errors"]
	if not collection_errors.is_empty():
		for error_text in collection_errors:
			push_error("[SW Environment Texture Array] " + error_text)
		return

	var texture_paths: PackedStringArray = collection["paths"]
	var source_images: Dictionary = {}
	var canvas_size := Vector2i.ONE

	for texture_path in texture_paths:
		var absolute_path := ProjectSettings.globalize_path(texture_path)
		var image := Image.load_from_file(absolute_path)
		if image == null or image.is_empty():
			push_error("[SW Environment Texture Array] Failed to load source image: %s." % texture_path)
			return

		image.convert(Image.FORMAT_RGBA8)
		var largest_side := maxi(image.get_width(), image.get_height())
		var scale_factor := minf(1.0, float(MAX_TEXTURE_SIDE) / float(maxi(largest_side, 1)))
		if scale_factor < 1.0:
			var resized_width := maxi(1, roundi(float(image.get_width()) * scale_factor))
			var resized_height := maxi(1, roundi(float(image.get_height()) * scale_factor))
			image.resize(resized_width, resized_height, Image.INTERPOLATE_NEAREST)

		source_images[texture_path] = image
		canvas_size.x = maxi(canvas_size.x, image.get_width())
		canvas_size.y = maxi(canvas_size.y, image.get_height())

	var images: Array[Image] = []
	var white_image := Image.create(canvas_size.x, canvas_size.y, false, Image.FORMAT_RGBA8)
	white_image.fill(Color.WHITE)
	images.append(white_image)

	var texture_data := SWEnvironmentTextureArrayData.new()
	texture_data.source_paths.append(SWEnvironmentTextureArrayData.WHITE_LAYER_KEY)
	texture_data.uv_scales.append(Vector2.ONE)
	texture_data.uv_offsets.append(Vector2.ZERO)

	for texture_path in texture_paths:
		var source_image := source_images[texture_path] as Image
		var source_size := source_image.get_size()
		var layer_image := Image.create(canvas_size.x, canvas_size.y, false, Image.FORMAT_RGBA8)
		layer_image.fill(Color(1.0, 1.0, 1.0, 0.0))

		var destination := Vector2i(
			int((canvas_size.x - source_size.x) / 2),
			int((canvas_size.y - source_size.y) / 2)
		)
		layer_image.blit_rect(source_image, Rect2i(Vector2i.ZERO, source_size), destination)
		images.append(layer_image)

		texture_data.source_paths.append(texture_path)
		texture_data.uv_scales.append(Vector2(
			float(maxi(source_size.x - 1, 0)) / float(canvas_size.x),
			float(maxi(source_size.y - 1, 0)) / float(canvas_size.y)
		))
		texture_data.uv_offsets.append(Vector2(
			(float(destination.x) + 0.5) / float(canvas_size.x),
			(float(destination.y) + 0.5) / float(canvas_size.y)
		))

	var texture_array := Texture2DArray.new()
	var create_error := texture_array.create_from_images(images)
	if create_error != OK:
		push_error("[SW Environment Texture Array] Texture2DArray creation failed. Error code: %d." % create_error)
		return

	texture_data.texture_array = texture_array
	var texture_errors := texture_data.validate()
	if not texture_errors.is_empty():
		for error_text in texture_errors:
			push_error("[SW Environment Texture Array] Validation: " + error_text)
		return

	var save_error := ResourceSaver.save(texture_data, OUTPUT_PATH)
	if save_error != OK:
		push_error("[SW Environment Texture Array] Failed to save %s. Error code: %d." % [OUTPUT_PATH, save_error])
		return

	var reloaded := ResourceLoader.load(OUTPUT_PATH, "", ResourceLoader.CACHE_MODE_REPLACE) as SWEnvironmentTextureArrayData
	if reloaded == null:
		push_error("[SW Environment Texture Array] Resource was saved but could not be reloaded.")
		return
	var reload_errors := reloaded.validate()
	if not reload_errors.is_empty():
		for error_text in reload_errors:
			push_error("[SW Environment Texture Array] Reload validation: " + error_text)
		return

	EditorInterface.get_resource_filesystem().scan()
	print("[SW Environment Texture Array] Build completed.")
	print("[SW Environment Texture Array] Unique source textures: %d | Array layers: %d." % [texture_paths.size(), reloaded.source_paths.size()])
	print("[SW Environment Texture Array] Layer size: %d x %d | Filter: nearest | Mipmaps: disabled." % [canvas_size.x, canvas_size.y])
	print("[SW Environment Texture Array] UV remapping saved for every source texture.")
	print("[SW Environment Texture Array] Saved and verified: %s" % OUTPUT_PATH)


func _collect_texture_paths(database: SWEnvironmentPlacementDatabase) -> Dictionary:
	var unique_paths: Dictionary = {}
	var errors := PackedStringArray()
	var library := database.species_library
	if library == null:
		errors.append("Placement database has no SpeciesLibrary.")
		return {"paths": PackedStringArray(), "errors": errors}

	for definition in library.definitions:
		if definition == null or definition.near_mesh == null:
			continue
		var mesh := definition.near_mesh
		for surface_index in mesh.get_surface_count():
			var material := mesh.surface_get_material(surface_index)
			if material == null:
				continue
			if not (material is BaseMaterial3D):
				errors.append("Species '%s', surface %d uses a non-BaseMaterial3D material. Texture-array baking cannot preserve that custom shader." % [String(definition.key), surface_index])
				continue

			var base_material := material as BaseMaterial3D
			var albedo_texture := base_material.albedo_texture
			if albedo_texture == null:
				continue
			var texture_path := albedo_texture.resource_path
			if texture_path.is_empty():
				errors.append("Species '%s', surface %d uses an albedo texture without a stable resource path." % [String(definition.key), surface_index])
				continue
			unique_paths[texture_path] = true

	var paths := PackedStringArray()
	var sorted_paths: Array = unique_paths.keys()
	sorted_paths.sort()
	for texture_path in sorted_paths:
		paths.append(String(texture_path))
	return {"paths": paths, "errors": errors}
