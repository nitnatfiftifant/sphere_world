extends Node3D

@export var rotation_speed: Vector3 = Vector3(0.01, 0.02, 0.03)


func _process(delta: float) -> void:
	rotate_x(delta * rotation_speed.x)
	rotate_y(delta * rotation_speed.y)
	rotate_z(delta * rotation_speed.z)
