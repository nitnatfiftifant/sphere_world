@tool
extends Resource
class_name SWEnvironmentSpeciesLibrary

## Central library of typed static environment object definitions.

@export var definitions: Array[SWEnvironmentSpecies] = []


func get_species_by_id(species_id: int) -> SWEnvironmentSpecies:
	for definition in definitions:
		if definition != null and definition.species_id == species_id:
			return definition
	return null


func get_species_by_key(species_key: StringName) -> SWEnvironmentSpecies:
	for definition in definitions:
		if definition != null and definition.key == species_key:
			return definition
	return null


func validate() -> PackedStringArray:
	var errors := PackedStringArray()
	var seen_ids: Dictionary = {}
	var seen_keys: Dictionary = {}

	if definitions.is_empty():
		errors.append("Species library is empty.")
		return errors

	for definition_index in definitions.size():
		var definition := definitions[definition_index]
		if definition == null:
			errors.append("Species library contains a null entry at index %d." % definition_index)
			continue

		if seen_ids.has(definition.species_id):
			errors.append("Duplicate species_id: %d." % definition.species_id)
		else:
			seen_ids[definition.species_id] = true

		if seen_keys.has(definition.key):
			errors.append("Duplicate species key: '%s'." % String(definition.key))
		else:
			seen_keys[definition.key] = true

		for definition_error in definition.validate_definition():
			errors.append(definition_error)

	return errors
