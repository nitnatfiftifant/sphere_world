@tool
extends EditorScript

## SphereWorld Texture2DArray builder.
##
## IMPORTANT:
## Run this as an EditorScript from the Script Editor (File > Run), or
## right-click this .gd file in the FileSystem dock and choose Run.
## Do NOT assign it to an imported asset's Import > import_script/path option.
##
## Expected source layout (8 biomes x 8 surface types):
## res://assets/biome_textures/00/00.png ... 00/07.png
## res://assets/biome_textures/01/00.png ... 01/07.png
## ...
## res://assets/biome_textures/07/00.png ... 07/07.png
##
## Layer index = biome_id * 8 + surface_id.
## All source PNGs must have identical dimensions. Square images are recommended.

const INPUT_ROOT := "res://assets/biome_textures"
const OUTPUT_PATH := "res://assets/sphere_terrain/biome_surface_array.res"
const BIOME_COUNT := 8
const SURFACE_COUNT := 8
const REQUIRE_SQUARE_IMAGES := true

func _run() -> void:
	print("[SphereWorld] Building biome Texture2DArray...")
	print("[SphereWorld] Source: %s" % INPUT_ROOT)
	print("[SphereWorld] Output: %s" % OUTPUT_PATH)

	var images: Array[Image] = []
	var expected_size := Vector2i.ZERO
	var missing_paths: PackedStringArray = []

	# Read source PNG files directly. This deliberately bypasses ResourceLoader
	# and imported-resource UIDs, so a missing/stale UID cannot block generation.
	for biome_id in range(BIOME_COUNT):
		for surface_id in range(SURFACE_COUNT):
			var path := "%s/%02d/%02d.png" % [INPUT_ROOT, biome_id, surface_id]
			var absolute_path := ProjectSettings.globalize_path(path)

			if not FileAccess.file_exists(absolute_path):
				missing_paths.append(path)
				continue

			var image := Image.load_from_file(absolute_path)
			if image == null or image.is_empty():
				push_error("[SphereWorld] Could not read PNG: %s" % path)
				return

			var image_size := Vector2i(image.get_width(), image.get_height())
			if images.is_empty() and missing_paths.is_empty():
				expected_size = image_size
			elif expected_size == Vector2i.ZERO:
				expected_size = image_size
			elif image_size != expected_size:
				push_error(
					"[SphereWorld] Image size mismatch at %s. Expected %s, got %s."
					% [path, expected_size, image_size]
				)
				return

			if REQUIRE_SQUARE_IMAGES and image_size.x != image_size.y:
				push_error("[SphereWorld] Texture must be square: %s (%s)" % [path, image_size])
				return

			image.convert(Image.FORMAT_RGBA8)
			if image.has_mipmaps():
				image.clear_mipmaps()
			var mip_error: Error = image.generate_mipmaps()
			if mip_error != OK:
				push_error("[SphereWorld] Could not generate mipmaps for: %s" % path)
				return

			images.append(image)

	if not missing_paths.is_empty():
		push_error(
			"[SphereWorld] Missing %d of 64 source textures. First missing files:\n%s"
			% [missing_paths.size(), "\n".join(missing_paths.slice(0, 16))]
		)
		return

	if images.size() != BIOME_COUNT * SURFACE_COUNT:
		push_error("[SphereWorld] Expected 64 images, loaded %d." % images.size())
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
		push_error("[SphereWorld] Could not save Texture2DArray: %s" % error_string(save_error))
		return

	print(
		"[SphereWorld] SUCCESS: saved %s (%d layers, %s per layer)."
		% [OUTPUT_PATH, images.size(), expected_size]
	)
	print("[SphereWorld] Next: assign this resource to biome_surface_array and enable use_biome_surface_array.")

	# Open the generated resource in the Inspector for convenient inspection.
	var saved_resource := ResourceLoader.load(OUTPUT_PATH, "Texture2DArray", ResourceLoader.CACHE_MODE_IGNORE)
	if saved_resource != null:
		EditorInterface.edit_resource(saved_resource)
