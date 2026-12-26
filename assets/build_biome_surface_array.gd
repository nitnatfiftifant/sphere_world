@tool
extends EditorScript

## SphereWorld global Surface Texture2DArray builder.
##
## The original folders are retained to avoid moving 64 existing texture files.
## Every PNG is now one global Surface ID layer:
##   Surface ID = folder_index * 8 + texture_index (0..63).
## The output resource keeps its legacy filename/UID so existing GLB references
## do not break. Its contents are no longer interpreted as Biome x Surface.
##
## Run from the Script Editor (File > Run). Never assign this to an imported
## asset's Import > import_script/path field.

const INPUT_ROOT := "res://assets/biome_textures"
const OUTPUT_PATH := "res://assets/sphere_terrain/biome_surface_array.res"
const SURFACE_GROUP_COUNT := 8
const SURFACES_PER_GROUP := 8
const TOTAL_SURFACES := SURFACE_GROUP_COUNT * SURFACES_PER_GROUP
const REQUIRE_SQUARE_IMAGES := true


func _run() -> void:
	print("[SphereWorld] Building global Surface ID Texture2DArray...")
	print("[SphereWorld] Source folders: %s" % INPUT_ROOT)
	print("[SphereWorld] Layer mapping: ID = folder * 8 + texture index")
	print("[SphereWorld] Output (legacy resource path): %s" % OUTPUT_PATH)

	var images: Array[Image] = []
	var expected_size := Vector2i.ZERO
	var missing_paths: PackedStringArray = []

	# Direct disk reads deliberately avoid imported-resource UIDs.
	for group_id in range(SURFACE_GROUP_COUNT):
		for texture_index in range(SURFACES_PER_GROUP):
			var surface_id := group_id * SURFACES_PER_GROUP + texture_index
			var path := "%s/%02d/%02d.png" % [INPUT_ROOT, group_id, texture_index]
			var absolute_path := ProjectSettings.globalize_path(path)

			if not FileAccess.file_exists(absolute_path):
				missing_paths.append("Surface %02d: %s" % [surface_id, path])
				continue

			var image := Image.load_from_file(absolute_path)
			if image == null or image.is_empty():
				push_error("[SphereWorld] Could not read Surface %02d: %s" % [surface_id, path])
				return

			var image_size := Vector2i(image.get_width(), image.get_height())
			if expected_size == Vector2i.ZERO:
				expected_size = image_size
			elif image_size != expected_size:
				push_error(
					"[SphereWorld] Size mismatch at Surface %02d (%s). Expected %s, got %s."
					% [surface_id, path, expected_size, image_size]
				)
				return

			if REQUIRE_SQUARE_IMAGES and image_size.x != image_size.y:
				push_error("[SphereWorld] Surface texture must be square: %s (%s)" % [path, image_size])
				return

			image.convert(Image.FORMAT_RGBA8)
			if image.has_mipmaps():
				image.clear_mipmaps()
			var mip_error: Error = image.generate_mipmaps()
			if mip_error != OK:
				push_error("[SphereWorld] Could not generate mipmaps for Surface %02d: %s" % [surface_id, path])
				return
			images.append(image)

	if not missing_paths.is_empty():
		push_error(
			"[SphereWorld] Missing %d of %d surface textures. First missing files:\n%s"
			% [missing_paths.size(), TOTAL_SURFACES, "\n".join(missing_paths.slice(0, 16))]
		)
		return

	if images.size() != TOTAL_SURFACES:
		push_error("[SphereWorld] Expected %d Surface IDs, loaded %d." % [TOTAL_SURFACES, images.size()])
		return

	var array_texture := Texture2DArray.new()
	var create_error: Error = array_texture.create_from_images(images)
	if create_error != OK:
		push_error("[SphereWorld] Texture2DArray creation failed: %s" % error_string(create_error))
		return

	var output_absolute := ProjectSettings.globalize_path(OUTPUT_PATH)
	var output_directory := output_absolute.get_base_dir()
	var directory_error := DirAccess.make_dir_recursive_absolute(output_directory)
	if directory_error != OK and directory_error != ERR_ALREADY_EXISTS:
		push_error("[SphereWorld] Could not create output directory: %s" % output_directory)
		return

	var save_error: Error = ResourceSaver.save(
		array_texture,
		OUTPUT_PATH,
		ResourceSaver.FLAG_COMPRESS
	)
	if save_error != OK:
		push_error("[SphereWorld] Could not save Surface Texture2DArray: %s" % error_string(save_error))
		return

	print(
		"[SphereWorld] SUCCESS: saved %s (%d global Surface ID layers, %s each)."
		% [OUTPUT_PATH, images.size(), expected_size]
	)
	print("[SphereWorld] The material reads layer = Surface ID directly.")

	var saved_resource := ResourceLoader.load(
		OUTPUT_PATH, "Texture2DArray", ResourceLoader.CACHE_MODE_IGNORE
	)
	if saved_resource != null:
		EditorInterface.edit_resource(saved_resource)
