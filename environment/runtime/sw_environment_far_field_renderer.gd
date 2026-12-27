extends Node
class_name SWEnvironmentFarFieldRenderer

## Camera-aware near/far selector with screen-space dither cross-fading.
## The near renderer remains the owner of all world-space geometry instances.
## Collision activation is untouched and remains independent from visibility.

const FAR_MESH_LIBRARY_PATH := "res://environment/data/far_field_mesh_library.res"
const MERGED_SHADER: Shader = preload("res://environment/shaders/sw_environment_merged.gdshader")
const FADE_PARAMETER := "sw_lod_fade"
const FADE_INVERT_PARAMETER := "sw_lod_fade_invert"

@export var near_renderer_path: NodePath = NodePath("..")

@export_category("Screen-space selection")
## Far geometry is fully selected at or below this projected cluster diameter.
## Between this value and the near threshold, near and far are dither-faded.
@export_range(16.0, 1000.0, 1.0) var far_enter_screen_diameter_px: float = 240.0
## Near geometry is fully selected at or above this projected cluster diameter.
@export_range(16.0, 1200.0, 1.0) var near_return_screen_diameter_px: float = 320.0

@export_category("Debug")
@export var enable_f7_debug_cycle: bool = true


enum DebugMode {
	AUTO,
	FORCE_NEAR,
	FORCE_FAR,
}

var _debug_mode: int = DebugMode.AUTO
var _near_renderer: SWEnvironmentRenderer
var _far_library: SWEnvironmentFarFieldMeshLibrary
var _cluster_states: Array[Dictionary] = []
var _initialized: bool = false
var _last_reported_signature: String = ""


func _ready() -> void:
	# The child _ready runs before its parent's _ready. Defer initialization so
	# SWEnvironmentRenderer has loaded its resources and created region nodes.
	call_deferred("_initialize")
	set_process_unhandled_input(enable_f7_debug_cycle)


