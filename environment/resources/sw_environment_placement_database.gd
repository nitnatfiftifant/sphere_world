@tool
extends Resource
class_name SWEnvironmentPlacementDatabase

## Compact authoritative placement storage.
## Each placement uses 12 floats in the same row-major basis/origin layout as
## MultiMesh.TRANSFORM_3D buffers. Transforms are stored in world space.

const TRANSFORM_STRIDE: int = 12

@export var schema_version: int = 1
@export var source_scene_path: String = ""
@export var transforms_are_world_space: bool = true
@export var species_library: SWEnvironmentSpeciesLibrary

@export_storage var transforms: PackedFloat32Array = PackedFloat32Array()
@export_storage var species_ids: PackedInt32Array = PackedInt32Array()
@export_storage var stable_ids: PackedInt64Array = PackedInt64Array()
## Empty until the separate spatial-partition stage assigns regional IDs.
@export_storage var region_ids: PackedInt32Array = PackedInt32Array()
## Empty until per-placement overrides are needed.
@export_storage var placement_flags: PackedInt32Array = PackedInt32Array()


func get_instance_count() -> int:
	return species_ids.size()


func append_placement(species_id: int, stable_id: int, placement_transform: Transform3D) -> void:
	var basis := placement_transform.basis
	var origin := placement_transform.origin

	# Row-major 3x4 layout, matching the MultiMesh buffer format.
	transforms.append(basis.x.x)
	transforms.append(basis.y.x)
	transforms.append(basis.z.x)
	transforms.append(origin.x)

	transforms.append(basis.x.y)
	transforms.append(basis.y.y)
	transforms.append(basis.z.y)
	transforms.append(origin.y)

	transforms.append(basis.x.z)
	transforms.append(basis.y.z)
	transforms.append(basis.z.z)
	transforms.append(origin.z)

	species_ids.append(species_id)
	stable_ids.append(stable_id)


func get_instance_transform(instance_index: int) -> Transform3D:
	if instance_index < 0 or instance_index >= get_instance_count():
		push_error("Placement index %d is out of range." % instance_index)
		return Transform3D.IDENTITY

	var offset := instance_index * TRANSFORM_STRIDE
	var basis := Basis(
		Vector3(transforms[offset + 0], transforms[offset + 4], transforms[offset + 8]),
		Vector3(transforms[offset + 1], transforms[offset + 5], transforms[offset + 9]),
		Vector3(transforms[offset + 2], transforms[offset + 6], transforms[offset + 10])
	)
	var origin := Vector3(
		transforms[offset + 3],
		transforms[offset + 7],
		transforms[offset + 11]
	)
	return Transform3D(basis, origin)


func validate() -> PackedStringArray:
	var errors := PackedStringArray()
	var count := get_instance_count()

	if schema_version != 1:
		errors.append("Unsupported placement database schema version: %d." % schema_version)
	if count <= 0:
		errors.append("Placement database contains no instances.")
	if transforms.size() != count * TRANSFORM_STRIDE:
		errors.append("Transform data size mismatch: expected %d floats, found %d." % [count * TRANSFORM_STRIDE, transforms.size()])
	if stable_ids.size() != count:
		errors.append("Stable ID count mismatch: expected %d, found %d." % [count, stable_ids.size()])
	if not region_ids.is_empty() and region_ids.size() != count:
		errors.append("Region ID count mismatch: expected %d, found %d." % [count, region_ids.size()])
	if not placement_flags.is_empty() and placement_flags.size() != count:
		errors.append("Placement flag count mismatch: expected %d, found %d." % [count, placement_flags.size()])
	if species_library == null:
		errors.append("Placement database has no species library.")
		return errors

	for library_error in species_library.validate():
		errors.append(library_error)

	var seen_stable_ids: Dictionary = {}
	for instance_index in count:
		var species_id := species_ids[instance_index]
		if species_library.get_species_by_id(species_id) == null:
			errors.append("Unknown species_id %d at placement %d." % [species_id, instance_index])

		var stable_id := stable_ids[instance_index]
		if seen_stable_ids.has(stable_id):
			errors.append("Duplicate stable_id %d." % stable_id)
		else:
			seen_stable_ids[stable_id] = true

	if errors.is_empty():
		for value in transforms:
			if not is_finite(value):
				errors.append("Transform buffer contains a non-finite value.")
				break

	return errors
