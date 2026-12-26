class_name ProceduralTrees
extends Node3D

## Генерирует лес (деревья и кусты) для ProceduralPlanet с учётом рек, дорог,
## гор, минимальной дистанции и ориентации строго к солнцу.

signal trees_generated

const TREE_PSX_SHADER := preload("res://assets/shaders/tree_psx.gdshader")
const PlanetScript := preload("res://procedural_world/procedural_planet.gd")

@export var planet: Node3D
@export var player_node: Node3D
@export var max_trees: int = 18000
@export var min_spacing: float = 5.0
@export var water_margin: float = 2.5
@export var max_altitude: float = 45.0
@export var scale_min: float = 0.45
@export var scale_max: float = 0.75
@export var tree_sink_depth: float = 0.45
@export var bush_sink_depth: float = 0.25
@export var bush_visibility_distance: float = 180.0

@export_group("PSX Gradient")
@export var tree_bottom_tint: Color = Color(0.24, 0.26, 0.30)
@export var tree_top_tint: Color = Color(0.95, 0.95, 0.92)

@export_group("Passable Collisions")
@export var enable_tree_collisions: bool = true
@export var collision_pool_size: int = 48
@export var collision_radius: float = 22.0
@export var trunk_radius_factor: float = 0.045
@export var min_collider_tree_scale: float = 0.0

const CELL_SIZE: float = 25.0
const UPDATE_THRESHOLD_SQ: float = 4.0

var _meshes: Array[Mesh] = []
var _is_bush: Array[bool] = []
var _mesh_trunk_radii: Array[float] = []
var _mesh_trunk_heights: Array[float] = []
var _bush_indices: Array[int] = []
var _trees_green: Array[int] = []
var _trees_warm: Array[int] = []
var _trees_dark: Array[int] = []
var _forest_noise: FastNoiseLite
var _tree_grid: Dictionary = {}
var _collision_pool: Array[StaticBody3D] = []
var _collision_shapes: Array[CollisionShape3D] = []
var _last_player_pos: Vector3 = Vector3(1e9, 1e9, 1e9)
var _grid_ready: bool = false
var _task_id: int = -1


func _ready() -> void:
	if planet == null and get_parent() != null:
		planet = get_parent().get_node_or_null("ProceduralPlanet") as Node3D
	if player_node == null:
		player_node = get_tree().get_first_node_in_group("player") as Node3D
		if player_node == null and get_parent() != null:
			player_node = get_parent().get_node_or_null("Player") as Node3D

	_load_tree_palette()
	if planet != null and planet.has_signal("world_generated"):
		planet.connect("world_generated", _on_world_generated)


func _exit_tree() -> void:
	if _task_id != -1:
		WorkerThreadPool.wait_for_task_completion(_task_id)
		_task_id = -1


func _load_tree_palette() -> void:
	_meshes.clear()
	_is_bush.clear()
	_mesh_trunk_radii.clear()
	_mesh_trunk_heights.clear()
	_bush_indices.clear()
	_trees_green.clear()
	_trees_warm.clear()
	_trees_dark.clear()

	for i in range(1, 9):
		var path := "res://assets/trees/meshes/bush%02d.tres" % i
		if ResourceLoader.exists(path):
			var m := load(path) as Mesh
			if m != null:
				var idx := _meshes.size()
				_meshes.append(m)
				_is_bush.append(true)
				_mesh_trunk_radii.append(0.2)
				_mesh_trunk_heights.append(1.5)
				_bush_indices.append(idx)
	for i in range(1, 37):
		var path := "res://assets/trees/meshes/tree%02d.tres" % i
		if ResourceLoader.exists(path):
			var m := load(path) as Mesh
			if m != null:
				var idx := _meshes.size()
				_meshes.append(m)
				_is_bush.append(false)
				var aabb := m.get_aabb()
				var tr := clampf(minf(aabb.size.x, aabb.size.z) * trunk_radius_factor, 0.24, 0.85)
				var th := clampf(aabb.size.y * 0.55, 3.0, 14.0)
				_mesh_trunk_radii.append(tr)
				_mesh_trunk_heights.append(th)
				_classify_tree_mesh(idx, m)

	if _trees_green.is_empty():
		for i in _meshes.size():
			if not _is_bush[i]:
				_trees_green.append(i)
	if _trees_warm.is_empty():
		_trees_warm = _trees_green.duplicate()
	if _trees_dark.is_empty():
		_trees_dark = _trees_green.duplicate()


