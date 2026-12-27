extends Node3D
class_name SWEnvironmentRenderer

## Runtime loader for pre-baked spatially regional environment meshes.
## Geometry is stored in world space, one ArrayMesh surface per spatial region.
## This node becomes top-level at the world origin so parent transforms are not
## applied a second time to world-space baked vertices.

const DATABASE_PATH := "res://environment/data/placement_database.tres"
const SPATIAL_INDEX_PATH := "res://environment/data/spatial_index.tres"
const TEXTURE_DATA_PATH := "res://environment/data/vegetation_texture_array_data.res"
const REGION_LIBRARY_PATH := "res://environment/data/region_mesh_library.res"
const MERGED_SHADER: Shader = preload("res://environment/shaders/sw_environment_merged.gdshader")

@export var placement_database: SWEnvironmentPlacementDatabase
@export var spatial_index: SWEnvironmentSpatialIndex
@export var texture_array_data: SWEnvironmentTextureArrayData
@export var region_mesh_library: SWEnvironmentRegionMeshLibrary

@export_category("Preview")
@export var hide_legacy_generated: bool = true

@export_category("Appearance")
@export var tree_bottom_tint: Color = Color(0.24, 0.26, 0.30)
@export var tree_top_tint: Color = Color(0.95, 0.95, 0.92)

var _legacy_generated: Node3D
var _legacy_previous_visible: bool = true


func _ready() -> void:
	if Engine.is_editor_hint():
		return

	_load_pipeline_resources()
	if not _validate_pipeline_resources():
		return

	_legacy_generated = get_parent().get_node_or_null("Generated") as Node3D if get_parent() != null else null
	if _legacy_generated != null:
		_legacy_previous_visible = _legacy_generated.visible
		if hide_legacy_generated:
			_legacy_generated.visible = false

	set_as_top_level(true)
	global_transform = Transform3D.IDENTITY
	_build_region_instances()


func _exit_tree() -> void:
	if is_instance_valid(_legacy_generated):
		_legacy_generated.visible = _legacy_previous_visible


func _load_pipeline_resources() -> void:
	if region_mesh_library == null:
		region_mesh_library = ResourceLoader.load(REGION_LIBRARY_PATH) as SWEnvironmentRegionMeshLibrary
	if texture_array_data == null:
		texture_array_data = ResourceLoader.load(TEXTURE_DATA_PATH) as SWEnvironmentTextureArrayData

	if region_mesh_library != null:
		if placement_database == null:
			placement_database = region_mesh_library.source_database
		if spatial_index == null:
			spatial_index = region_mesh_library.source_spatial_index
		if texture_array_data == null:
			texture_array_data = region_mesh_library.texture_array_data

	if placement_database == null:
		placement_database = ResourceLoader.load(DATABASE_PATH) as SWEnvironmentPlacementDatabase
	if spatial_index == null:
		spatial_index = ResourceLoader.load(SPATIAL_INDEX_PATH) as SWEnvironmentSpatialIndex


func _validate_pipeline_resources() -> bool:
	if region_mesh_library == null:
		push_error("[SW Environment Renderer] Baked region mesh library not found. Run environment/editor/bake_region_meshes.gd.")
		return false
	if texture_array_data == null:
		push_error("[SW Environment Renderer] Texture-array data not found. Run environment/editor/build_environment_texture_array.gd.")
		return false
	if placement_database == null or spatial_index == null:
		push_error("[SW Environment Renderer] Source placement database or spatial index is missing.")
		return false

	var library_errors := region_mesh_library.validate()
	if not library_errors.is_empty():
		for error_text in library_errors:
			push_error("[SW Environment Renderer] Library: " + error_text)
		return false

	var texture_errors := texture_array_data.validate()
	if not texture_errors.is_empty():
		for error_text in texture_errors:
			push_error("[SW Environment Renderer] Texture array: " + error_text)
		return false

	if region_mesh_library.source_database.resource_path != placement_database.resource_path:
		push_error("[SW Environment Renderer] Region meshes were baked from a different placement database.")
		return false
	if region_mesh_library.source_spatial_index.resource_path != spatial_index.resource_path:
		push_error("[SW Environment Renderer] Region meshes were baked from a different spatial index.")
		return false
	if region_mesh_library.texture_array_data.resource_path != texture_array_data.resource_path:
		push_error("[SW Environment Renderer] Region meshes reference a different texture-array resource.")
		return false

	return true


func _build_region_instances() -> void:
	var shared_material := ShaderMaterial.new()
	shared_material.shader = MERGED_SHADER
	shared_material.set_shader_parameter("albedo_array", texture_array_data.texture_array)
	shared_material.set_shader_parameter("bottom_tint", Vector3(tree_bottom_tint.r, tree_bottom_tint.g, tree_bottom_tint.b))
	shared_material.set_shader_parameter("top_tint", Vector3(tree_top_tint.r, tree_top_tint.g, tree_top_tint.b))

	var total_surfaces := 0
	var total_vertices := 0
	var total_placements := 0

	for mesh_index in region_mesh_library.region_meshes.size():
		var region_id := int(region_mesh_library.region_ids[mesh_index])
		var region_mesh := region_mesh_library.region_meshes[mesh_index]
		var region_instance := MeshInstance3D.new()
		region_instance.name = "EnvironmentRegion_%03d" % region_id
		region_instance.mesh = region_mesh
		region_instance.material_override = shared_material
		region_instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		region_instance.set_meta("region_id", region_id)
		region_instance.set_meta("world_space_geometry", true)
		add_child(region_instance)

		total_surfaces += region_mesh.get_surface_count()
		if region_mesh.get_surface_count() > 0:
			var arrays := region_mesh.surface_get_arrays(0)
			var vertices_value: Variant = arrays[Mesh.ARRAY_VERTEX]
			if vertices_value is PackedVector3Array:
				total_vertices += (vertices_value as PackedVector3Array).size()
		var source_region := spatial_index.regions[mesh_index]
		total_placements += source_region.placement_indices.size()

	print("[SW Environment Renderer] Loaded baked regional geometry.")
	print("[SW Environment Renderer] Placements: %d | Regions: %d." % [total_placements, region_mesh_library.region_meshes.size()])
	print("[SW Environment Renderer] Regional MeshInstances: %d | Mesh surfaces: %d." % [region_mesh_library.region_meshes.size(), total_surfaces])
	print("[SW Environment Renderer] Vertices: %d | Texture-array layers: %d." % [total_vertices, texture_array_data.source_paths.size()])
	print("[SW Environment Renderer] One shared material and one surface per region; no player-distance cutoff.")
