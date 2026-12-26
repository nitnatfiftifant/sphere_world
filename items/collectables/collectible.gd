class_name Collectible extends Area3D

## Подбираемый предмет в мире. Автоматически подбирается при входе игрока в зону.

@export var item_data: ItemData
@export var quantity: int = 1

@export_group("Визуал и звук")
@export var float_speed: float = 1.5
@export var float_amplitude: float = 0.2

var _initial_y: float = 0.0
var _time: float = 0.0

func _ready() -> void:
	if item_data == null:
		push_warning("Collectible: item_data не назначен!")
		queue_free()
		return
	
	_initial_y = global_position.y
	# Автоматический подбор при входе в зону
	body_entered.connect(_on_body_entered)

func _process(delta: float) -> void:
	# Простая анимация парения (если есть MeshInstance3D)
	_time += delta
	if has_node("MeshInstance3D"):
		$MeshInstance3D.position.y = sin(_time * float_speed) * float_amplitude
		$MeshInstance3D.rotate_y(delta * 1.5)

func _on_body_entered(body: Node3D) -> void:
	# Проверяем, что это игрок (у вас он добавляется в группу "player" в character_controller.gd)
	if body.is_in_group("player"):
		var sheet = body.get_node_or_null("CharacterSheet")
		if sheet != null and sheet.has_method("apply_collectible"):
			if sheet.apply_collectible(item_data, quantity):
				# Успешный подбор
				_play_pickup_effect()
				queue_free()
			else:
				# Инвентарь полон или перевес (можно добавить звук ошибки)
				pass

func _play_pickup_effect() -> void:
	# Здесь можно добавить звук подбора или частицы
	# Например: $AudioStreamPlayer3D.play()
	pass