func _classify_tree_mesh(idx: int, mesh: Mesh) -> void:
	if mesh.get_surface_count() == 0:
		_trees_green.append(idx)
		return
	var mat := mesh.surface_get_material(0)
	if not (mat is BaseMaterial3D) or (mat as BaseMaterial3D).albedo_texture == null:
		_trees_green.append(idx)
		return
	var img := (mat as BaseMaterial3D).albedo_texture.get_image()
	if img == null or img.is_empty():
		_trees_green.append(idx)
		return
	if img.is_compressed():
		img.decompress()
	var w := img.get_width()
	var h := img.get_height()
	var sum_c := Color(0, 0, 0, 0)
	var cnt := 0
	var step_x := maxi(1, w / 16)
	var step_y := maxi(1, h / 16)
	# Смотрим верхнюю половину текстуры (крона)
	for y in range(0, h * 2 / 3, step_y):
		for x in range(0, w, step_x):
			var c := img.get_pixel(x, y)
			if c.a > 0.4:
				sum_c += c
				cnt += 1
	if cnt == 0:
		_trees_green.append(idx)
		return
	var avg := sum_c / float(cnt)
	if avg.r > avg.g * 1.04:
		_trees_warm.append(idx)
	elif avg.get_luminance() < 0.26 or avg.b > avg.r * 1.15:
		_trees_dark.append(idx)
	else:
		_trees_green.append(idx)


func _on_world_generated() -> void:
	if _meshes.is_empty() or planet == null:
		return

	_forest_noise = FastNoiseLite.new()
	var seed_val := int(planet.get("world_seed")) if planet.get("world_seed") != null else 1337
	_forest_noise.seed = seed_val + 909
	_forest_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_forest_noise.frequency = 2.4
	_forest_noise.fractal_octaves = 3

	_task_id = WorkerThreadPool.add_task(_worker_generate_trees)


