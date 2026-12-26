@tool
extends Node3D

@export var planet: Node3D
@export var gravity_strength := 9.8
@export var align_speed := 10.0
@export var align_towards_center := true

# 🔑 Исправление: явное указание типа Callable
@export_tool_button("Align to Gravity") var _align_btn: Callable = _on_align_pressed

func _on_align_pressed() -> void:
	if planet:
		_apply_alignment()

func _get_gravity_dir() -> Vector3:
	if not planet:
		return Vector3.UP
	var dir = planet.global_position - global_position
	if not align_towards_center:
		dir = -dir
	return dir.normalized()

func _calculate_target_basis() -> Basis:
	var target_up = _get_gravity_dir()
	
	# Убираем вертикальную составляющую из текущего направления "вперёд" (Z)
	var fwd := (global_transform.basis.z - global_transform.basis.z.project(target_up)).normalized()
	
	# Вычисляем правый вектор
	var right = target_up.cross(fwd)
	if right.length() < 0.001:
		# Фоллбэк: если Z совпадает с UP, берём произвольную горизонталь
		right = Vector3(1, 0, 0).cross(target_up).normalized()
		if right.length() < 0.001:
			right = Vector3(0, 0, 1).cross(target_up).normalized()
	right = right.normalized()
	
	# Пересчитываем "вперёд" для гарантии ортогональности
	fwd = right.cross(target_up).normalized()
	
	return Basis(right, target_up, fwd)

func _apply_alignment() -> void:
	global_transform.basis = _calculate_target_basis()

func _physics_process(delta: float) -> void:
	if Engine.is_editor_hint() or not planet or align_speed <= 0.0:
		return
		
	var target = _calculate_target_basis()
	global_transform.basis = global_transform.basis.slerp(target, clamp(align_speed * delta, 0.0, 1.0))
