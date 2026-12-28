extends GravityCharacter
class_name CharacterController

const SurfaceSys := preload("res://systems/surface_system.gd")
const FootstepsCtrl := preload("res://player/footsteps_controller.gd")

@export var walk_speed: float = 5.0
@export var sprint_speed: float = 8.0

@export var jump_velocity: float = 4.0
@export var mouse_sensitivity: float = 250.0
@export var max_look_up: float = 89.0
@export var max_look_down: float = -89.0

@export var camera_offset: Vector3 = Vector3(0.0, 0.2, 0.0)
@export var foot_offset: float = 0.4
@export var capture_on_click: bool = true

@export var cam: Node3D
@export var surface_system: Node
@export var footsteps: Node3D
@export var water_controller: Node

@export_group("Jump Reliability")
@export_range(0.0, 0.5, 0.01) var jump_buffer_time: float = 0.16
@export_range(0.0, 0.5, 0.01) var coyote_time: float = 0.18
@export_range(0.0, 3.0, 0.05) var floor_snap_distance: float = 1.2

@export_group("Swimming")
@export_range(0.1, 40.0, 0.1) var swim_speed: float = 11.0
@export_range(0.1, 30.0, 0.1) var swim_vertical_speed: float = 8.0
@export_range(0.1, 100.0, 0.1) var swim_control_acceleration: float = 24.0
@export_range(0.0, 10.0, 0.1) var water_vertical_drag: float = 2.8
@export_range(0.0, 10.0, 0.1) var water_horizontal_drag: float = 3.5
@export_range(0.0, 3.0, 0.05) var swim_buoyancy_factor: float = 1.15
@export_range(0.05, 2.0, 0.05) var swim_body_radius: float = 0.4

var current_surface: int = SurfaceSys.SurfaceType.GRASS
var is_in_water: bool = false
var is_camera_underwater: bool = false

var _pitch_deg: float = 0.0
var _has_focus: bool = true
var _mouse_accum: Vector2 = Vector2.ZERO
var _jump_held: bool = false
var _jump_buffer_remaining: float = 0.0
var _coyote_time_remaining: float = 0.0

var _prev_pos: Vector3
var _curr_pos: Vector3
var _prev_quat: Quaternion
var _curr_quat: Quaternion
var _initialized: bool = false


func _ready() -> void:
	add_to_group("player")
	_has_focus = DisplayServer.window_is_focused()
	if _has_focus:
		Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)

	if surface_system == null and get_tree().current_scene != null:
		surface_system = get_tree().current_scene.get_node_or_null("SurfaceSystem")
	if footsteps == null:
		footsteps = get_node_or_null("FootstepsController")
	_resolve_water_controller()

	# The old 0.1 m snap distance was too small for the current sprint speed
	# and irregular planet surface. This does not alter jump_velocity/sprint_speed.
	floor_snap_length = floor_snap_distance

	_align_to_up(_get_up(), 1.0)
	_prev_pos = global_position
	_curr_pos = global_position
	_prev_quat = global_transform.basis.get_rotation_quaternion()
	_curr_quat = _prev_quat
	_initialized = true
	_update_camera_visual(1.0)


func teleport_and_reset(new_pos: Vector3) -> void:
	global_position = new_pos
	velocity = Vector3.ZERO
	_jump_buffer_remaining = 0.0
	_coyote_time_remaining = 0.0
	_align_to_up(_get_up(), 1.0)
	_prev_pos = global_position
	_curr_pos = global_position
	_prev_quat = global_transform.basis.get_rotation_quaternion()
	_curr_quat = _prev_quat
	_update_camera_visual(1.0)


func _notification(what: int) -> void:
	if what == NOTIFICATION_APPLICATION_FOCUS_IN:
		_has_focus = true
	elif what == NOTIFICATION_APPLICATION_FOCUS_OUT:
		_has_focus = false
		Input.set_mouse_mode(Input.MOUSE_MODE_VISIBLE)