func _worker_generate_trees() -> void:
	var rng := RandomNumberGenerator.new()
	var seed_val := int(planet.get("world_seed")) if planet.get("world_seed") != null else 1337
	rng.seed = seed_val + 4242

	var mesh_count := _meshes.size()
	var buffers: Array[PackedFloat32Array] = []
	var counts: Array[int] = []
	for i in mesh_count:
		buffers.append(PackedFloat32Array())
		counts.append(0)

	var spacing_grid: Dictionary = {}
	var col_grid: Dictionary = {}
	var spacing_sq := min_spacing * min_spacing
	var cell_sz := maxf(min_spacing, 1.0)
	var water_limit: float = float(planet.get("water_radius")) - water_margin
	var base_r: float = float(planet.get("base_radius"))

	var placed := 0
	var attempts := 0
	var max_attempts := max_trees * 4

	while placed < max_trees and attempts < max_attempts:
		attempts += 1
		var dir := Vector3(rng.randfn(), rng.randfn(), rng.randfn())
		if dir.length_squared() < 0.0001:
			continue
		dir = dir.normalized()

		var f_val := _forest_noise.get_noise_3dv(dir) * 0.5 + 0.5
		var grove := smoothstep(0.32, 0.68, f_val)
		if grove < 0.05 or rng.randf() > grove:
			continue

		var planet_inst := planet as PlanetScript
		var r: float = planet_inst._sample_radius(dir)
		if r >= water_limit:
			continue
		var altitude := base_r - r
		if altitude > max_altitude:
			continue
		var road_w: float = planet_inst.get_road_weight(dir, r)
		if road_w > 0.15:
			continue

		var pos := dir * r

		# Проверка минимальной дистанции между деревьями
		var cx := floori(pos.x / cell_sz)
		var cy := floori(pos.y / cell_sz)
		var cz := floori(pos.z / cell_sz)
		var too_close := false
		for dx in range(-1, 2):
			for dy in range(-1, 2):
				for dz in range(-1, 2):
					var key := Vector3i(cx + dx, cy + dy, cz + dz)
					if spacing_grid.has(key):
						for ex: Vector3 in spacing_grid[key]:
							if ex.distance_squared_to(pos) < spacing_sq:
								too_close = true
								break
					if too_close: break
				if too_close: break
			if too_close: break
		if too_close:
			continue

		var own_key := Vector3i(cx, cy, cz)
		if not spacing_grid.has(own_key):
			spacing_grid[own_key] = []
		(spacing_grid[own_key] as Array).append(pos)

		# Ориентация строго к солнцу (в центр сферы)
		var up := -dir
		var fwd := Vector3.FORWARD
		if absf(up.dot(fwd)) > 0.99:
			fwd = Vector3.RIGHT
		var basis := Basis()
		basis.y = up
		basis.x = fwd.cross(up).normalized()
		basis.z = up.cross(basis.x).normalized()
		basis = basis.orthonormalized()
		basis = basis.rotated(up, rng.randf_range(0.0, TAU))

		var s := rng.randf_range(scale_min, scale_max)
		var scaled_basis := basis.scaled(Vector3.ONE * s)

		var climate: Vector2 = planet_inst.get_climate_at(dir)
		var moisture := climate.x
		var temp := climate.y
		var m_idx := _pick_biome_mesh(rng, altitude, moisture, temp, grove)
		var sink := bush_sink_depth if _is_bush[m_idx] else tree_sink_depth
		var tree_pos := dir * (r + sink)

		var buf := buffers[m_idx]
		var old_sz := buf.size()
		buf.resize(old_sz + 12)
		buf[old_sz + 0] = scaled_basis.x.x; buf[old_sz + 1] = scaled_basis.y.x; buf[old_sz + 2] = scaled_basis.z.x; buf[old_sz + 3] = tree_pos.x
		buf[old_sz + 4] = scaled_basis.x.y; buf[old_sz + 5] = scaled_basis.y.y; buf[old_sz + 6] = scaled_basis.z.y; buf[old_sz + 7] = tree_pos.y
		buf[old_sz + 8] = scaled_basis.x.z; buf[old_sz + 9] = scaled_basis.y.z; buf[old_sz + 10] = scaled_basis.z.z; buf[old_sz + 11] = tree_pos.z
		counts[m_idx] += 1

		if not _is_bush[m_idx] and s >= min_collider_tree_scale:
			var c_cell := _pos_to_cell(tree_pos)
			if not col_grid.has(c_cell):
				col_grid[c_cell] = []
			(col_grid[c_cell] as Array).append({
				"xform": Transform3D(basis, tree_pos),
				"radius": _mesh_trunk_radii[m_idx] * s,
				"height": _mesh_trunk_heights[m_idx] * s,
			})

		placed += 1

	call_deferred("_apply_trees_data", buffers, counts, col_grid)


func _pick_biome_mesh(rng: RandomNumberGenerator, altitude: float, moisture: float, temp: float, grove: float) -> int:
	# На опушках и у воды чаще встречаются кусты
	if not _bush_indices.is_empty() and (grove < 0.35 or altitude < 3.5) and rng.randf() < 0.38:
		return _bush_indices[rng.randi() % _bush_indices.size()]
	if temp < 0.42 or altitude > 22.0:
		if rng.randf() < 0.7:
			return _trees_dark[rng.randi() % _trees_dark.size()]
		return _trees_green[rng.randi() % _trees_green.size()]
	if temp > 0.54 and moisture < 0.50:
		if rng.randf() < 0.72:
			return _trees_warm[rng.randi() % _trees_warm.size()]
		return _trees_green[rng.randi() % _trees_green.size()]
	if moisture > 0.56 and altitude < 14.0:
		if rng.randf() < 0.65:
			return _trees_dark[rng.randi() % _trees_dark.size()]
		return _trees_green[rng.randi() % _trees_green.size()]
	if rng.randf() < 0.8:
		return _trees_green[rng.randi() % _trees_green.size()]
	return _trees_dark[rng.randi() % _trees_dark.size()]


