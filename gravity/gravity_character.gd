@tool
class_name GravityCharacter extends CharacterBody3D

@export var planet: Node3D
@export var gravity_strength := 9.8
@export var reference_radius := 500.0
@export var align_speed := 10.0

# "Кнопка" в инспекторе — ставим чекбокс, он сразу сбрасывается
@export var align_to_surface: bool = false:
	set(v):
		if v and Engine.is_editor_hint() and planet:
			_editor_align()
		align_to_surface = false  # сразу сбрасываем, ведёт себя как кнопка


func _get_gravity() -> float:
	if not planet:
		return gravity_strength
	var dist := global_position.distance_to(planet.global_position)
	if dist < 0.01:
		return gravity_strength
	# Чем ближе к центру (dist меньше), тем сильнее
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
	var current_basis := global_transform.basis
	var current_up := current_basis.y.normalized()
	
	# Если отклонение минимально, не делаем ничего (экономим ресурсы и избегаем микро-дрожания)
	if current_up.dot(target_up) > 0.9999:
		return
	
	# Находим ось вращения (горизонтальная ось, вокруг которой нужно наклонить персонажа)
	var axis := current_up.cross(target_up).normalized()
	
	# Если ось вырождена (смотрим прямо в центр или от центра), пропускаем
	if axis.length_squared() < 0.001:
		return
		
	var angle := acos(clamp(current_up.dot(target_up), -1.0, 1.0))
	
	# Создаем кватернион кратчайшего поворота от текущего UP к целевому UP
	var q := Quaternion(axis, angle)
	
	# Вычисляем целевой базис
	var target_basis := (Basis(q) * current_basis).orthonormalized()
	
	# ПЛАВНО интерполируем текущий базис к целевому.
	# slerp корректно обрабатывает вращение, не ломая локальный pitch камеры, 
	# так как камера является дочерним объектом и сохраняет свой локальный поворот относительно тела.
	global_transform.basis = current_basis.slerp(target_basis, clampf(align_speed * delta, 0.0, 1.0))


# Вызывается из инспектора — мгновенно выравнивает по поверхности
func _editor_align() -> void:
	var up := _get_up()
	var q := Quaternion(global_transform.basis.y, up)
	global_transform.basis = Basis(q) * global_transform.basis
