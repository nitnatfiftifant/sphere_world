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
@export var capture_on_click: bool = true

@export var cam: Node3D
@export var surface_system: Node
@export var footsteps: Node3D

@export_group("Water Physics")
@export var water_radius: float = 502.5
@export var buoyancy_strength: float = 11.5
@export var water_vertical_drag: float = 5.0
@export var swim_up_speed: float = 4.5
@export var foot_offset: float = 0.4

var current_surface: int = SurfaceSys.SurfaceType.GRASS
var is_in_water: bool = false

var _pitch_deg: float = 0.0
var _has_focus: bool = true
var _mouse_accum: Vector2 = Vector2.ZERO
var _jump_held: bool = false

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

	_align_to_up(_get_up(), 1.0)
	_prev_pos = global_position
	_curr_pos = global_position
	_prev_quat = global_transform.basis.get_rotation_quaternion()
	_curr_quat = _prev_quat
	_initialized = true
	_update_camera_visual(1.0)

# Пример триггера подбора (можно повесить на Area3D коллектабла)
func _on_collectible_picked_up(item: ItemData):
	if character_sheet.apply_collectible(item, 1):
		print("Подобрано: ", item.display_name, "! Доступно SP: ", character_sheet.skill_points)

func teleport_and_reset(new_pos: Vector3) -> void:
	global_position = new_pos
	velocity = Vector3.ZERO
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

	# Apply yaw around the current radial up axis.
	if absf(yaw_delta_deg) > 0.0001:
		var yaw_q := Quaternion(up.normalized(), deg_to_rad(yaw_delta_deg))
		global_transform.basis = (Basis(yaw_q) * global_transform.basis).orthonormalized()

	# Re-align the character without mirroring its local coordinate frame.
	_align_to_up(up, delta)

	var foot_pos := global_position - up * foot_offset
	_update_surface_state(foot_pos, up)

	var grav := _get_gravity()
	var vert_speed := up.dot(velocity)

	if is_in_water and planet != null:
		var water_depth := foot_pos.distance_to(planet.global_position) - water_radius
		var submersion := clampf(water_depth / 0.8, 0.0, 1.4)
		vert_speed += (-grav + buoyancy_strength * submersion) * delta
		# Dive when looking down and moving forward.
		if Input.is_action_pressed("move_forward") and _pitch_deg < -20.0:
			vert_speed += (_pitch_deg / 89.0) * walk_speed * delta * 6.0
		vert_speed = move_toward(vert_speed, 0.0, water_vertical_drag * delta)
		if _jump_held:
			vert_speed = maxf(vert_speed, swim_up_speed)
	else:
		vert_speed += -grav * delta
		if _jump_held and is_on_floor():
			vert_speed = jump_velocity

	var vel_vertical := up * vert_speed
	var vel_horizontal := velocity - up * up.dot(velocity)

	var input_dir := Input.get_vector("move_left", "move_right", "move_forward", "move_backward")
	var is_sprinting := Input.is_action_pressed("run")
	if input_dir != Vector2.ZERO:
		var local_dir := global_transform.basis * Vector3(input_dir.x, 0.0, input_dir.y)
		var tangent_dir := (local_dir - up * local_dir.dot(up)).normalized()
		var base_speed := sprint_speed if is_sprinting else walk_speed
		var surf_mult: float = SurfaceSys.get_speed_multiplier(current_surface)
		vel_horizontal = tangent_dir * (base_speed * surf_mult)
	else:
		vel_horizontal = Vector3.ZERO

	velocity = vel_vertical + vel_horizontal
	up_direction = up
	move_and_slide()

	if footsteps != null:
		var horiz_len := vel_horizontal.length()
		footsteps.update_footsteps(
			delta,
			global_position - up * foot_offset,
			up,
			horiz_len,
			is_on_floor(),
			is_in_water,
			is_sprinting,
			current_surface
		)

	_prev_pos = _curr_pos
	_curr_pos = global_position
	_prev_quat = _curr_quat
	_curr_quat = global_transform.basis.get_rotation_quaternion()


func _update_surface_state(foot_pos: Vector3, up: Vector3) -> void:
	if planet != null:
		var dist := foot_pos.distance_to(planet.global_position)
		is_in_water = dist > (water_radius + 0.15)
	else:
		is_in_water = false

	if surface_system == null:
		current_surface = SurfaceSys.SurfaceType.WATER if is_in_water else SurfaceSys.SurfaceType.GRASS
		return

	var space_state := get_world_3d().direct_space_state
	var query := PhysicsRayQueryParameters3D.create(global_position, foot_pos - up * 0.45)
	query.exclude = [self]
	var hit := space_state.intersect_ray(query)

	if not hit.is_empty():
		current_surface = surface_system.detect_surface(
			foot_pos,
			hit.collider,
			int(hit.get("face_index", -1))
		)
	elif is_in_water:
		current_surface = SurfaceSys.SurfaceType.WATER