func _unhandled_input(event: InputEvent) -> void:
	if capture_on_click and event is InputEventMouseButton:
		var mb := event as InputEventMouseButton
		if mb.button_index == MOUSE_BUTTON_LEFT and mb.pressed:
			if DisplayServer.window_is_focused():
				_has_focus = true
				Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)
				get_viewport().set_input_as_handled()

	if event.is_action_pressed("ui_cancel"):
		Input.set_mouse_mode(Input.MOUSE_MODE_VISIBLE)

	if event.is_action_pressed("jump"):
		_jump_held = true
		_jump_buffer_remaining = jump_buffer_time
	if event.is_action_released("jump"):
		_jump_held = false

	if event is InputEventMouseMotion:
		if _has_focus and Input.get_mouse_mode() == Input.MOUSE_MODE_CAPTURED:
			var min_dim := float(mini(DisplayServer.screen_get_size().x, DisplayServer.screen_get_size().y))
			if min_dim > 0.0:
				_mouse_accum += event.screen_relative / min_dim


func _process(_delta: float) -> void:
	if not _initialized or cam == null:
		return
	_update_camera_visual(Engine.get_physics_interpolation_fraction())
	_resolve_water_controller()
	if water_controller != null and water_controller.has_method("is_camera_underwater"):
		is_camera_underwater = bool(water_controller.call("is_camera_underwater"))
	else:
		is_camera_underwater = false


func _update_camera_visual(t: float) -> void:
	if cam == null:
		return

	var p := _prev_pos.lerp(_curr_pos, t)
	var interp_basis := Basis(_prev_quat.slerp(_curr_quat, t)).orthonormalized()
	var cam_pos := p + interp_basis * camera_offset

	# Apply pitch in the character's local space around local +X.
	# Positive pitch rotates the camera upward (Godot cameras look along -Z).
	var pitch_basis := Basis(Vector3.RIGHT, deg_to_rad(_pitch_deg))
	var camera_basis := (interp_basis * pitch_basis).orthonormalized()
	cam.global_transform = Transform3D(camera_basis, cam_pos)


