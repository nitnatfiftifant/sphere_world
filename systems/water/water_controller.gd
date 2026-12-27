extends Node

## Player-side water detection and underwater screen effect.
## Detection uses Godot Area3D overlap tracking, not direct point queries.

const WATER_AREA_LAYER: int = 1 << 19 # Physics layer 20.
const UNDERWATER_MATERIAL: ShaderMaterial = preload(
	"res://systems/water/materials/underwater_post_process_material.tres"
)

@export var camera_path: NodePath = NodePath("../Head/Camera3D")
@export_range(0.01, 0.2, 0.005) var camera_probe_radius: float = 0.05
@export var debug_transitions: bool = true
@export var debug_force_underwater: bool = false

signal camera_entered_water(water_area: Area3D)
signal camera_exited_water(water_area: Area3D)

var is_camera_underwater: bool = false

var _character: CharacterController
var _camera: Camera3D
var _camera_probe: Area3D
var _overlay_layer: CanvasLayer
var _overlay: ColorRect
var _overlay_material: ShaderMaterial
var _active_water_area: Area3D
var _reported_water_body_count: bool = false


func _ready() -> void:
	_character = get_parent() as CharacterController
	if _character == null:
		push_error("[SWWaterController] Parent '%s' is not a CharacterController." % get_parent())
		set_physics_process(false)
		return

	_camera = get_node_or_null(camera_path) as Camera3D
	if _camera == null:
		push_error("[SWWaterController] Camera not found at '%s'." % camera_path)
		set_physics_process(false)
		return

	_create_overlay()
	_create_camera_probe()
	_character.is_camera_underwater = false
	set_physics_process(true)
	print("[SWWaterController] Ready. Camera=%s | probe_radius=%.3f | mask=%d." % [
		_camera.get_path(), camera_probe_radius, _camera_probe.collision_mask
	])
	print("[SWWaterController] Press F9 to force-toggle the screen effect for visual testing.")


func _create_overlay() -> void:
	_overlay_layer = get_node_or_null("UnderwaterOverlay") as CanvasLayer
	if _overlay_layer == null:
		_overlay_layer = CanvasLayer.new()
		_overlay_layer.name = "UnderwaterOverlay"
		add_child(_overlay_layer)
	_overlay_layer.layer = 127

	# The level already has Panini and PSX screen-reading shaders. Explicitly
	# refresh the back buffer here so this effect samples their final output.
	var back_buffer := _overlay_layer.get_node_or_null("UnderwaterBackBufferCopy") as BackBufferCopy
	if back_buffer == null:
		back_buffer = BackBufferCopy.new()
		back_buffer.name = "UnderwaterBackBufferCopy"
		_overlay_layer.add_child(back_buffer)
	back_buffer.copy_mode = BackBufferCopy.COPY_MODE_VIEWPORT
	back_buffer.z_index = 0

	_overlay = _overlay_layer.get_node_or_null("ColorRect") as ColorRect
	if _overlay == null:
		_overlay = ColorRect.new()
		_overlay.name = "ColorRect"
		_overlay_layer.add_child(_overlay)
	_overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_overlay.color = Color.WHITE
	_overlay.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_overlay.z_index = 1

	var source_material := _overlay.material as ShaderMaterial
	if source_material == null:
		source_material = UNDERWATER_MATERIAL
	_overlay_material = source_material.duplicate(true) as ShaderMaterial
	_overlay.material = _overlay_material
	_overlay.visible = false


func _create_camera_probe() -> void:
	_camera_probe = Area3D.new()
	_camera_probe.name = "CameraWaterProbe"
	_camera_probe.collision_layer = 0
	_camera_probe.collision_mask = WATER_AREA_LAYER
	_camera_probe.monitoring = true
	_camera_probe.monitorable = false

	var probe_shape := CollisionShape3D.new()
	probe_shape.name = "ProbeShape"
	var sphere := SphereShape3D.new()
	sphere.radius = camera_probe_radius
	probe_shape.shape = sphere
	_camera_probe.add_child(probe_shape)
	_camera_probe.area_entered.connect(_on_probe_area_entered)
	_camera_probe.area_exited.connect(_on_probe_area_exited)
	_camera.add_child(_camera_probe)
	_camera_probe.position = Vector3.ZERO


func _input(event: InputEvent) -> void:
	if event is InputEventKey:
		var key_event := event as InputEventKey
		if key_event.pressed and not key_event.echo and key_event.keycode == KEY_F9:
			debug_force_underwater = not debug_force_underwater
			print("[SWWaterController] debug_force_underwater=%s" % str(debug_force_underwater))


func _physics_process(_delta: float) -> void:
	if not _reported_water_body_count:
		var body_count := get_tree().get_nodes_in_group("water_bodies").size()
		if body_count > 0:
			print("[SWWaterController] WaterBody runtime(s) detected: %d." % body_count)
			_reported_water_body_count = true

	if _camera_probe == null or not is_instance_valid(_camera_probe):
		return

	var first_area: Area3D
	for area in _camera_probe.get_overlapping_areas():
		if is_instance_valid(area) and area.is_in_group("water_areas"):
			first_area = area
			break

	_set_camera_underwater(debug_force_underwater or first_area != null, first_area)


func _on_probe_area_entered(area: Area3D) -> void:
	if is_instance_valid(area) and area.is_in_group("water_areas"):
		_set_camera_underwater(true, area)


func _on_probe_area_exited(area: Area3D) -> void:
	if not is_instance_valid(area) or not area.is_in_group("water_areas"):
		return
	# Let Area3D update its overlap list before selecting another overlapping body.
	_refresh_camera_state.call_deferred()


func _refresh_camera_state() -> void:
	if _camera_probe == null or not is_instance_valid(_camera_probe):
		return
	var first_area: Area3D
	for area in _camera_probe.get_overlapping_areas():
		if is_instance_valid(area) and area.is_in_group("water_areas"):
			first_area = area
			break
	_set_camera_underwater(debug_force_underwater or first_area != null, first_area)


func _set_camera_underwater(value: bool, source_area: Area3D = null) -> void:
	var changed := is_camera_underwater != value
	var area_changed := _active_water_area != source_area
	if not changed and not area_changed:
		return

	var previous_area := _active_water_area
	is_camera_underwater = value
	_active_water_area = source_area if value else null
	_character.is_camera_underwater = value
	_overlay.visible = value

	if changed and value:
		if debug_transitions:
			print("[SWWaterController] Camera entered WaterArea at %s." % _camera.global_position)
		camera_entered_water.emit(source_area)
	elif changed and not value:
		if debug_transitions:
			print("[SWWaterController] Camera exited WaterArea at %s." % _camera.global_position)
		camera_exited_water.emit(previous_area)
