@tool
extends EditorScript

## Creates a separate preview by cloning the tested collision preview and adding
## the far-field selector below DatabaseRenderer. The main level is untouched.

const SOURCE_SCENE_PATH := "res://environment/tests/environment_collision_preview.tscn"
const OUTPUT_SCENE_PATH := "res://environment/tests/environment_far_field_preview.tscn"
const FAR_RENDERER_SCRIPT_PATH := "res://environment/runtime/sw_environment_far_field_renderer.gd"
const FAR_MESH_LIBRARY_PATH := "res://environment/data/far_field_mesh_library.res"


func _run() -> void:
	var source_scene := ResourceLoader.load(
		SOURCE_SCENE_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as PackedScene
	if source_scene == null:
		push_error("[SW Far Field Preview] Could not load %s." % SOURCE_SCENE_PATH)
		return

	var far_library := ResourceLoader.load(
		FAR_MESH_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentFarFieldMeshLibrary
	if far_library == null:
		push_error("[SW Far Field Preview] Could not load %s. Complete Stage 8 first." % FAR_MESH_LIBRARY_PATH)
		return
	var library_errors := far_library.validate()
	if not library_errors.is_empty():
		for message in library_errors:
			push_error("[SW Far Field Preview] Far mesh library: " + message)
		return

	var far_renderer_script := ResourceLoader.load(FAR_RENDERER_SCRIPT_PATH) as Script
	if far_renderer_script == null:
		push_error("[SW Far Field Preview] Could not load %s." % FAR_RENDERER_SCRIPT_PATH)
		return

	var preview_root := source_scene.instantiate()
	var renderer_node := preview_root.find_child("DatabaseRenderer", true, false)
	if renderer_node == null or not (renderer_node is Node3D):
		preview_root.free()
		push_error("[SW Far Field Preview] DatabaseRenderer was not found in the collision preview scene.")
		return

	if renderer_node.get_node_or_null("FarFieldRenderer") != null:
		renderer_node.get_node("FarFieldRenderer").free()

	var far_renderer := Node.new()
	far_renderer.name = "FarFieldRenderer"
	far_renderer.set_script(far_renderer_script)
	far_renderer.set("near_renderer_path", NodePath(".."))
	renderer_node.add_child(far_renderer)
	far_renderer.owner = preview_root

	var packed := PackedScene.new()
	var pack_error := packed.pack(preview_root)
	preview_root.free()
	if pack_error != OK:
		push_error("[SW Far Field Preview] Failed to pack preview scene. Error code: %d." % pack_error)
		return

	var save_error := ResourceSaver.save(packed, OUTPUT_SCENE_PATH)
	if save_error != OK:
		push_error("[SW Far Field Preview] Failed to save %s. Error code: %d." % [OUTPUT_SCENE_PATH, save_error])
		return

	var reloaded := ResourceLoader.load(
		OUTPUT_SCENE_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as PackedScene
	if reloaded == null:
		push_error("[SW Far Field Preview] Preview was saved but could not be reloaded.")
		return

	EditorInterface.get_resource_filesystem().scan()
	print("[SW Far Field Preview] Created and reloaded: %s" % OUTPUT_SCENE_PATH)
	print("[SW Far Field Preview] Source: %s" % SOURCE_SCENE_PATH)
	print("[SW Far Field Preview] Near regions: %d | Far clusters: %d." % [
		far_library.source_region_mesh_library.region_meshes.size(),
		far_library.cluster_meshes.size(),
	])
	print("[SW Far Field Preview] The preview retains EnvironmentCollisionManager; level/level.tscn is untouched.")
