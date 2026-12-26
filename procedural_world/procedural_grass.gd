class_name ProceduralGrass
extends MultiMeshInstance3D

## Динамический стриминг объёмной 3D-травы вокруг игрока на поверхности полой сферы.
## Трава избегает воды, крутых скал, глубокого снега и дорог, и окрашивается под биом.

const GRASS_SHADER := preload("res://assets/shaders/grass_wind.gdshader")
const PlanetScript := preload("res://procedural_world/procedural_planet.gd")

@export var planet: Node3D
@export var player_node: Node3D
@export var grass_radius: float = 46.0
@export var grid_step: float = 1.15
@export var max_instances: int = 7500
@export var blade_height_min: float = 0.55
@export var blade_height_max: float = 1.15

var _last_update_pos: Vector3 = Vector3(1e9, 1e9, 1e9)
var _planet_ready: bool = false
var _mat: ShaderMaterial


func _ready() -> void:
	if planet == null and get_parent() != null:
		planet = get_parent().get_node_or_null("ProceduralPlanet") as Node3D
	if player_node == null:
		player_node = get_tree().get_first_node_in_group("player") as Node3D
		if player_node == null and get_parent() != null:
			player_node = get_parent().get_node_or_null("Player") as Node3D

	cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_setup_multimesh()

	if planet != null and planet.has_signal("world_generated"):
		planet.connect("world_generated", _on_world_generated)


func _on_world_generated() -> void:
	_planet_ready = true
	_last_update_pos = Vector3(1e9, 1e9, 1e9)
	if player_node != null:
		_rebuild_around(player_node.global_position)


func _setup_multimesh() -> void:
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_custom_data = true
	mm.instance_count = max_instances
	mm.visible_instance_count = 0
	mm.mesh = _build_tuft_mesh()
	multimesh = mm

	_mat = ShaderMaterial.new()
	_mat.shader = GRASS_SHADER
	_mat.set_shader_parameter("fade_start", grass_radius * 0.70)
	_mat.set_shader_parameter("fade_end", grass_radius)
	material_override = _mat


func _build_tuft_mesh() -> ArrayMesh:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)

	# 3 скрещённых сужающихся пучка травы
	var angles := [0.0, PI / 3.0, 2.0 * PI / 3.0]
	for a: float in angles:
		var dx := cos(a) * 0.28
		var dz := sin(a) * 0.28
		var top_off := Vector3(-sin(a) * 0.08, 0.0, cos(a) * 0.08)

		var b0 := Vector3(-dx, 0.0, -dz)
		var b1 := Vector3(dx, 0.0, dz)
		var m0 := Vector3(-dx * 0.65, 0.52, -dz * 0.65) + top_off * 0.4
		var m1 := Vector3(dx * 0.65, 0.52, dz * 0.65) + top_off * 0.4
		var tip := Vector3(0.0, 1.0, 0.0) + top_off

		st.add_vertex(b0); st.add_vertex(b1); st.add_vertex(m1)
		st.add_vertex(b0); st.add_vertex(m1); st.add_vertex(m0)
		st.add_vertex(m0); st.add_vertex(m1); st.add_vertex(tip)

	st.generate_normals()
	return st.commit()


func _physics_process(_delta: float) -> void:
	if not _planet_ready or player_node == null:
		return
	var p_pos := player_node.global_position
	if p_pos.distance_squared_to(_last_update_pos) < 16.0:
		return
	_rebuild_around(p_pos)


func _rebuild_around(p_pos: Vector3) -> void:
	_last_update_pos = p_pos
	var planet_inst := planet as PlanetScript
	if planet_inst == null or multimesh == null:
		return

	var p_len := p_pos.length()
	if p_len < 1.0:
		return
	var center_dir := p_pos / p_len
	var up_center := -center_dir
	var ref := Vector3.FORWARD if absf(up_center.dot(Vector3.FORWARD)) < 0.9 else Vector3.RIGHT
	var tan_x := up_center.cross(ref).normalized()
	var tan_z := up_center.cross(tan_x).normalized()

	var water_limit: float = planet_inst.water_radius - 1.2
	var base_r: float = planet_inst.base_radius
	var steps := int(grass_radius / grid_step)
	var r_sq := grass_radius * grass_radius
	var count := 0

	var snap_x := floorf(p_pos.dot(tan_x) / grid_step) * grid_step
	var snap_z := floorf(p_pos.dot(tan_z) / grid_step) * grid_step
	var origin_on_tan := tan_x * snap_x + tan_z * snap_z + center_dir * p_len

	for gz in range(-steps, steps + 1):
		for gx in range(-steps, steps + 1):
			if count >= max_instances:
				break
			var wx := float(gx) * grid_step
			var wz := float(gz) * grid_step
			if wx * wx + wz * wz > r_sq:
				continue

			# Детерминированный джиттер по мировым координатам, чтобы трава не «плыла» при движении
			var cell_x := floori((snap_x + wx) / grid_step)
			var cell_z := floori((snap_z + wz) / grid_step)
			var h1 := fposmod(sin(float(cell_x) * 12.9898 + float(cell_z) * 78.233) * 43758.5453, 1.0)
			var h2 := fposmod(sin(float(cell_x) * 39.346 + float(cell_z) * 11.135) * 24634.6345, 1.0)

			var sample_pos := origin_on_tan + tan_x * (wx + (h1 - 0.5) * grid_step * 0.85) + tan_z * (wz + (h2 - 0.5) * grid_step * 0.85)
			var dir := sample_pos.normalized()
			var r: float = planet_inst._sample_radius(dir)
			if r >= water_limit:
				continue

			var altitude := base_r - r
			if altitude > 32.0:
				continue

			var road_w: float = planet_inst.get_road_weight(dir, r)
			if road_w > 0.12:
				continue

			var climate := planet_inst.get_climate_at(dir)
			var moisture := climate.x
			var temp := climate.y

			# Цвет травы под биом (приглушённый луг, рыжая тундра или пыльная степь)
			var col := Color(0.16, 0.28, 0.09)
			if temp > 0.55 and moisture < 0.50:
				col = Color(0.32, 0.25, 0.10) # сухая степь / ковыль
			elif moisture > 0.58 and altitude < 16.0:
				col = Color(0.24, 0.14, 0.08) # рыжая тундра / болото

			col = col * (0.82 + h1 * 0.36)

			var pos := dir * (r + 0.12) # слегка утоплено в грунт
			var up := -dir
			var fwd := Vector3.FORWARD if absf(up.dot(Vector3.FORWARD)) < 0.9 else Vector3.RIGHT
			var basis := Basis()
			basis.y = up
			basis.x = fwd.cross(up).normalized()
			basis.z = up.cross(basis.x).normalized()
			basis = basis.orthonormalized().rotated(up, h2 * TAU)

			var h_scale := lerpf(blade_height_min, blade_height_max, h1)
			var w_scale := 0.85 + h2 * 0.45
			basis = basis.scaled(Vector3(w_scale, h_scale, w_scale))

			multimesh.set_instance_transform(count, Transform3D(basis, pos))
			multimesh.set_instance_custom_data(count, Color(col.r, col.g, col.b, 1.0))
			count += 1
		if count >= max_instances:
			break

	multimesh.visible_instance_count = count
