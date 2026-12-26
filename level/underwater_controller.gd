extends ColorRect

## Плавно управляет подводным пост-эффектом по глубине погружения камеры ниже радиуса воды.

@export var planet: Node3D
@export var water_radius: float = 502.5
@export var fade_depth: float = 1.0
@export var surface_offset: float = 0.65

var _mat: ShaderMaterial


func _ready() -> void:
	visible = false
	_mat = material as ShaderMaterial
	if planet == null and get_tree().current_scene != null:
		planet = get_tree().current_scene


func _process(_delta: float) -> void:
	var cam := get_viewport().get_camera_3d()
	if cam == null or planet == null:
		visible = false
		return

	var dist := cam.global_position.distance_to(planet.global_position)
	var depth := dist - water_radius + surface_offset
	var submerge := clampf(depth / maxf(fade_depth, 0.01), 0.0, 1.0)

	if submerge <= 0.001:
		visible = false
	else:
		visible = true
		if _mat != null:
			_mat.set_shader_parameter("submerge_amount", submerge)
