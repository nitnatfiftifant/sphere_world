@tool
extends EditorScript

## Rebuilds the isolated renderer preview scene. The original level/level.tscn
## is instanced, never modified or saved by this script.

const LEVEL_SCENE_PATH := "res://level/level.tscn"
const DATABASE_PATH := "res://environment/data/placement_database.tres"
const SPATIAL_INDEX_PATH := "res://environment/data/spatial_index.tres"
const TEXTURE_DATA_PATH := "res://environment/data/vegetation_texture_array_data.res"
const REGION_LIBRARY_PATH := "res://environment/data/region_mesh_library.res"
const RENDERER_SCRIPT_PATH := "res://environment/runtime/sw_environment_renderer.gd"
const PREVIEW_SCENE_PATH := "res://environment/tests/environment_renderer_preview.tscn"


func _run() -> void:
	var database := ResourceLoader.load(DATABASE_PATH) as SWEnvironmentPlacementDatabase
	var spatial_index := ResourceLoader.load(SPATIAL_INDEX_PATH) as SWEnvironmentSpatialIndex
	var texture_data := ResourceLoader.load(TEXTURE_DATA_PATH) as SWEnvironmentTextureArrayData
	var region_library := ResourceLoader.load(REGION_LIBRARY_PATH) as SWEnvironmentRegionMeshLibrary
	if database == null or spatial_index == null or texture_data == null or region_library == null:
		push_error("[SW Environment] Build placement_database, spatial_index, texture array and region mesh library before creating the preview.")
		return

	var database_errors := database.validate()
	var index_errors := spatial_index.validate(database)
	var texture_errors := texture_data.validate()
	var library_errors := region_library.validate()
	if not database_errors.is_empty() or not index_errors.is_empty() or not texture_errors.is_empty() or not library_errors.is_empty():
		for error_text in database_errors:
			push_error("[SW Environment] Database: " + error_text)
		for error_text in index_errors:
			push_error("[SW Environment] Spatial index: " + error_text)
		for error_text in texture_errors:
			push_error("[SW Environment] Texture array: " + error_text)
		for error_text in library_errors:
			push_error("[SW Environment] Region library: " + error_text)
		return

	var level_packed := ResourceLoader.load(LEVEL_SCENE_PATH) as PackedScene
	if level_packed == null:
		push_error("[SW Environment] Could not load source level scene: %s." % LEVEL_SCENE_PATH)
		return
	var preview_root := level_packed.instantiate()
	if preview_root == null:
		push_error("[SW Environment] Could not instantiate source level scene.")
		return

	var meshes_trees_nodes: Array[Node] = []
	_collect_nodes_named(preview_root, "MeshesTrees", meshes_trees_nodes)
	if meshes_trees_nodes.size() != 1:
		preview_root.free()
		push_error("[SW Environment] Expected exactly one MeshesTrees node in level scene, found %d." % meshes_trees_nodes.size())
		return
	var meshes_trees := meshes_trees_nodes[0] as Node3D
	if meshes_trees == null:
		preview_root.free()
		push_error("[SW Environment] MeshesTrees is not Node3D.")
		return

	var renderer_script := ResourceLoader.load(RENDERER_SCRIPT_PATH) as Script
	if renderer_script == null:
		preview_root.free()
		push_error("[SW Environment] Could not load renderer script: %s." % RENDERER_SCRIPT_PATH)
		return

	var renderer := Node3D.new()
	renderer.name = "DatabaseRenderer"
	renderer.set_script(renderer_script)
	renderer.set("placement_database", database)
	renderer.set("spatial_index", spatial_index)
	renderer.set("texture_array_data", texture_data)
	renderer.set("region_mesh_library", region_library)
	renderer.set("hide_legacy_generated", true)
	meshes_trees.add_child(renderer)
	renderer.owner = preview_root

	var output_directory := ProjectSettings.globalize_path("res://environment/tests")
	var directory_error := DirAccess.make_dir_recursive_absolute(output_directory)
	if directory_error != OK:
		preview_root.free()
		push_error("[SW Environment] Could not create environment/tests. Error code: %d." % directory_error)
		return

	var packed := PackedScene.new()
	var pack_error := packed.pack(preview_root)
	if pack_error != OK:
		preview_root.free()
		push_error("[SW Environment] Could not pack preview scene. Error code: %d." % pack_error)
		return
	var save_error := ResourceSaver.save(packed, PREVIEW_SCENE_PATH)
	preview_root.free()
	if save_error != OK:
		push_error("[SW Environment] Could not save preview scene. Error code: %d." % save_error)
		return

	EditorInterface.get_resource_filesystem().scan()
	print("[SW Environment] Region-mesh renderer preview created: %s" % PREVIEW_SCENE_PATH)
	print("[SW Environment] The source level/level.tscn was not modified.")
	print("[SW Environment] Open the preview scene and press F6 to run it.")


func _collect_nodes_named(root: Node, wanted_name: String, output: Array[Node]) -> void:
	if String(root.name) == wanted_name:
		output.append(root)
	for child in root.get_children():
		_collect_nodes_named(child, wanted_name, output)
