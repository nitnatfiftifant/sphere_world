@tool
extends EditorScript

## Creates a collision preview by duplicating the already verified renderer
## preview. The original level and renderer preview remain untouched.

const SOURCE_PREVIEW := "res://environment/tests/environment_renderer_preview.tscn"
const OUTPUT_PREVIEW := "res://environment/tests/environment_collision_preview.tscn"
const COLLISION_SCRIPT := "res://environment/runtime/sw_environment_collision_manager.gd"
const DATABASE_PATH := "res://environment/data/placement_database.tres"
const SPECIES_LIBRARY_PATH := "res://environment/data/species_library.tres"
const SPATIAL_INDEX_PATH := "res://environment/data/spatial_index.tres"


func _run() -> void:
	var source_scene := ResourceLoader.load(SOURCE_PREVIEW) as PackedScene
	if source_scene == null:
		push_error("[SW Environment Collision] Renderer preview is missing. Create and test environment_renderer_preview.tscn first.")
		return
	var database := ResourceLoader.load(
		DATABASE_PATH, "", ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentPlacementDatabase
	var species_library := ResourceLoader.load(
		SPECIES_LIBRARY_PATH, "", ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentSpeciesLibrary
	var spatial_index := ResourceLoader.load(SPATIAL_INDEX_PATH) as SWEnvironmentSpatialIndex
	var collision_script := ResourceLoader.load(COLLISION_SCRIPT) as Script
	if database == null or species_library == null or spatial_index == null or collision_script == null:
		push_error("[SW Environment Collision] Required database, spatial index or manager script is missing.")
		return
	# Force the collision manager to use the just-rebuilt species definitions,
	# even when the editor still has an older species resource cached.
	database.species_library = species_library
	var errors := database.validate()
	for message in spatial_index.validate(database):
		errors.append(message)
	if not errors.is_empty():
		for message in errors:
			push_error("[SW Environment Collision] Validation: " + message)
		return

	var root := source_scene.instantiate()
	if root == null:
		push_error("[SW Environment Collision] Could not instantiate renderer preview.")
		return
	var meshes_trees_nodes: Array[Node] = []
	_collect_nodes_named(root, "MeshesTrees", meshes_trees_nodes)
	if meshes_trees_nodes.size() != 1:
		root.free()
		push_error("[SW Environment Collision] Expected one MeshesTrees node, found %d." % meshes_trees_nodes.size())
		return
	var meshes_trees := meshes_trees_nodes[0] as Node3D
	if meshes_trees == null:
		root.free()
		push_error("[SW Environment Collision] MeshesTrees is not Node3D.")
		return

	# Disable the legacy player-only capsule pool in this preview copy only.
	var legacy_script = meshes_trees.get_script()
	if legacy_script != null and meshes_trees.get("enable_tree_collisions") != null:
		meshes_trees.set("enable_tree_collisions", false)

	var manager := Node3D.new()
	manager.name = "EnvironmentCollisionManager"
	manager.set_script(collision_script)
	manager.set("placement_database", database)
	manager.set("spatial_index", spatial_index)
	manager.set("anchor_groups", [&"player", &"sw_environment_simulation_anchor"])
	manager.set("activation_radius", 20.0)
	manager.set("deactivation_radius", 25.0)
	manager.set("update_interval", 0.0)
	manager.set("max_shape_extent", 64.0)
	manager.set("clamp_oversized_shapes", false)
	manager.set("log_activated_colliders", true)
	meshes_trees.add_child(manager)
	manager.owner = root

	var output_directory := ProjectSettings.globalize_path("res://environment/tests")
	var directory_error := DirAccess.make_dir_recursive_absolute(output_directory)
	if directory_error != OK:
		root.free()
		push_error("[SW Environment Collision] Could not create preview directory. Error code: %d." % directory_error)
		return
	var packed := PackedScene.new()
	var pack_error := packed.pack(root)
	if pack_error != OK:
		root.free()
		push_error("[SW Environment Collision] Could not pack preview. Error code: %d." % pack_error)
		return
	var save_error := ResourceSaver.save(packed, OUTPUT_PREVIEW)
	root.free()
	if save_error != OK:
		push_error("[SW Environment Collision] Could not save preview. Error code: %d." % save_error)
		return
	EditorInterface.get_resource_filesystem().scan()
	print("[SW Environment Collision] Preview created: %s" % OUTPUT_PREVIEW)
	print("[SW Environment Collision] Shape extent limit: 64.0 m | proportional clamping: disabled.")
	print("[SW Environment Collision] Legacy player-only collision pool disabled in preview copy.")
	print("[SW Environment Collision] level/level.tscn and renderer preview were not modified.")
	print("[SW Environment Collision] Open the collision preview and press F6.")


func _collect_nodes_named(root: Node, wanted_name: String, output: Array[Node]) -> void:
	if String(root.name) == wanted_name:
		output.append(root)
	for child in root.get_children():
		_collect_nodes_named(child, wanted_name, output)