func _apply_trees_data(buffers: Array[PackedFloat32Array], counts: Array[int], col_grid: Dictionary) -> void:
	for i in _meshes.size():
		if counts[i] == 0:
			continue
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.instance_count = counts[i]
		mm.mesh = _meshes[i]
		mm.buffer = buffers[i]

		var mmi := MultiMeshInstance3D.new()
		mmi.name = "ProcTree_%d" % i
		mmi.multimesh = mm
		mmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		_apply_psx_tree_material(mmi, _meshes[i])

		if _is_bush[i]:
			mmi.visibility_range_end = bush_visibility_distance
			mmi.visibility_range_end_margin = 20.0
			mmi.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF

		add_child(mmi)

	_tree_grid = col_grid
	_grid_ready = true
	if enable_tree_collisions and not _tree_grid.is_empty():
		_init_collision_pool()
	trees_generated.emit()


func _apply_psx_tree_material(mmi: MultiMeshInstance3D, mesh: Mesh) -> void:
	if mesh.get_surface_count() == 0:
		return
	var base_mat := mesh.surface_get_material(0)
	var tex: Texture2D = null
	if base_mat is BaseMaterial3D:
		tex = (base_mat as BaseMaterial3D).albedo_texture

	var aabb := mesh.get_aabb()
	var mat := ShaderMaterial.new()
	mat.shader = TREE_PSX_SHADER
	if tex != null:
		mat.set_shader_parameter("albedo_tex", tex)
	mat.set_shader_parameter("bottom_tint", Vector3(tree_bottom_tint.r, tree_bottom_tint.g, tree_bottom_tint.b))
	mat.set_shader_parameter("top_tint", Vector3(tree_top_tint.r, tree_top_tint.g, tree_top_tint.b))
	mat.set_shader_parameter("gradient_min_y", aabb.position.y)
	mat.set_shader_parameter("gradient_max_y", aabb.position.y + aabb.size.y)
	mmi.material_override = mat


func _init_collision_pool() -> void:
	for i in collision_pool_size:
		var body := StaticBody3D.new()
		body.name = "ProcTreeCol_%d" % i
		body.collision_layer = 1
		body.collision_mask = 0

		var cap := CapsuleShape3D.new()
		cap.radius = 0.25
		cap.height = 4.0

		var shape := CollisionShape3D.new()
		shape.shape = cap
		shape.position = Vector3(0.0, 2.0, 0.0)
		shape.disabled = true

		body.add_child(shape)
		add_child(body)
		_collision_pool.append(body)
		_collision_shapes.append(shape)


func _physics_process(_delta: float) -> void:
	if not enable_tree_collisions or not _grid_ready or player_node == null or _collision_pool.is_empty():
		return

	var p_pos := player_node.global_position
	if p_pos.distance_squared_to(_last_player_pos) < UPDATE_THRESHOLD_SQ:
		return
	_last_player_pos = p_pos

	var center_cell := _pos_to_cell(p_pos)
	var radius_sq := collision_radius * collision_radius
	var candidates: Array = []

	for dx in range(-1, 2):
		for dy in range(-1, 2):
			for dz in range(-1, 2):
				var cell := center_cell + Vector3i(dx, dy, dz)
				if not _tree_grid.has(cell):
					continue
				for entry: Dictionary in _tree_grid[cell]:
					var xform: Transform3D = entry["xform"]
					var d_sq := xform.origin.distance_squared_to(p_pos)
					if d_sq <= radius_sq:
						candidates.append([d_sq, entry])

	candidates.sort_custom(func(a: Array, b: Array) -> bool: return a[0] < b[0])

	var active := mini(candidates.size(), _collision_pool.size())
	for i in _collision_pool.size():
		if i < active:
			var entry: Dictionary = candidates[i][1]
			var col_shape := _collision_shapes[i]
			var cap := col_shape.shape as CapsuleShape3D
			var h: float = entry["height"]
			cap.radius = entry["radius"]
			cap.height = h
			col_shape.position = Vector3(0.0, h * 0.5, 0.0)
			_collision_pool[i].global_transform = entry["xform"]
			col_shape.disabled = false
		else:
			_collision_shapes[i].disabled = true


func _pos_to_cell(pos: Vector3) -> Vector3i:
	return Vector3i(
		floori(pos.x / CELL_SIZE),
		floori(pos.y / CELL_SIZE),
		floori(pos.z / CELL_SIZE)
	)
