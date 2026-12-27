@tool
extends Resource
class_name SWEnvironmentTextureArrayData

## Texture2DArray plus the UV remapping required for each source texture.
## Layer index is the matching index in source_paths / uv_scales / uv_offsets.

const WHITE_LAYER_KEY := "__SW_ENVIRONMENT_WHITE__"

@export var texture_array: Texture2DArray
@export var source_paths: PackedStringArray = PackedStringArray()
@export var uv_scales: PackedVector2Array = PackedVector2Array()
@export var uv_offsets: PackedVector2Array = PackedVector2Array()


func validate() -> PackedStringArray:
	var errors := PackedStringArray()
	if texture_array == null:
		errors.append("Texture array resource is missing.")
	if source_paths.is_empty():
		errors.append("Texture array has no source path entries.")
	if uv_scales.size() != source_paths.size():
		errors.append("UV scale count does not match texture layer count.")
	if uv_offsets.size() != source_paths.size():
		errors.append("UV offset count does not match texture layer count.")
	if not source_paths.is_empty() and source_paths[0] != WHITE_LAYER_KEY:
		errors.append("Texture array layer 0 must be the internal white fallback layer.")

	var seen_paths: Dictionary = {}
	for layer_index in source_paths.size():
		var source_path := String(source_paths[layer_index])
		if source_path.is_empty():
			errors.append("Texture layer %d has an empty source path." % layer_index)
		elif seen_paths.has(source_path):
			errors.append("Duplicate source texture path: %s." % source_path)
		else:
			seen_paths[source_path] = true

	if errors.is_empty():
		for layer_index in uv_scales.size():
			var scale := uv_scales[layer_index]
			var offset := uv_offsets[layer_index]
			if scale.x < 0.0 or scale.y < 0.0:
				errors.append("Texture layer %d has an invalid UV scale." % layer_index)
			if not is_finite(scale.x) or not is_finite(scale.y) or not is_finite(offset.x) or not is_finite(offset.y):
				errors.append("Texture layer %d has a non-finite UV transform." % layer_index)
			if errors.size() > 16:
				errors.append("Further texture-array validation errors omitted.")
				break

	return errors


func build_lookup() -> Dictionary:
	var lookup: Dictionary = {}
	var count := mini(source_paths.size(), mini(uv_scales.size(), uv_offsets.size()))
	for layer_index in count:
		lookup[String(source_paths[layer_index])] = {
			"layer": layer_index,
			"uv_scale": uv_scales[layer_index],
			"uv_offset": uv_offsets[layer_index],
		}
	return lookup
