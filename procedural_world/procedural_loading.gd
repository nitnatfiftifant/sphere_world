class_name ProceduralLoadingOverlay
extends CanvasLayer

## Полноэкранный экран загрузки, блокирующий старт игры до полного завершения
## генерации ландшафта, коллизий и леса.

@export var planet: Node3D
@export var trees: Node3D
@export var player_node: Node3D

var _world_ready: bool = false
var _trees_ready: bool = false
var _bg: ColorRect
var _title_label: Label
var _status_label: Label
var _progress_bar: ProgressBar


func _ready() -> void:
	layer = 100
	visible = true
	_build_ui()

	if planet == null and get_parent() != null:
		planet = get_parent().get_node_or_null("ProceduralPlanet") as Node3D
	if trees == null and get_parent() != null:
		trees = get_parent().get_node_or_null("ProceduralTrees") as Node3D
	if player_node == null and get_parent() != null:
		player_node = get_parent().get_node_or_null("Player") as Node3D

	if player_node != null:
		player_node.set_physics_process(false)
		player_node.set_process(false)
		player_node.set_process_input(false)
		player_node.set_process_unhandled_input(false)

	if planet != null and planet.has_signal("world_generated"):
		planet.connect("world_generated", _on_world_generated)
	else:
		_world_ready = true

	if trees != null and trees.has_signal("trees_generated"):
		trees.connect("trees_generated", _on_trees_generated)
	else:
		_trees_ready = true


func _build_ui() -> void:
	_bg = ColorRect.new()
	_bg.color = Color(0.05, 0.06, 0.08, 1.0)
	_bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	_bg.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(_bg)

	var center := CenterContainer.new()
	center.set_anchors_preset(Control.PRESET_FULL_RECT)
	_bg.add_child(center)

	var vbox := VBoxContainer.new()
	vbox.custom_minimum_size = Vector2(380, 0)
	vbox.add_theme_constant_override("separation", 12)
	center.add_child(vbox)

	_title_label = Label.new()
	_title_label.text = "ГЕНЕРАЦИЯ МИРА"
	_title_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_title_label.add_theme_font_size_override("font_size", 24)
	vbox.add_child(_title_label)

	_progress_bar = ProgressBar.new()
	_progress_bar.min_value = 0.0
	_progress_bar.max_value = 100.0
	_progress_bar.value = 0.0
	_progress_bar.custom_minimum_size = Vector2(380, 22)
	vbox.add_child(_progress_bar)

	_status_label = Label.new()
	_status_label.text = "Построение ландшафта..."
	_status_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_status_label.add_theme_font_size_override("font_size", 14)
	_status_label.modulate = Color(0.75, 0.80, 0.88, 1.0)
	vbox.add_child(_status_label)


func _process(_delta: float) -> void:
	if not visible:
		return
	if not _world_ready and planet != null and planet.has_method("get_generation_progress"):
		var p: float = float(planet.call("get_generation_progress"))
		_progress_bar.value = p * 75.0
	elif _world_ready and not _trees_ready:
		_progress_bar.value = lerpf(_progress_bar.value, 95.0, 0.08)


func _on_world_generated() -> void:
	_world_ready = true
	_progress_bar.value = 78.0
	_status_label.text = "Высадка леса..."
	_try_finish()


func _on_trees_generated() -> void:
	_trees_ready = true
	_progress_bar.value = 100.0
	_status_label.text = "Готово!"
	_try_finish()


func _try_finish() -> void:
	if not (_world_ready and _trees_ready):
		return
	if player_node != null:
		player_node.set_physics_process(true)
		player_node.set_process(true)
		player_node.set_process_input(true)
		player_node.set_process_unhandled_input(true)
	visible = false
	set_process(false)
