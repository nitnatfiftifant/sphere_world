extends Node
class_name SWWaterController

## Water interaction for SphereWorld's authored concentric shell.
## This does not classify surfaces, build volumes, create collision geometry,
## or assign a material to the water mesh. It reads the shell's radial bounds.

@export var water_body_path: NodePath = NodePath("../SW Water Authoring")
@export var player_path: NodePath = NodePath("../Player")
@export var camera_path: NodePath = NodePath("../Player/Head/Camera3D")
@export_range(0.05, 2.0, 0.05) var player_body_radius: float = 0.4
@export var debug_logging: bool = true

var _water_body: Node3D
var _player: Node3D
var _camera: Camera3D
var _post_process_layer: CanvasLayer

var _water_center: Vector3 = Vector3.ZERO
var _inner_radius: float = 0.0
var _outer_radius: float = 0.0
var _shell_valid: bool = false
var _camera_underwater: bool = false


func _ready() -> void:
	_resolve_references()
	_rebuild_shell_bounds()
	_set_post_process_visible(false)
	set_process(true)


func _process(_delta: float) -> void:
	if not is_instance_valid(_camera):
		_resolve_camera()
	if not _shell_valid or not is_instance_valid(_camera):
		_set_camera_underwater(false)
		return

	var radial_distance := _camera.global_position.distance_to(_water_center)
	var next_underwater: bool
	if _camera_underwater:
		# A little hysteresis prevents toggling when the camera grazes a shell.
		next_underwater = radial_distance >= _inner_radius - 0.25 and radial_distance <= _outer_radius + 0.25
	else:
		next_underwater = radial_distance >= _inner_radius + 0.05 and radial_distance <= _outer_radius - 0.05
	_set_camera_underwater(next_underwater)


func get_submersion_at(world_position: Vector3, body_radius: float = -1.0) -> float:
	if not _shell_valid:
		return 0.0
	var padding := player_body_radius if body_radius < 0.0 else maxf(body_radius, 0.0)
	var radial_distance := world_position.distance_to(_water_center)
	if padding <= 0.0001:
		return 1.0 if radial_distance >= _inner_radius and radial_distance <= _outer_radius else 0.0

	var entering := clampf((radial_distance - (_inner_radius - padding)) / (padding * 2.0), 0.0, 1.0)
	var leaving := clampf(((_outer_radius + padding) - radial_distance) / (padding * 2.0), 0.0, 1.0)
	return minf(entering, leaving)


func is_point_underwater(world_position: Vector3) -> bool:
	if not _shell_valid:
		return false
	var radial_distance := world_position.distance_to(_water_center)
	return radial_distance >= _inner_radius and radial_distance <= _outer_radius


func is_camera_underwater() -> bool:
	return _camera_underwater


func get_buoyancy_direction(world_position: Vector3) -> Vector3:
	var direction := _water_center - world_position
	if direction.length_squared() < 0.000001:
		return Vector3.UP
	return direction.normalized()


func get_water_depth_at(world_position: Vector3) -> float:
	if not _shell_valid:
		return 0.0
	return clampf(world_position.distance_to(_water_center) - _inner_radius, 0.0, _outer_radius - _inner_radius)


func get_shell_bounds() -> Dictionary:
	return {
		"valid": _shell_valid,
		"center": _water_center,
		"inner_radius": _inner_radius,
		"outer_radius": _outer_radius,
		"thickness": _outer_radius - _inner_radius,
	}


func _resolve_references() -> void:
	_water_body = get_node_or_null(water_body_path) as Node3D
	_player = get_node_or_null(player_path) as Node3D
	_resolve_camera()
	_post_process_layer = get_node_or_null("UnderwaterPostProcess") as CanvasLayer
	if _water_body == null:
		push_error("[SW Water] Water mesh root was not found at '%s'." % water_body_path)
	if _post_process_layer == null:
		push_error("[SW Water] UnderwaterPostProcess CanvasLayer is missing from water_controller.tscn.")


func _resolve_camera() -> void:
	if camera_path.is_empty():
		return
	_camera = get_node_or_null(camera_path) as Camera3D


func _rebuild_shell_bounds() -> void:
	_shell_valid = false
	if not is_instance_valid(_water_body):
		return

	var mesh_instances: Array[MeshInstance3D] = []
	if _water_body is MeshInstance3D:
		mesh_instances.append(_water_body as MeshInstance3D)
	for child in _water_body.find_children("*", "MeshInstance3D", true, false):
		var mesh_instance := child as MeshInstance3D
		if mesh_instance != null and not mesh_instances.has(mesh_instance):
			mesh_instances.append(mesh_instance)

	var best_vertex_count := 0
	var best_min_radius := INF
	var best_max_radius := 0.0
	var best_center := Vector3.ZERO
	var best_scale := 1.0

	for mesh_instance in mesh_instances:
		if mesh_instance.mesh == null:
			continue
		var vertex_count := 0
		var min_radius := INF
		var max_radius := 0.0
		for surface_index in mesh_instance.mesh.get_surface_count():
			var arrays := mesh_instance.mesh.surface_get_arrays(surface_index)
			if arrays.is_empty() or arrays.size() <= Mesh.ARRAY_VERTEX:
				continue
			var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
			vertex_count += vertices.size()
			for vertex in vertices:
				var radius := vertex.length()
				min_radius = minf(min_radius, radius)
				max_radius = maxf(max_radius, radius)
		if vertex_count <= best_vertex_count or not is_finite(min_radius) or max_radius <= min_radius:
			continue

		var basis := mesh_instance.global_transform.basis
		var scale := Vector3(basis.x.length(), basis.y.length(), basis.z.length())
		var average_scale := (scale.x + scale.y + scale.z) / 3.0
		if average_scale <= 0.0001:
			continue
		if maxf(absf(scale.x - average_scale), maxf(absf(scale.y - average_scale), absf(scale.z - average_scale))) > average_scale * 0.02:
			push_warning("[SW Water] Water mesh has non-uniform scale. Radial shell bounds use its average scale.")

		best_vertex_count = vertex_count
		best_min_radius = min_radius * average_scale
		best_max_radius = max_radius * average_scale
		best_center = mesh_instance.global_transform.origin
		best_scale = average_scale

	if best_vertex_count <= 0 or best_max_radius <= best_min_radius:
		push_error("[SW Water] Could not read valid radial bounds from the water mesh.")
		return

	_water_center = best_center
	_inner_radius = best_min_radius
	_outer_radius = best_max_radius
	_shell_valid = _outer_radius > _inner_radius and _inner_radius > 0.0

	if debug_logging and _shell_valid:
		print("[SW Water] Shell bounds: center=%s | inner=%.3f | outer=%.3f | thickness=%.3f | scale=%.3f." % [
			str(_water_center), _inner_radius, _outer_radius, _outer_radius - _inner_radius, best_scale
		])
		if is_instance_valid(_player):
			var player_radius := _player.global_position.distance_to(_water_center)
			if player_radius < _inner_radius:
				print("[SW Water] Player starts on the dry side of the inner shell boundary (%.1f m away)." % (_inner_radius - player_radius))


func _set_camera_underwater(value: bool) -> void:
	if value == _camera_underwater:
		return
	_camera_underwater = value
	_set_post_process_visible(value)
	if debug_logging:
		print("[SW Water] Camera entered water." if value else "[SW Water] Camera exited water.")


func _set_post_process_visible(value: bool) -> void:
	if is_instance_valid(_post_process_layer):
		_post_process_layer.visible = value
