class_name LocalGradingController
extends ColorRect

## Плавно меняет плёночную цветокоррекцию (локальный грейдинг) в зависимости от
## региона/биома и высоты, в которых находится игрок.

@export var planet: Node3D
@export var player_node: Node3D
@export var blend_speed: float = 2.5

var _mat: ShaderMaterial
var _cur_sat: float = 0.84
var _cur_con: float = 1.08
var _cur_shadow: Color = Color(0.04, 0.05, 0.07)
var _cur_tint: Color = Color(1.0, 1.0, 1.0)


func _ready() -> void:
	_mat = material as ShaderMaterial
	if planet == null and get_parent() != null and get_parent().get_parent() != null:
		planet = get_parent().get_parent().get_node_or_null("ProceduralPlanet") as Node3D
	if player_node == null and get_parent() != null and get_parent().get_parent() != null:
		player_node = get_parent().get_parent().get_node_or_null("Player") as Node3D


func _process(delta: float) -> void:
	if _mat == null or planet == null or player_node == null:
		return
	if not planet.has_method("get_climate_at"):
		return

	var pos := player_node.global_position
	var r := pos.length()
	if r < 1.0:
		return
	var dir := pos / r
	var base_r: float = float(planet.get("base_radius")) if planet.get("base_radius") != null else 500.0
	var altitude := base_r - r
	var climate: Vector2 = planet.call("get_climate_at", dir)
	var moisture := climate.x
	var temp := climate.y

	var target_sat := 0.84
	var target_con := 1.08
	var target_shadow := Color(0.04, 0.05, 0.07)
	var target_tint := Color(1.0, 1.0, 1.0)

	if altitude > 26.0 or temp < 0.38:
		# Высокогорье / холодная зона: стальной, выцветший холодный оттенок
		target_sat = 0.72
		target_con = 1.12
		target_shadow = Color(0.04, 0.05, 0.09)
		target_tint = Color(0.95, 0.98, 1.03)
	elif temp > 0.56 and moisture < 0.48:
		# Сухая степь / полуденный жар: пыльная тёплая сепия
		target_sat = 0.82
		target_con = 1.10
		target_shadow = Color(0.05, 0.04, 0.03)
		target_tint = Color(1.03, 0.99, 0.91)
	elif moisture > 0.58:
		# Влажный лес / болото: приглушённый глубокий болотно-хвойный тон
		target_sat = 0.78
		target_con = 1.09
		target_shadow = Color(0.03, 0.05, 0.05)
		target_tint = Color(0.94, 0.99, 0.96)

	var t := clampf(delta * blend_speed, 0.0, 1.0)
	_cur_sat = lerpf(_cur_sat, target_sat, t)
	_cur_con = lerpf(_cur_con, target_con, t)
	_cur_shadow = _cur_shadow.lerp(target_shadow, t)
	_cur_tint = _cur_tint.lerp(target_tint, t)

	_mat.set_shader_parameter("saturation", _cur_sat)
	_mat.set_shader_parameter("contrast", _cur_con)
	_mat.set_shader_parameter("shadow_tint", Vector3(_cur_shadow.r, _cur_shadow.g, _cur_shadow.b))
	_mat.set_shader_parameter("local_tint", Vector3(_cur_tint.r, _cur_tint.g, _cur_tint.b))
