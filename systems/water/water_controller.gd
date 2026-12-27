class_name SWWaterController
extends Node

## Player-side camera water detection and hard-switched underwater overlay.
## Water movement remains outside this component for now.

const WATER_AREA_COLLISION_LAYER: int = 1 << 19

@export var camera_path: NodePath = NodePath("../Head/Camera3D")
@export_range(0.001, 0.03, 0.001) var camera_probe_radius: float = 0.004
@export var debug_transitions: bool = true

signal camera_entered_water(water_area: Area3D)
signal camera_exited_water(water_area: Area3D)

var is_camera_underwater: bool = false

var _character: CharacterController
var _camera: Camera3D
var _camera_probe: Area3D
var _overlay: ColorRect
var _overlay_material: ShaderMaterial
var _overlapping_water_areas: Dictionary = {}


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

	_overlay = get_node_or_null("UnderwaterOverlay/ColorRect") as ColorRect
	if _overlay == null:
		push_error("[SWWaterController] UnderwaterOverlay/ColorRect is missing.")
		set_physics_process(false)
		return

	var source_material := _overlay.material as ShaderMaterial
	if source_material == null:
		push_error("[SWWaterController] Underwater ColorRect has no ShaderMaterial.")
		set_physics_process(false)
		return

	_overlay_material = source_material.duplicate(true) as ShaderMaterial
	_overlay.material = _overlay_material
	_overlay.visible = false

	_create_camera_probe()
	set_physics_process(true)
	print("[SWWaterController] Ready. Camera probe attached to '%s'." % _camera.get_path())


func _create_camera_probe() -> void:
	_camera_probe = Area3D.new()
	_camera_probe.name = "CameraWaterProbe"
	_camera_probe.collision_layer = 0
	_camera_probe.collision_mask = WATER_AREA_COLLISION_LAYER
	_camera_probe.monitoring = true
	_camera_probe.monitorable = false

	var probe_shape := CollisionShape3D.new()
	probe_shape.name = "ProbeShape"
	var sphere := SphereShape3D.new()
	sphere.radius = maxf(camera_probe_radius, 0.001)
	probe_shape.shape = sphere
	_camera_probe.add_child(probe_shape)

	_camera_probe.area_entered.connect(_on_camera_probe_area_entered)
	_camera_probe.area_exited.connect(_on_camera_probe_area_exited)
	_camera.add_child(_camera_probe)
	_camera_probe.position = Vector3.ZERO


func _physics_process(_delta: float) -> void:
	if _camera_probe == null or not is_instance_valid(_camera_probe):
		return

	# Full overlap refresh also handles spawning already inside a WaterBody and
	# avoids stale state when several WaterBodies overlap.
	var current_areas: Dictionary = {}
	var first_area: Area3D
	for area in _camera_probe.get_overlapping_areas():
		if _is_water_area(area):
			current_areas[area.get_instance_id()] = weakref(area)
			if first_area == null:
				first_area = area

	_overlapping_water_areas = current_areas
	_set_camera_underwater(not _overlapping_water_areas.is_empty(), first_area)


func _on_camera_probe_area_entered(area: Area3D) -> void:
	if not _is_water_area(area):
		return
	_overlapping_water_areas[area.get_instance_id()] = weakref(area)
	_set_camera_underwater(true, area)


func _on_camera_probe_area_exited(area: Area3D) -> void:
	if not is_instance_valid(area) or not area.is_in_group("water_areas"):
		return
	_overlapping_water_areas.erase(area.get_instance_id())
	_refresh_camera_underwater_state(area)


func _is_water_area(area: Area3D) -> bool:
	return is_instance_valid(area) and area.is_in_group("water_areas")


func _refresh_camera_underwater_state(source_area: Area3D = null) -> void:
	for area_id in _overlapping_water_areas.keys():
		var area_ref: WeakRef = _overlapping_water_areas[area_id]
		var area := area_ref.get_ref() as Area3D
		if area == null or not is_instance_valid(area):
			_overlapping_water_areas.erase(area_id)
	_set_camera_underwater(not _overlapping_water_areas.is_empty(), source_area)


func _set_camera_underwater(value: bool, source_area: Area3D = null) -> void:
	if is_camera_underwater == value:
		return

	is_camera_underwater = value
	_character.is_camera_underwater = value
	_overlay.visible = value

	if value:
		if debug_transitions:
			print("[SWWaterController] Camera entered '%s' at %s." % [source_area.name if source_area != null else "WaterArea", _camera.global_position])
		camera_entered_water.emit(source_area)
	else:
		if debug_transitions:
			print("[SWWaterController] Camera exited water at %s." % _camera.global_position)
		camera_exited_water.emit(source_area)
