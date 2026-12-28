extends CanvasLayer

## Attach to PaniniPostProcess (CanvasLayer).
## Camera path and ColorRect path match the current SphereWorld level.tscn.
## The camera's original FOV is treated as the intended output FOV. While
## Panini is visible, the controller widens the rendered camera frustum so the
## post-process never has to sample outside the source image.

@export var camera_path: NodePath = NodePath("../Player/Head/Camera3D")
@export var screen_rect_path: NodePath = NodePath("PaniniScreen")

var _camera: Camera3D
var _screen_rect: ColorRect
var _target_fov_degrees: float = 100.0
var _last_aspect: float = -1.0
var _last_amount: float = -1.0
var _last_zoom: float = -1.0
var _last_enabled: bool = false


func _ready() -> void:
	_camera = get_node_or_null(camera_path) as Camera3D
	_screen_rect = get_node_or_null(screen_rect_path) as ColorRect
	if _camera == null:
		push_error("[Panini] Camera not found at '%s'." % camera_path)
		set_process(false)
		return
	if _screen_rect == null:
		push_error("[Panini] Screen ColorRect not found at '%s'." % screen_rect_path)
		set_process(false)
		return

	_target_fov_degrees = _camera.fov
	set_process(true)
	_update_camera_fov(true)


func _process(_delta: float) -> void:
	_update_camera_fov(false)


func _update_camera_fov(force: bool) -> void:
	if not is_instance_valid(_camera) or not is_instance_valid(_screen_rect):
		return

	var material := _screen_rect.material as ShaderMaterial
	if material == null:
		return

	var viewport_size := get_viewport().get_visible_rect().size
	if viewport_size.y <= 0.0:
		return
	var aspect := viewport_size.x / viewport_size.y
	var amount := maxf(float(material.get_shader_parameter("panini_amount")), 0.0)
	var zoom := maxf(float(material.get_shader_parameter("zoom_compensation")), 0.001)
	var enabled := visible and _screen_rect.visible

	var parameters_unchanged := (
		enabled == _last_enabled
		and is_equal_approx(aspect, _last_aspect)
		and is_equal_approx(amount, _last_amount)
		and is_equal_approx(zoom, _last_zoom)
	)
	if not force and parameters_unchanged:
		return

	_last_enabled = enabled
	_last_aspect = aspect
	_last_amount = amount
	_last_zoom = zoom

	material.set_shader_parameter("target_vertical_fov_degrees", _target_fov_degrees)

	if not enabled:
		_camera.fov = _target_fov_degrees
		return

	if _camera.keep_aspect != Camera3D.KEEP_HEIGHT:
		push_warning("[Panini] Camera3D should use KEEP_HEIGHT for the current vertical-FOV mapping.")

	var target_tan_v := tan(deg_to_rad(_target_fov_degrees) * 0.5) * zoom
	var target_tan_h := target_tan_v * aspect
	var cos_edge := 1.0 / sqrt(1.0 + target_tan_h * target_tan_h)
	var edge_scale := (amount + 1.0) / maxf(amount + cos_edge, 0.000001)
	var source_tan_v := target_tan_v / maxf(edge_scale * cos_edge, 0.000001)
	var source_fov := rad_to_deg(2.0 * atan(source_tan_v))

	if source_fov >= 178.0:
		push_warning("[Panini] Required source FOV %.2f exceeds the safe perspective range; clamping to 178 degrees." % source_fov)
		_camera.fov = 178.0
	else:
		_camera.fov = source_fov
