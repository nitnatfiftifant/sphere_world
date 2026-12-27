@tool
extends EditorScript

## One-time repair for the existing Stage 1 species library.
## The original migration marked tree trunk capsules as fixed-size, but the
## visual MultiMesh placements carry a uniform ~3x instance scale. Apply that
## same placement scale to trunk capsules so their physics dimensions track
## the visible model. Bush/other profile settings are left unchanged.

const SPECIES_LIBRARY_PATH := "res://environment/data/species_library.tres"


func _run() -> void:
	var library := ResourceLoader.load(
		SPECIES_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentSpeciesLibrary
	if library == null:
		push_error("[SW Environment] Could not load species library: %s." % SPECIES_LIBRARY_PATH)
		return

	var changed_species := 0
	var changed_parts := 0
	for species in library.definitions:
		if species == null:
			continue
		if species.collision_profile != SWEnvironmentSpecies.CollisionProfile.TRUNK_CAPSULE:
			continue
		var species_changed := false
		for part in species.collision_parts:
			if part == null:
				continue
			if not part.inherits_instance_scale:
				part.inherits_instance_scale = true
				changed_parts += 1
				species_changed = true
		if species_changed:
			changed_species += 1

	var errors := library.validate()
	if not errors.is_empty():
		for error_text in errors:
			push_error("[SW Environment] Species library validation: " + error_text)
		return

	var save_error := ResourceSaver.save(library, SPECIES_LIBRARY_PATH)
	if save_error != OK:
		push_error("[SW Environment] Failed to save species library. Error code: %d." % save_error)
		return

	var reloaded := ResourceLoader.load(
		SPECIES_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentSpeciesLibrary
	if reloaded == null:
		push_error("[SW Environment] Library was saved but could not be reloaded.")
		return
	for species in reloaded.definitions:
		if species == null or species.collision_profile != SWEnvironmentSpecies.CollisionProfile.TRUNK_CAPSULE:
			continue
		for part in species.collision_parts:
			if part != null and not part.inherits_instance_scale:
				push_error("[SW Environment] Scale flag verification failed for species '%s'." % String(species.key))
				return

	print("[SW Environment] Collision instance-scale repair completed.")
	print("[SW Environment] Updated tree species: %d | collision parts: %d." % [changed_species, changed_parts])
	print("[SW Environment] Trunk capsules now inherit the visual MultiMesh instance scale.")
	print("[SW Environment] Bush and other species definitions were not changed.")
