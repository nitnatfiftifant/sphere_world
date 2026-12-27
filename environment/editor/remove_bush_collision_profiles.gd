@tool
extends EditorScript

## Removes collision from the eight current bush species.
## Creates a byte-for-byte backup before changing species_library.tres.

const SPECIES_LIBRARY_PATH := "res://environment/data/species_library.tres"
const BACKUP_PATH := "res://environment/data/species_library_before_bush_collision_removal.tres"

const BUSH_KEYS: Array[StringName] = [
	&"Bush01", &"Bush02", &"Bush03", &"Bush04",
	&"Bush05", &"Bush06", &"Bush07", &"Bush08",
]


func _run() -> void:
	if FileAccess.file_exists(BACKUP_PATH):
		push_error("[SW Environment Collision] Backup already exists; refusing to overwrite it: %s" % BACKUP_PATH)
		return

	var original_bytes := FileAccess.get_file_as_bytes(SPECIES_LIBRARY_PATH)
	if original_bytes.is_empty():
		push_error("[SW Environment Collision] Could not read species library: %s" % SPECIES_LIBRARY_PATH)
		return

	var backup_file := FileAccess.open(BACKUP_PATH, FileAccess.WRITE)
	if backup_file == null:
		push_error("[SW Environment Collision] Could not create backup: %s" % BACKUP_PATH)
		return
	backup_file.store_buffer(original_bytes)
	backup_file.close()

	var library := ResourceLoader.load(
		SPECIES_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentSpeciesLibrary
	if library == null:
		push_error("[SW Environment Collision] Could not load species library.")
		return

	var found_keys: Dictionary = {}
	var changed_count := 0
	for species in library.definitions:
		if species == null or not BUSH_KEYS.has(species.key):
			continue
		found_keys[species.key] = true

		var was_configured := (
			species.collision_profile != SWEnvironmentSpecies.CollisionProfile.NONE
			or not species.collision_parts.is_empty()
		)
		species.collision_profile = SWEnvironmentSpecies.CollisionProfile.NONE
		species.collision_parts.clear()
		if was_configured:
			changed_count += 1

	for bush_key in BUSH_KEYS:
		if not found_keys.has(bush_key):
			push_error("[SW Environment Collision] Expected species '%s' was not found. No changes were saved." % String(bush_key))
			return

	var errors := library.validate()
	if not errors.is_empty():
		for error_text in errors:
			push_error("[SW Environment Collision] Species library validation: " + error_text)
		return

	var save_error := ResourceSaver.save(library, SPECIES_LIBRARY_PATH)
	if save_error != OK:
		push_error("[SW Environment Collision] Failed to save species library. Error code: %d." % save_error)
		return

	var reloaded := ResourceLoader.load(
		SPECIES_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentSpeciesLibrary
	if reloaded == null:
		push_error("[SW Environment Collision] Library was saved but could not be reloaded.")
		return

	for species in reloaded.definitions:
		if species == null or not BUSH_KEYS.has(species.key):
			continue
		if species.collision_profile != SWEnvironmentSpecies.CollisionProfile.NONE or not species.collision_parts.is_empty():
			push_error("[SW Environment Collision] Verification failed for '%s'." % String(species.key))
			return

	print("[SW Environment Collision] Bush collision removal completed.")
	print("[SW Environment Collision] Bush species: %d | Definitions changed: %d." % [BUSH_KEYS.size(), changed_count])
	print("[SW Environment Collision] All Bush01-Bush08 now use CollisionProfile.NONE with no collision parts.")
	print("[SW Environment Collision] Backup: %s" % BACKUP_PATH)
	print("[SW Environment Collision] Tree collision profiles were not changed.")
