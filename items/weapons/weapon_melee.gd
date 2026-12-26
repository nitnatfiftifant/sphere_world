class_name WeaponMelee
extends Node3D

## Ближнее оружие в стиле King's Field:
## удержание кнопки атаки накапливает заряд (attack_2 при полном заряде, attack_1 при быстром клике).

signal attack_started(is_charged: bool)
signal hit_landed(target: Node3D, hit_position: Vector3, damage: int)

@export var weapon_config: WeaponData
@export var hit_box: Area3D
@export var hit_particles: PackedScene
@export var attack_action: StringName = &"fire"
@export var ray_reach: float = 2.5

@onready var anim: AnimationPlayer = $AnimationPlayer

var charge_value: float = 0.0
var is_attacking: bool = false
var _current_attack_is_charged: bool = false
var hit_targets: Array[Node3D] = []


func _ready() -> void:
	if anim != null:
		if not anim.animation_finished.is_connected(_on_animation_finished):
			anim.animation_finished.connect(_on_animation_finished)
		anim.play(&"idle")

	if hit_box != null:
		if not hit_box.body_entered.is_connected(_on_hit_box_body_entered):
			hit_box.body_entered.connect(_on_hit_box_body_entered)


func _process(delta: float) -> void:
	if Input.get_mouse_mode() != Input.MOUSE_MODE_CAPTURED:
		if charge_value > 0.0 or (anim != null and anim.current_animation == &"charge"):
			charge_value = 0.0
			if not is_attacking and anim != null:
				anim.play(&"idle")
		return

	if is_attacking:
		return

	var max_charge: float = weapon_config.attack_cooldown if weapon_config != null else 0.3
	var charge_spd: float = weapon_config.charge_speed if weapon_config != null else 0.5

	if Input.is_action_pressed(attack_action):
		if anim != null and anim.current_animation != &"charge":
			anim.play(&"charge")
		charge_value = minf(charge_value + delta * charge_spd, max_charge)

	if Input.is_action_just_released(attack_action):
		if charge_value > 0.0 or (anim != null and anim.current_animation == &"charge"):
			if charge_value >= max_charge:
				attack2()
			else:
				attack1()
			charge_value = 0.0


func attack1() -> void:
	is_attacking = true
	_current_attack_is_charged = false
	hit_targets.clear()
	attack_started.emit(false)

	if anim != null:
		anim.stop()
		anim.play(&"attack_1")


func attack2() -> void:
	is_attacking = true
	_current_attack_is_charged = true
	hit_targets.clear()
	attack_started.emit(true)

	if anim != null:
		anim.stop()
		anim.play(&"attack_2")


func _on_animation_finished(anim_name: StringName) -> void:
	if anim_name == &"attack_1" or anim_name == &"attack_2":
		is_attacking = false
		if anim != null:
			anim.play(&"idle")


func _on_hit_box_body_entered(body: Node3D) -> void:
	if body in hit_targets:
		return
	_process_hit(body)


func _process_hit(target: Node3D) -> void:
	hit_targets.append(target)

	var hit_data := _get_hit_data(target)
	var hit_pos: Vector3 = hit_data.get("position", target.global_position)
	var normal: Vector3 = hit_data.get("normal", Vector3.UP)

	if hit_particles != null:
		_spawn_hit_effect(hit_pos, normal)

	var damage := _apply_damage(target)
	hit_landed.emit(target, hit_pos, damage)


func _apply_damage(target: Node3D) -> int:
	if weapon_config == null:
		return 0

	var skill: Skill = weapon_config.attack2 if _current_attack_is_charged and weapon_config.attack2 != null else weapon_config.attack1
	if skill == null or skill is not AttackData:
		return 0

	var attack_data := skill as AttackData
	var final_damage := int(round(attack_data.base_damage * attack_data.damage_multiplier))

	if target.has_method("take_damage"):
		target.call("take_damage", final_damage, attack_data)
	else:
		var damage_ctrl := target.get_node_or_null("DamageController")
		if damage_ctrl != null and damage_ctrl.has_method("take_damage"):
			damage_ctrl.call("take_damage", final_damage, attack_data)

	return final_damage


func _get_hit_data(target: Node3D) -> Dictionary:
	var camera := get_viewport().get_camera_3d()
	if camera == null:
		return {}

	var space_state := get_world_3d().direct_space_state
	var ray_start := camera.global_position
	var ray_end := ray_start + (-camera.global_transform.basis.z * ray_reach)

	var query := PhysicsRayQueryParameters3D.create(ray_start, ray_end)
	if hit_box != null:
		query.collision_mask = hit_box.collision_mask
	query.exclude = [self]

	var result := space_state.intersect_ray(query)
	if result.is_empty():
		return {}

	return {
		"target": target,
		"collider": result.collider,
		"position": result.position,
		"normal": result.normal,
	}


func _spawn_hit_effect(effect_pos: Vector3, normal: Vector3) -> void:
	var instance := hit_particles.instantiate()
	if instance == null:
		return

	get_tree().current_scene.add_child(instance)
	if instance is Node3D:
		var node_3d := instance as Node3D
		node_3d.global_position = effect_pos
		var dir := normal.normalized()
		if dir.length_squared() > 0.001:
			var up_vec := Vector3.UP if absf(dir.dot(Vector3.UP)) < 0.99 else Vector3.RIGHT
			node_3d.look_at(effect_pos + dir, up_vec)

	if instance is GPUParticles3D:
		var particles := instance as GPUParticles3D
		particles.emitting = true
		particles.finished.connect(particles.queue_free)
