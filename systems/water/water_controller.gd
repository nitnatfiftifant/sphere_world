class_name SWWaterController
extends Node

## Checks the camera position against registered WaterBody convex volumes.
## No tiny Area3D probe is attached to the camera: PhysicsDirectSpaceState is
## queried at the camera's actual world position instead.

const UNDERWATER_MATERIAL: ShaderMaterial = preload(
	"res://systems/water/materials/underwater_post_process_material.tres"
)

@export var camera_path: NodePath = NodePath("../Head/Camera3D")
@export var debug_transitions: bool = true
@export var debug_force_underwater: bool = false

signal camera_entered_water(water_area: Area3D)
signal camera_exited_water(water_area: Area3D)

var is_camera_underwater: bool = false

var _character: CharacterController
var _camera: Camera3D
var _overlay: ColorRect
var _overlay_layer: CanvasLayer
var _overlay_material: ShaderMaterial
var _active_water_area: Area3D
var _reported_water_body_count: bool = false


func _ready() -> void:
	_character = get_parent() as CharacterController
	if _character == null:
		push_error("[SWWaterController] Parent must inherit CharacterController.")
		set_physics_process(false)
		return

	_camera = get_node_or_null(camera_path) as Camera3D
	if _camera == null:
		push_error("[SWWaterController] Camera not found at '%s'." % camera_path)
		set_physics_process(false)
		return

	_ensure_overlay()
	if _overlay == null:
		push_error("[SWWaterController] Could not create the underwater overlay.")
		set_physics_process(false)
		return

	var source_material := _overlay.material as ShaderMaterial
	if source_material == null:
		source_material = UNDERWATER_MATERIAL
	_overlay_material = source_material.duplicate(true) as ShaderMaterial
	_overlay.material = _overlay_material
	_overlay.visible = false

	_character.is_camera_underwater = false
	set_physics_process(true)
	print("[SWWaterController] Ready. Camera='%s'." % _camera.get_path())


func _ensure_overlay() -> void:
	_overlay_layer = get_node_or_null("UnderwaterOverlay") as CanvasLayer
	if _overlay_layer == null:
		_overlay_layer = CanvasLayer.new()
		_overlay_layer.name = "UnderwaterOverlay"
		add_child(_overlay_layer)

	# Put the effect above ordinary HUD CanvasLayers.
	_overlay_layer.layer = 127

	_overlay = _overlay_layer.get_node_or_null("ColorRect") as ColorRect
	if _overlay == null:
		_overlay = ColorRect.new()
		_overlay.name = "ColorRect"
		_overlay_layer.add_child(_overlay)

	_overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_overlay.color = Color.WHITE
	_overlay.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_overlay.z_index = 127

	if _overlay.material == null:
		_overlay.material = UNDERWATER_MATERIAL


func _physics_process(_delta: float) -> void:
	if not _reported_water_body_count:
		var body_count := get_tree().get_nodes_in_group("water_bodies").size()
		if body_count > 0:
			print("[SWWaterController] WaterBody runtime(s) detected: %d." % body_count)
			_reported_water_body_count = true
	var found_area := _find_camera_water_area()
	var should_be_underwater := debug_force_underwater or found_area != null
	_set_camera_underwater(should_be_underwater, found_area)


func _find_camera_water_area() -> Area3D:
	if _camera == null or not is_instance_valid(_camera):
		return null

	for water_body in get_tree().get_nodes_in_group("water_bodies"):
		if not is_instance_valid(water_body):
			continue
		if not water_body.has_method("is_point_inside_water"):
			continue
		if not bool(water_body.call("is_point_inside_water", _camera.global_position)):
			continue

		var area := water_body.get("water_area") as Area3D
		if area != null and is_instance_valid(area):
			return area
		return null

	return null


func _set_camera_underwater(value: bool, source_area: Area3D = null) -> void:
	if is_camera_underwater == value and _active_water_area == source_area:
		return

	var was_underwater := is_camera_underwater
	is_camera_underwater = value
	_active_water_area = source_area if value else null
	_character.is_camera_underwater = value
	_overlay.visible = value

	if value and not was_underwater:
		if debug_transitions:
			print(
				"[SWWaterController] Camera entered '%s' at %s." % [
					source_area.name if source_area != null else "WaterArea",
					_camera.global_position
				]
			)
		camera_entered_water.emit(source_area)
	elif not value and was_underwater:
		if debug_transitions:
			print("[SWWaterController] Camera exited water at %s." % _camera.global_position)
		camera_exited_water.emit(source_area)