func _physics_process(delta: float) -> void:
	_resolve_water_controller()

	var was_on_floor := is_on_floor()
	if was_on_floor:
		_coyote_time_remaining = coyote_time
	else:
		_coyote_time_remaining = maxf(_coyote_time_remaining - delta, 0.0)
	_jump_buffer_remaining = maxf(_jump_buffer_remaining - delta, 0.0)

	var yaw_delta_deg := 0.0
	if _has_focus and Input.get_mouse_mode() == Input.MOUSE_MODE_CAPTURED:
		yaw_delta_deg = -_mouse_accum.x * mouse_sensitivity
		_pitch_deg = clampf(
			_pitch_deg + -_mouse_accum.y * mouse_sensitivity,
			max_look_down,
			max_look_up
		)
	_mouse_accum = Vector2.ZERO

	var up := _get_up()
	if up.length_squared() < 0.000001:
		up = Vector3.UP

	# Apply yaw around the current radial up axis.
	if absf(yaw_delta_deg) > 0.0001:
		var yaw_q := Quaternion(up.normalized(), deg_to_rad(yaw_delta_deg))
		global_transform.basis = (Basis(yaw_q) * global_transform.basis).orthonormalized()

	# Re-align the character without mirroring its local coordinate frame.
	_align_to_up(up, delta)

	var foot_pos := global_position - up * foot_offset
	_update_surface_state(foot_pos, up)

	var submersion := 0.0
	if water_controller != null and water_controller.has_method("get_submersion_at"):
		submersion = float(water_controller.call("get_submersion_at", global_position, swim_body_radius))
	is_in_water = submersion > 0.01

	var vertical_speed := up.dot(velocity)
	var vel_horizontal := velocity - up * up.dot(velocity)
	var input_dir := Input.get_vector("move_left", "move_right", "move_forward", "move_backward")
	var local_dir := global_transform.basis * Vector3(input_dir.x, 0.0, input_dir.y)
	var tangent_dir := local_dir - up * local_dir.dot(up)
	if tangent_dir.length_squared() > 0.000001:
		tangent_dir = tangent_dir.normalized()
	else:
		tangent_dir = Vector3.ZERO

	var gravity := _get_gravity()
	var is_sprinting := Input.is_action_pressed("run")

	if is_in_water:
		# Gravity points away from local up in this project. Buoyancy therefore
		# acts along local up, toward the inner side of the water shell.
		vertical_speed += -gravity * delta
		var buoyancy_alignment := 1.0
		if water_controller.has_method("get_buoyancy_direction"):
			var buoyancy_direction: Vector3 = water_controller.call("get_buoyancy_direction", global_position)
			if buoyancy_direction.length_squared() > 0.000001:
				buoyancy_alignment = maxf(0.0, buoyancy_direction.normalized().dot(up))
		vertical_speed += gravity * swim_buoyancy_factor * submersion * buoyancy_alignment * delta
		vertical_speed = move_toward(vertical_speed, 0.0, water_vertical_drag * delta)

		# Space swims toward the inner water surface; Shift dives outward.
		var vertical_input := 0.0
		if _jump_held:
			vertical_input += 1.0
		if is_sprinting:
			vertical_input -= 1.0
		if absf(vertical_input) > 0.001:
			vertical_speed = move_toward(vertical_speed, vertical_input * swim_vertical_speed, swim_control_acceleration * delta)
		_jump_buffer_remaining = 0.0

		if tangent_dir != Vector3.ZERO:
			vel_horizontal = vel_horizontal.move_toward(tangent_dir * swim_speed, swim_control_acceleration * delta)
		else:
			vel_horizontal = vel_horizontal.move_toward(Vector3.ZERO, water_horizontal_drag * delta)
	else:
		vertical_speed += -gravity * delta
		if _jump_buffer_remaining > 0.0 and (was_on_floor or _coyote_time_remaining > 0.0):
			vertical_speed = jump_velocity
			_jump_buffer_remaining = 0.0
			_coyote_time_remaining = 0.0

		if tangent_dir != Vector3.ZERO:
			var base_speed := sprint_speed if is_sprinting else walk_speed
			var surface_multiplier := 1.0
			if current_surface != SurfaceSys.SurfaceType.WATER:
				surface_multiplier = SurfaceSys.get_speed_multiplier(current_surface)
			vel_horizontal = tangent_dir * (base_speed * surface_multiplier)
		else:
			vel_horizontal = Vector3.ZERO

	velocity = up * vertical_speed + vel_horizontal
	up_direction = up
	move_and_slide()
	if not is_on_floor() and not is_in_water and vertical_speed <= 0.0:
		apply_floor_snap()
	if is_on_floor():
		_coyote_time_remaining = coyote_time

	if footsteps != null and not is_in_water:
		var horizontal_speed := vel_horizontal.length()
		footsteps.update_footsteps(
			delta,
			global_position - up * foot_offset,
			up,
			horizontal_speed,
			is_on_floor(),
			is_sprinting,
			current_surface
		)

	_prev_pos = _curr_pos
	_curr_pos = global_position
	_prev_quat = _curr_quat
	_curr_quat = global_transform.basis.get_rotation_quaternion()


func _resolve_water_controller() -> void:
	if is_instance_valid(water_controller):
		return
	var scene := get_tree().current_scene
	if scene != null:
		water_controller = scene.get_node_or_null("WaterController")


func _update_surface_state(foot_pos: Vector3, up: Vector3) -> void:
	# Water is not a Surface ID. It is detected separately by SWWaterController.
	if surface_system == null:
		current_surface = SurfaceSys.SurfaceType.GRASS
		return

	var space_state := get_world_3d().direct_space_state
	var query := PhysicsRayQueryParameters3D.create(global_position, foot_pos - up * 0.45)
	query.exclude = [self]
	var hit := space_state.intersect_ray(query)

	if not hit.is_empty():
		var detected_surface: int = surface_system.detect_surface(
			foot_pos,
			hit.collider,
			int(hit.get("face_index", -1))
		)
		current_surface = (
			SurfaceSys.SurfaceType.GRASS
			if detected_surface == SurfaceSys.SurfaceType.WATER
			else detected_surface
		)
