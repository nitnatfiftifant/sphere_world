@tool
class_name GravityCharacter extends CharacterBody3D

@export var planet: Node3D
@export var gravity_strength := 9.8
@export var reference_radius := 500.0
@export var align_speed := 10.0

# Inspector button: enable once to align, then reset automatically.
@export var align_to_surface: bool = false:
	set(v):
		if v and Engine.is_editor_hint() and planet:
			_editor_align()
		align_to_surface = false


func _get_gravity() -> float:
	if not planet:
		return gravity_strength

	var dist := global_position.distance_to(planet.global_position)
	if dist < 0.01:
		return gravity_strength

	# Gravity gets stronger closer to the planet center.
	return gravity_strength * (reference_radius / max(dist, reference_radius * 0.1))


func _get_up() -> Vector3:
	if not planet:
		return Vector3.UP
	return (planet.global_position - global_position).normalized()


func _physics_process(delta: float) -> void:
	if Engine.is_editor_hint():
		return

	var up := _get_up()
	velocity += -up * _get_gravity() * delta
	up_direction = up
	move_and_slide()
	_align_to_up(up, delta)


func _align_to_up(target_up: Vector3, delta: float) -> void:
	if target_up.length_squared() < 0.000001:
		return

	target_up = target_up.normalized()

	# Work from an orthonormal basis. Older versions of this function used
	# target_up.cross(new_forward) for the right axis, which creates a
	# left-handed (mirrored) basis. Repair that case before making a quaternion.
	var current_basis := global_transform.basis.orthonormalized()
	if current_basis.determinant() < 0.0:
		current_basis.x = -current_basis.x
		global_transform.basis = current_basis

	var current_up := current_basis.y.normalized()
	var up_dot := current_up.dot(target_up)
	if up_dot > 0.99999:
		return

	# Preserve heading while projecting it onto the tangent plane of the planet.
	var forward := -current_basis.z
	forward -= target_up * forward.dot(target_up)

	# Looking almost parallel to the new up vector makes the projection degenerate.
	# Select a stable reference axis in that rare case.
	if forward.length_squared() < 0.000001:
		var reference_axis := Vector3.FORWARD
		if absf(target_up.dot(reference_axis)) > 0.95:
			reference_axis = Vector3.RIGHT
		forward = reference_axis - target_up * reference_axis.dot(target_up)

	forward = forward.normalized()

	# Right = forward x up. This order is important:
	# with forward = -Z and up = +Y, right must be +X.
	var right := forward.cross(target_up)
	if right.length_squared() < 0.000001:
		return
	right = right.normalized()

	# Recompute forward to remove accumulated numerical error.
	forward = target_up.cross(right).normalized()

	# Columns are local right, up, and backward (-forward).
	# This basis has a positive determinant and is safe for quaternion slerp.
	var target_basis := Basis(right, target_up, -forward).orthonormalized()

	var current_q := current_basis.get_rotation_quaternion()
	var target_q := target_basis.get_rotation_quaternion()
	var weight := clampf(align_speed * delta, 0.0, 1.0)
	global_transform.basis = Basis(current_q.slerp(target_q, weight)).orthonormalized()


# Immediate alignment button for the editor.
func _editor_align() -> void:
	var up := _get_up()
	if up.length_squared() < 0.000001:
		return
	_align_to_up(up, 1.0)