func _initialize() -> void:
	if _initialized:
		return
	_near_renderer = get_node_or_null(near_renderer_path) as SWEnvironmentRenderer
	if _near_renderer == null:
		push_error("[SW Far Field Renderer] Near renderer was not found at '%s'." % near_renderer_path)
		return

	if _near_renderer.get_child_count() == 0:
		push_error("[SW Far Field Renderer] Near renderer has no children. Its region meshes may not have been created.")
		return

	_far_library = ResourceLoader.load(
		FAR_MESH_LIBRARY_PATH,
		"",
		ResourceLoader.CACHE_MODE_REPLACE
	) as SWEnvironmentFarFieldMeshLibrary
	if _far_library == null:
		push_error("[SW Far Field Renderer] Could not load %s. Run bake_far_field_cluster_meshes.gd first." % FAR_MESH_LIBRARY_PATH)
		return

	var library_errors := _far_library.validate()
	if not library_errors.is_empty():
		for message in library_errors:
			push_error("[SW Far Field Renderer] Library: " + message)
		return

	if _far_library.source_region_mesh_library.resource_path != _near_renderer.region_mesh_library.resource_path:
		push_error("[SW Far Field Renderer] Far meshes and near renderer use different region mesh libraries.")
		return

	if near_return_screen_diameter_px <= far_enter_screen_diameter_px:
		push_error("[SW Far Field Renderer] near_return_screen_diameter_px must be greater than far_enter_screen_diameter_px.")
		return

	var texture_data := _near_renderer.texture_array_data
	if texture_data == null or texture_data.texture_array == null:
		push_error("[SW Far Field Renderer] Near renderer has no valid texture-array data.")
		return

	var near_instances_by_region: Dictionary = {}
	for child in _near_renderer.get_children():
		if not (child is MeshInstance3D) or not child.has_meta("region_id"):
			continue
		var region_id := int(child.get_meta("region_id"))
		if near_instances_by_region.has(region_id):
			push_error("[SW Far Field Renderer] Duplicate near MeshInstance for region %d." % region_id)
			return
		near_instances_by_region[region_id] = child as MeshInstance3D

	var far_index := _far_library.source_far_field_index
	if near_instances_by_region.size() != far_index.source_spatial_index.regions.size():
		push_error("[SW Far Field Renderer] Near renderer instance count mismatch: expected %d regions, found %d." % [
			far_index.source_spatial_index.regions.size(), near_instances_by_region.size()
		])
		return

	# Resolve every cluster's source region nodes before creating any far nodes.
	var resolved_clusters: Array[Dictionary] = []
	for cluster_index in far_index.clusters.size():
		var cluster := far_index.clusters[cluster_index]
		var source_nodes: Array[MeshInstance3D] = []
		for region_id in cluster.source_region_ids:
			if not near_instances_by_region.has(region_id):
				push_error("[SW Far Field Renderer] Cluster %d references missing near region %d." % [cluster.cluster_id, region_id])
				return
			source_nodes.append(near_instances_by_region[region_id])
		resolved_clusters.append({
			"cluster": cluster,
			"near_instances": source_nodes,
		})

	var shared_material := ShaderMaterial.new()
	shared_material.shader = MERGED_SHADER
	shared_material.set_shader_parameter("albedo_array", texture_data.texture_array)
	var bottom_tint: Color = _near_renderer.tree_bottom_tint
	var top_tint: Color = _near_renderer.tree_top_tint
	shared_material.set_shader_parameter("bottom_tint", Vector3(bottom_tint.r, bottom_tint.g, bottom_tint.b))
	shared_material.set_shader_parameter("top_tint", Vector3(top_tint.r, top_tint.g, top_tint.b))

	for cluster_index in resolved_clusters.size():
		var resolved: Dictionary = resolved_clusters[cluster_index]
		var cluster: SWEnvironmentFarFieldCluster = resolved["cluster"]
		var far_mesh := _far_library.cluster_meshes[cluster_index]
		var far_instance := MeshInstance3D.new()
		far_instance.name = "FarFieldCluster_%03d" % cluster.cluster_id
		far_instance.mesh = far_mesh
		far_instance.material_override = shared_material
		far_instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		far_instance.visible = false
		far_instance.set_meta("far_cluster_id", cluster.cluster_id)
		far_instance.set_meta("world_space_geometry", true)
		far_instance.set_instance_shader_parameter(FADE_PARAMETER, 0.0)
		far_instance.set_instance_shader_parameter(FADE_INVERT_PARAMETER, 1.0)
		_near_renderer.add_child(far_instance)

		var near_nodes: Array[MeshInstance3D] = resolved["near_instances"]
		for near_instance in near_nodes:
			near_instance.set_instance_shader_parameter(FADE_PARAMETER, 1.0)
			near_instance.set_instance_shader_parameter(FADE_INVERT_PARAMETER, 0.0)
			near_instance.visible = true

		_cluster_states.append({
			"cluster_id": cluster.cluster_id,
			"bounds": cluster.bounds,
			"near_instances": near_nodes,
			"far_instance": far_instance,
			"near_fade": 1.0,
			"far_fade": 0.0,
		})

	_initialized = true
	set_process(true)
	_update_all_clusters()
	_print_status()
	print("[SW Far Field Renderer] Near/far transition uses complementary screen-space dithering.")
	print("[SW Far Field Renderer] F7 cycles AUTO -> FORCE_NEAR -> FORCE_FAR -> AUTO.")


func _process(_delta: float) -> void:
	if not _initialized:
		return
	_update_all_clusters()


func _unhandled_input(event: InputEvent) -> void:
	if not enable_f7_debug_cycle:
		return
	if not (event is InputEventKey):
		return
	var key_event := event as InputEventKey
	if not key_event.pressed or key_event.echo or key_event.keycode != KEY_F7:
		return

	_debug_mode = (_debug_mode + 1) % 3
	_update_all_clusters()
	_print_status()
	get_viewport().set_input_as_handled()


func _update_all_clusters() -> void:
	var camera := get_viewport().get_camera_3d()
	if camera == null or not is_instance_valid(camera):
		# Safe fallback: without the active viewport camera, keep the full near
		# representation instead of guessing at a distance-based cutoff.
		for state in _cluster_states:
			_apply_cluster_fades(state, 1.0, 0.0)
		return

	for state in _cluster_states:
		var far_fade := 0.0
		match _debug_mode:
			DebugMode.FORCE_NEAR:
				far_fade = 0.0
			DebugMode.FORCE_FAR:
				far_fade = 1.0
			_:
				var projected_diameter := _estimate_projected_diameter_px(camera, state["bounds"])
				far_fade = _get_far_fade(projected_diameter)
		_apply_cluster_fades(state, 1.0 - far_fade, far_fade)


