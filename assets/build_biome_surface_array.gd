@tool
extends EditorScript

# Build the 64-layer Texture2DArray expected by sphere_terrain.gdshader.
# Required source layout:
#   res://assets/biome_textures/00/00.png ... 00/07.png  (Biome 0, surfaces 0..7)
#   res://assets/biome_textures/01/00.png ... 01/07.png  (Biome 1, surfaces 0..7)
#   ...
#   res://assets/biome_textures/07/00.png ... 07/07.png  (Biome 7, surfaces 0..7)
#
# Layer index = biome_id * 8 + surface_id.
# All 64 images must have identical dimensions. This script normalizes them to
# RGBA8 and builds mipmaps so all layers have matching format and mip levels.

const INPUT_ROOT := "res://assets/biome_textures"
const OUTPUT_PATH := "res://assets/sphere_terrain/biome_surface_array.res"
const BIOME_COUNT := 8
const SURFACE_COUNT := 8

func _run() -> void:
	var images: Array[Image] = []
	var expected_size := Vector2i.ZERO

	for biome_id in range(BIOME_COUNT):
		for surface_id in range(SURFACE_COUNT):
			var path := "%s/%02d/%02d.png" % [INPUT_ROOT, biome_id, surface_id]
			var texture := ResourceLoader.load(path) as Texture2D
			if texture == null:
				push_error("Missing biome surface texture: " + path)
				return

			var image := texture.get_image()
			if image == null or image.is_empty():
				push_error("Could not read image: " + path)
				return

			if images.is_empty():
				expected_size = Vector2i(image.get_width(), image.get_height())
			elif Vector2i(image.get_width(), image.get_height()) != expected_size:
				push_error("Texture dimensions differ at: " + path + ". Expected %s." % expected_size)
				return

			image.convert(Image.FORMAT_RGBA8)
			if image.has_mipmaps():
				image.clear_mipmaps()
			var mip_error := image.generate_mipmaps()
			if mip_error != OK:
				push_error("Could not generate mipmaps for: " + path)
				return
			images.append(image)

	var array_texture := Texture2DArray.new()
	var create_error := array_texture.create_from_images(images)
	if create_error != OK:
		push_error("Texture2DArray creation failed: %s" % create_error)
		return

	var save_error := ResourceSaver.save(array_texture, OUTPUT_PATH, ResourceSaver.FLAG_COMPRESS)
	if save_error != OK:
		push_error("Could not save Texture2DArray: %s" % save_error)
		return

	print("SphereWorld biome texture array saved: %s (%d layers, %s per layer)" % [
		OUTPUT_PATH,
		images.size(),
		expected_size
	])