func _get_far_fade(projected_diameter_px: float) -> float:
	# At/below the far threshold, only far geometry remains. At/above the near
	# threshold, only near geometry remains. The band between them is cross-faded.
	return clampf(
		(inverse_lerp(near_return_screen_diameter_px, far_enter_screen_diameter_px, projected_diameter_px)),
		0.0,
		1.0
	)


func _estimate_projected_diameter_px(camera: Camera3D, bounds: AABB) -> float:
	var viewport := camera.get_viewport()
	if viewport == null:
		return INF
	var viewport_size := viewport.get_visible_rect().size
	if viewport_size.y <= 1.0 or viewport_size.x <= 1.0:
		return INF

	# Use a sphere enclosing the cluster AABB. This intentionally overestimates
	# projected size, favoring detailed near meshes if the estimate is uncertain.
	var center := bounds.get_center()
	var radius := maxf(bounds.size.length() * 0.5, 0.01)
	var camera_forward := -camera.global_basis.z.normalized()
	var depth := (center - camera.global_position).dot(camera_forward)
	var nearest_depth := depth - radius
	if nearest_depth <= camera.near:
		return INF

	if camera.projection == Camera3D.PROJECTION_ORTHOGONAL:
		var vertical_size := camera.size
		if camera.keep_aspect == Camera3D.KEEP_WIDTH:
			vertical_size /= viewport_size.x / viewport_size.y
		return (2.0 * radius / maxf(vertical_size, 0.001)) * viewport_size.y

	var vertical_fov_radians: float
	if camera.projection == Camera3D.PROJECTION_FRUSTUM:
		var vertical_frustum_size := camera.size
		if camera.keep_aspect == Camera3D.KEEP_WIDTH:
			vertical_frustum_size /= viewport_size.x / viewport_size.y
		vertical_fov_radians = 2.0 * atan((vertical_frustum_size * 0.5) / maxf(camera.near, 0.001))
	else:
		var configured_fov := deg_to_rad(camera.fov)
		if camera.keep_aspect == Camera3D.KEEP_WIDTH:
			vertical_fov_radians = 2.0 * atan(tan(configured_fov * 0.5) / (viewport_size.x / viewport_size.y))
		else:
			vertical_fov_radians = configured_fov

	var focal_length_px := viewport_size.y / (2.0 * tan(maxf(vertical_fov_radians, 0.001) * 0.5))
	return (2.0 * radius * focal_length_px) / nearest_depth


func _apply_cluster_fades(state: Dictionary, near_fade: float, far_fade: float) -> void:
	near_fade = clampf(near_fade, 0.0, 1.0)
	far_fade = clampf(far_fade, 0.0, 1.0)
	var changed_near := absf(float(state["near_fade"]) - near_fade) > 0.001
	var changed_far := absf(float(state["far_fade"]) - far_fade) > 0.001
	if not changed_near and not changed_far:
		return

	state["near_fade"] = near_fade
	state["far_fade"] = far_fade
	var near_visible := near_fade > 0.0001
	var far_visible := far_fade > 0.0001

	for near_instance_value in state["near_instances"]:
		var near_instance := near_instance_value as MeshInstance3D
		if near_instance == null:
			continue
		near_instance.visible = near_visible
		if changed_near:
			near_instance.set_instance_shader_parameter(FADE_PARAMETER, near_fade)

	var far_instance := state["far_instance"] as MeshInstance3D
	if far_instance != null:
		far_instance.visible = far_visible
		if changed_far:
			far_instance.set_instance_shader_parameter(FADE_PARAMETER, far_fade)


func _print_status() -> void:
	var full_far_count := 0
	var transitioning_count := 0
	for state in _cluster_states:
		var far_fade := float(state["far_fade"])
		if far_fade >= 0.999:
			full_far_count += 1
		elif far_fade > 0.001:
			transitioning_count += 1
	var mode_text := "AUTO"
	match _debug_mode:
		DebugMode.FORCE_NEAR:
			mode_text = "FORCE_NEAR"
		DebugMode.FORCE_FAR:
			mode_text = "FORCE_FAR"
	print("[SW Far Field Renderer] Mode: %s | Fully far: %d / %d | Transitioning: %d | Near regions: %d." % [
		mode_text,
		full_far_count,
		_cluster_states.size(),
		transitioning_count,
		_far_library.source_region_mesh_library.region_meshes.size(),
	])
