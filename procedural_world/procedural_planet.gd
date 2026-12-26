@tool
class_name ProceduralPlanet
extends Node3D

## Процедурная полая кубосфера с многослойным рельефом, биомами в vertex color,
## бесшовными нормалями и динамической активацией коллизий ближайших чанков.

signal world_generated

@export_group("World")
@export var world_seed: int = 1337
@export var base_radius: float = 500.0
@export var water_radius: float = 502.5
@export_range(1, 10, 1) var chunks_per_face: int = 6
@export_range(8, 48, 2) var verts_per_chunk: int = 34
@export var terrain_material: Material

@export_group("Relief")
@export var sea_depth: float = 18.0
@export var hill_height: float = 24.0
@export var mountain_height: float = 78.0
@export var detail_height: float = 1.8
@export var river_valley_width: float = 0.22
@export var river_width: float = 0.095
@export var river_depth: float = 4.5
@export var road_width: float = 0.045

@export_group("Physics Optimization")
@export var collision_active_radius: float = 125.0
@export var player_node: Node3D
@export var defer_player_activation: bool = false

@export_group("Actions")
@export var regenerate: bool = false:
	set(v):
		regenerate = false
		if v and Engine.is_editor_hint():
			generate_world()

var _continent_noise: FastNoiseLite
var _ridge_noise: FastNoiseLite
var _mountain_mask_noise: FastNoiseLite
var _detail_noise: FastNoiseLite
var _moisture_noise: FastNoiseLite
var _temp_noise: FastNoiseLite
var _river_noise: FastNoiseLite
var _road_noise: FastNoiseLite
var _warp_noise: FastNoiseLite

const TERRAIN_SHELL_SHADER := preload("res://assets/shaders/terrain_shells.gdshader")
const GRID_RES: int = 16

var _chunks: Array[Dictionary] = []
var _last_player_pos: Vector3 = Vector3(1e9, 1e9, 1e9)
var _group_task_id: int = -1
var _pending_chunks_data: Array[Dictionary] = []
var _apply_queue: Array[Dictionary] = []
var _apply_idx: int = 0
var _chunks_done: int = 0
var _total_chunks: int = 0
var _progress_mutex := Mutex.new()

var _river_segments: Array[Array] = []
var _road_segments: Array[Array] = []
var _river_grid: Dictionary = {}
var _road_grid: Dictionary = {}
var _landmark_anchors: Array[Vector3] = []

const FACE_NORMALS := [
	Vector3.UP,
	Vector3.DOWN,
	Vector3.LEFT,
	Vector3.RIGHT,
	Vector3.FORWARD,
	Vector3.BACK,
]


func _ready() -> void:
	_setup_terrain_shells()
	if player_node == null and not Engine.is_editor_hint():
		player_node = get_tree().get_first_node_in_group("player") as Node3D
		if player_node == null and get_parent() != null:
			player_node = get_parent().get_node_or_null("Player") as Node3D

	if Engine.is_editor_hint():
		if get_child_count() == 0:
			generate_world()
	else:
		if player_node != null:
			player_node.set_physics_process(false)
			player_node.set_process(false)
			player_node.set_process_input(false)
			player_node.set_process_unhandled_input(false)
		generate_world_async()


func _setup_terrain_shells() -> void:
	if terrain_material == null or terrain_material.next_pass != null:
		return
	var prev: Material = terrain_material
	var shell_count := 6
	for s_idx in range(1, shell_count + 1):
		var sh_mat := ShaderMaterial.new()
		sh_mat.shader = TERRAIN_SHELL_SHADER
		sh_mat.set_shader_parameter("shell_t", float(s_idx) / float(shell_count))
		prev.next_pass = sh_mat
		prev = sh_mat


func _exit_tree() -> void:
	if _group_task_id != -1:
		WorkerThreadPool.wait_for_group_task_completion(_group_task_id)
		_group_task_id = -1


func _process(_delta: float) -> void:
	if _group_task_id != -1 and WorkerThreadPool.is_group_task_completed(_group_task_id):
		WorkerThreadPool.wait_for_group_task_completion(_group_task_id)
		_group_task_id = -1
		_apply_queue = _pending_chunks_data
		_pending_chunks_data = []
		_apply_idx = 0

	if not _apply_queue.is_empty():
		var batch_end := mini(_apply_idx + 18, _apply_queue.size())
		while _apply_idx < batch_end:
			_create_chunk_node(_apply_idx, _apply_queue[_apply_idx])
			_apply_idx += 1
		if _apply_idx >= _apply_queue.size():
			_apply_queue.clear()
			_finish_world_apply()


func _physics_process(_delta: float) -> void:
	if Engine.is_editor_hint() or player_node == null or _chunks.is_empty():
		return

	var p_pos := player_node.global_position
	if p_pos.distance_squared_to(_last_player_pos) < 64.0:
		return

	_update_chunk_collisions(p_pos)


func _init_noises() -> void:
	_continent_noise = FastNoiseLite.new()
	_continent_noise.seed = world_seed
	_continent_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_continent_noise.frequency = 1.35
	_continent_noise.fractal_octaves = 4

	_ridge_noise = FastNoiseLite.new()
	_ridge_noise.seed = world_seed + 101
	_ridge_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_ridge_noise.frequency = 1.65
	_ridge_noise.fractal_octaves = 3
	_ridge_noise.fractal_gain = 0.42

	_mountain_mask_noise = FastNoiseLite.new()
	_mountain_mask_noise.seed = world_seed + 202
	_mountain_mask_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_mountain_mask_noise.frequency = 1.1
	_mountain_mask_noise.fractal_octaves = 2

	_detail_noise = FastNoiseLite.new()
	_detail_noise.seed = world_seed + 303
	_detail_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_detail_noise.frequency = 4.2
	_detail_noise.fractal_octaves = 2

	_moisture_noise = FastNoiseLite.new()
	_moisture_noise.seed = world_seed + 404
	_moisture_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_moisture_noise.frequency = 0.42
	_moisture_noise.fractal_octaves = 2

	_temp_noise = FastNoiseLite.new()
	_temp_noise.seed = world_seed + 505
	_temp_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_temp_noise.frequency = 0.38
	_temp_noise.fractal_octaves = 2

	_river_noise = FastNoiseLite.new()
	_river_noise.seed = world_seed + 606
	_river_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_river_noise.frequency = 1.35
	_river_noise.fractal_octaves = 2

	_road_noise = FastNoiseLite.new()
	_road_noise.seed = world_seed + 707
	_road_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_road_noise.frequency = 1.65
	_road_noise.fractal_octaves = 2

	_warp_noise = FastNoiseLite.new()
	_warp_noise.seed = world_seed + 808
	_warp_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	_warp_noise.frequency = 2.0
	_warp_noise.fractal_octaves = 2

	_trace_hydrology_and_roads()


func generate_world() -> void:
	_clear_chunks()
	_init_noises()
	var data := _build_all_chunks_data()
	_apply_chunks_data(data)


func generate_world_async() -> void:
	if _group_task_id != -1:
		WorkerThreadPool.wait_for_group_task_completion(_group_task_id)
		_group_task_id = -1
	_clear_chunks()
	_init_noises()
	_total_chunks = 6 * chunks_per_face * chunks_per_face
	_chunks_done = 0
	_pending_chunks_data.resize(_total_chunks)
	_group_task_id = WorkerThreadPool.add_group_task(_worker_build_chunk_idx, _total_chunks, -1, true)


func _worker_build_chunk_idx(idx: int) -> void:
	var per_face := chunks_per_face * chunks_per_face
	var f_idx := idx / per_face
	var rem := idx % per_face
	var cy := rem / chunks_per_face
	var cx := rem % chunks_per_face
	var face_n: Vector3 = FACE_NORMALS[f_idx]
	var axis_a := Vector3(face_n.y, face_n.z, face_n.x)
	var axis_b := face_n.cross(axis_a)
	_pending_chunks_data[idx] = _build_chunk(face_n, axis_a, axis_b, cx, cy)
	_progress_mutex.lock()
	_chunks_done += 1
	_progress_mutex.unlock()


func get_generation_progress() -> float:
	if _total_chunks <= 0:
		return 1.0
	_progress_mutex.lock()
	var d := _chunks_done
	_progress_mutex.unlock()
	return clampf(float(d) / float(_total_chunks), 0.0, 1.0)


func _clear_chunks() -> void:
	_chunks.clear()
	for c in get_children():
		remove_child(c)
		c.queue_free()


func _build_all_chunks_data() -> Array[Dictionary]:
	var normals := [
		Vector3.UP,
		Vector3.DOWN,
		Vector3.LEFT,
		Vector3.RIGHT,
		Vector3.FORWARD,
		Vector3.BACK,
	]
	var results: Array[Dictionary] = []
	for f_idx in normals.size():
		var face_n: Vector3 = normals[f_idx]
		var axis_a := Vector3(face_n.y, face_n.z, face_n.x)
		var axis_b := face_n.cross(axis_a)
		for cy in chunks_per_face:
			for cx in chunks_per_face:
				results.append(_build_chunk(face_n, axis_a, axis_b, cx, cy))
	return results


func _build_chunk(face_n: Vector3, axis_a: Vector3, axis_b: Vector3, cx: int, cy: int) -> Dictionary:
	var res := verts_per_chunk
	var verts := PackedVector3Array()
	var norms := PackedVector3Array()
	var cols := PackedColorArray()
	var uvs := PackedVector2Array()
	var uv2s := PackedVector2Array()
	var indices := PackedInt32Array()

	verts.resize(res * res)
	norms.resize(res * res)
	cols.resize(res * res)
	uvs.resize(res * res)
	uv2s.resize(res * res)

	var step_chunk := 2.0 / float(chunks_per_face)
	var x0 := -1.0 if cx == 0 else (-1.0 + float(cx) * step_chunk)
	var x1 := 1.0 if cx == chunks_per_face - 1 else (-1.0 + float(cx + 1) * step_chunk)
	var y0 := -1.0 if cy == 0 else (-1.0 + float(cy) * step_chunk)
	var y1 := 1.0 if cy == chunks_per_face - 1 else (-1.0 + float(cy + 1) * step_chunk)

	var du := (x1 - x0) / float(res - 1)
	var dv := (y1 - y0) / float(res - 1)

	# Расширенная сетка (res + 2) x (res + 2), чтобы считать нормали по соседям за 1 сэмпл на вершину
	var ext := res + 2
	var ext_pos := PackedVector3Array()
	var ext_dir := PackedVector3Array()
	var ext_rad := PackedFloat32Array()
	ext_pos.resize(ext * ext)
	ext_dir.resize(ext * ext)
	ext_rad.resize(ext * ext)

	for ey in ext:
		var v_coord := y0 + float(ey - 1) * dv
		for ex in ext:
			var u_coord := x0 + float(ex - 1) * du
			var dir := (face_n + axis_a * u_coord + axis_b * v_coord).normalized()
			var r := _sample_radius(dir)
			var e_idx := ey * ext + ex
			ext_dir[e_idx] = dir
			ext_rad[e_idx] = r
			ext_pos[e_idx] = dir * r

	var sum_pos := Vector3.ZERO
	for iy in res:
		var ey := iy + 1
		for ix in res:
			var ex := ix + 1
			var e_idx := ey * ext + ex
			var pos := ext_pos[e_idx]
			var dir := ext_dir[e_idx]
			var r := ext_rad[e_idx]

			var p_l := ext_pos[e_idx - 1]
			var p_r := ext_pos[e_idx + 1]
			var p_d := ext_pos[e_idx - ext]
			var p_u := ext_pos[e_idx + ext]
			var n := (p_u - p_d).cross(p_r - p_l).normalized()
			if n.dot(-dir) < 0.0:
				n = -n

			var idx := iy * res + ix
			verts[idx] = pos
			norms[idx] = n
			sum_pos += pos

			cols[idx] = _sample_biome_color(dir, r, n)
			uvs[idx] = _sample_extra_uv(dir, r, n)
			uv2s[idx] = _sample_extra_uv2(dir, r, n)

	var quad_count := (res - 1) * (res - 1)
	indices.resize(quad_count * 6)

	# Единый обход для всей грани относительно -face_n (гарантирует отсутствие вывернутых квадов)
	var mid_idx := (res / 2) * res + (res / 2)
	var sample_e1 := verts[mid_idx + 1].normalized() - verts[mid_idx].normalized()
	var sample_e2 := verts[mid_idx + res + 1].normalized() - verts[mid_idx].normalized()
	var flip_winding := sample_e2.cross(sample_e1).dot(-face_n) < 0.0

	var k := 0
	for iy in range(res - 1):
		for ix in range(res - 1):
			var i00 := iy * res + ix
			var i10 := i00 + 1
			var i01 := i00 + res
			var i11 := i01 + 1

			if not flip_winding:
				indices[k + 0] = i00; indices[k + 1] = i10; indices[k + 2] = i11
				indices[k + 3] = i00; indices[k + 4] = i11; indices[k + 5] = i01
			else:
				indices[k + 0] = i00; indices[k + 1] = i11; indices[k + 2] = i10
				indices[k + 3] = i00; indices[k + 4] = i01; indices[k + 5] = i11
			k += 6

	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	arrays[Mesh.ARRAY_NORMAL] = norms
	arrays[Mesh.ARRAY_COLOR] = cols
	arrays[Mesh.ARRAY_TEX_UV] = uvs
	arrays[Mesh.ARRAY_TEX_UV2] = uv2s
	arrays[Mesh.ARRAY_INDEX] = indices

	var tri_verts := PackedVector3Array()
	tri_verts.resize(indices.size())
	for t in indices.size():
		tri_verts[t] = verts[indices[t]]

	var center := sum_pos / float(verts.size())
	return {
		"arrays": arrays,
		"tri_verts": tri_verts,
		"center": center,
	}


func _sample_base_elevation(dir: Vector3) -> Vector3:
	# Возвращает Vector3(land_offset, mountain_elev, detail)
	var cont := _continent_noise.get_noise_3dv(dir)
	var land_offset := 0.0
	if cont < -0.08:
		var sea_t := clampf((-0.08 - cont) / 0.55, 0.0, 1.0)
		land_offset = -sea_depth * (sea_t * sea_t * (3.0 - 2.0 * sea_t))
	else:
		var land_t := clampf((cont + 0.08) / 0.7, 0.0, 1.0)
		land_offset = hill_height * pow(land_t, 1.15)

	var climate := get_climate_at(dir)
	var mountain_sector_boost := lerpf(0.75, 1.35, 1.0 - climate.y)
	var m_mask := clampf((_mountain_mask_noise.get_noise_3dv(dir) + 0.22) * 1.6, 0.0, 1.0)
	var r_raw := _ridge_noise.get_noise_3dv(dir)
	var ridge := 1.0 - sqrt(r_raw * r_raw + 0.004)
	ridge = pow(clampf(ridge * 1.12, 0.0, 1.0), 1.65)
	var terraced_ridge := clampf(ridge + sin(ridge * TAU * 4.0) * 0.012, 0.0, 1.0)
	var mountain_elev := terraced_ridge * mountain_height * mountain_sector_boost * m_mask * clampf((cont + 0.25) * 1.5, 0.0, 1.0)
	var detail := _detail_noise.get_noise_3dv(dir) * detail_height
	return Vector3(land_offset, mountain_elev, detail)


func _sample_radius(dir: Vector3) -> float:
	var base := _sample_base_elevation(dir)
	var elev := base.x + base.y + base.z

	# Логичные реки, стекающие с возвышенностей в озёра и моря
	var river_d := _query_segment_dist(_river_grid, dir, 0.036)
	var river_fade := 1.0 - smoothstep(10.0, 24.0, elev)
	if river_d < 0.034 and river_fade > 0.01:
		var valley_t := (1.0 - smoothstep(0.012, 0.034, river_d)) * river_fade
		var shore_target := (base_radius - water_radius) + 1.1
		if elev > shore_target:
			elev = lerpf(elev, shore_target, valley_t * 0.85)
		if river_d < 0.013:
			var bed_t := (1.0 - smoothstep(0.0, 0.013, river_d)) * river_fade
			var target_bed := (base_radius - water_radius) - river_depth
			if elev > target_bed:
				elev = lerpf(elev, target_bed, bed_t)

	# Узкие направленные тропы между ориентирами
	var road_w := get_road_weight(dir, base_radius - elev)
	if road_w > 0.01:
		elev -= base.z * 0.8 * road_w

	# Объёмные снежные наносы (сугробы) на холодных возвышенностях
	var climate := get_climate_at(dir)
	var snow_zone := smoothstep(28.0, 46.0, elev + (1.0 - climate.y) * 16.0)
	if snow_zone > 0.01:
		var drift := (_continent_noise.get_noise_3dv(dir * 3.5) * 0.5 + 0.5) * 2.2
		elev += drift * snow_zone

	return base_radius - elev


func get_road_weight(dir: Vector3, approx_radius: float) -> float:
	var water_fade := 1.0 - smoothstep(water_radius - 3.2, water_radius - 1.0, approx_radius)
	if water_fade <= 0.001:
		return 0.0
	var road_d := _query_segment_dist(_road_grid, dir, 0.012)
	if road_d >= 0.011:
		return 0.0
	var w := 1.0 - smoothstep(0.004, 0.011, road_d)
	return smoothstep(0.15, 0.75, w) * water_fade


func get_climate_at(dir: Vector3) -> Vector2:
	# 4 крупных макро-региона по сфере с мягкой органичной границей
	var warp := Vector3(
		_moisture_noise.get_noise_3dv(dir),
		_temp_noise.get_noise_3dv(dir + Vector3(3.1, 7.4, 1.9)),
		_moisture_noise.get_noise_3dv(dir + Vector3(8.2, 2.5, 5.7))
	) * 0.24
	var wdir := (dir + warp).normalized()

	# Сектор 0: Травянистые холмы (вокруг стартового полушария)
	var w0 := pow(maxf(wdir.dot(Vector3(0.0, -1.0, 0.0)), 0.0) + 0.15, 4.0)
	# Сектор 1: Рыжая северная тундра и болота
	var w1 := pow(maxf(wdir.dot(Vector3(0.0, 1.0, 0.0)), 0.0) + 0.15, 4.0)
	# Сектор 2: Суровые высокогорья и снежные плато
	var w2 := pow(maxf(wdir.dot(Vector3(0.95, 0.15, 0.27).normalized()), 0.0) + 0.15, 4.0)
	# Сектор 3: Сухая пыльная степь
	var w3 := pow(maxf(wdir.dot(Vector3(-0.95, 0.10, -0.29).normalized()), 0.0) + 0.15, 4.0)

	var w_sum := maxf(w0 + w1 + w2 + w3, 0.0001)
	var moisture := (w0 * 0.42 + w1 * 0.84 + w2 * 0.45 + w3 * 0.18) / w_sum
	var temp := (w0 * 0.52 + w1 * 0.26 + w2 * 0.12 + w3 * 0.84) / w_sum
	moisture = clampf(moisture + _moisture_noise.get_noise_3dv(dir * 1.5) * 0.12, 0.0, 1.0)
	temp = clampf(temp + _temp_noise.get_noise_3dv(dir * 1.5) * 0.12, 0.0, 1.0)
	return Vector2(moisture, temp)


func get_landmark_anchors() -> Array[Vector3]:
	return _landmark_anchors


func _trace_hydrology_and_roads() -> void:
	_river_segments.clear()
	_road_segments.clear()
	_river_grid.clear()
	_road_grid.clear()
	_landmark_anchors.clear()

	var rng := RandomNumberGenerator.new()
	rng.seed = world_seed + 1234
	var sea_elev := (base_radius - water_radius) - 1.5

	# 1. Ищем горные истоки и трассируем реки вниз к воде
	var traced_rivers := 0
	for _attempt in 90:
		if traced_rivers >= 14:
			break
		var cur := Vector3(rng.randfn(), rng.randfn(), rng.randfn()).normalized()
		var b := _sample_base_elevation(cur)
		var cur_e := b.x + b.y
		if cur_e < 16.0:
			continue

		var prev_step := Vector3.ZERO
		var poly: Array[Vector3] = [cur]
		for _step in 85:
			var ref := Vector3.UP if absf(cur.y) < 0.9 else Vector3.RIGHT
			var t1 := cur.cross(ref).normalized()
			var t2 := cur.cross(t1).normalized()
			var best_dir := cur
			var best_score := 1e9
			for a_i in 8:
				var ang := float(a_i) * (TAU / 8.0)
				var cand := (cur + (t1 * cos(ang) + t2 * sin(ang)) * 0.028).normalized()
				var cb := _sample_base_elevation(cand)
				var ce := cb.x + cb.y
				var momentum := -prev_step.dot(cand - cur) * 8.0 if prev_step.length_squared() > 0.0 else 0.0
				var score := ce + momentum
				if score < best_score:
					best_score = score
					best_dir = cand
			var next_b := _sample_base_elevation(best_dir)
			var next_e := next_b.x + next_b.y
			prev_step = (best_dir - cur).normalized()
			cur = best_dir
			poly.append(cur)
			if next_e <= sea_elev:
				break
			cur_e = next_e

		if poly.size() >= 6:
			for s_i in poly.size() - 1:
				var seg := [poly[s_i], poly[s_i + 1]]
				_river_segments.append(seg)
				_insert_segment_to_grid(_river_grid, seg)
			traced_rivers += 1

	# 2. Выбираем опорные точки ориентиров и соединяем их направленными дорогами
	_landmark_anchors.append(Vector3(0.0, -1.0, 0.0))
	for _attempt in 140:
		if _landmark_anchors.size() >= 9:
			break
		var cand := Vector3(rng.randfn(), rng.randfn(), rng.randfn()).normalized()
		var cb := _sample_base_elevation(cand)
		var ce := cb.x + cb.y
		if ce < 3.0 or ce > 34.0:
			continue
		var far_enough := true
		for ex in _landmark_anchors:
			if ex.distance_to(cand) < 0.55:
				far_enough = false
				break
		if far_enough:
			_landmark_anchors.append(cand)

	for i in _landmark_anchors.size():
		var a := _landmark_anchors[i]
		var b := _landmark_anchors[(i + 1) % _landmark_anchors.size()]
		_trace_road_between(a, b)


func _trace_road_between(start_dir: Vector3, end_dir: Vector3) -> void:
	var cur := start_dir
	for _step in 110:
		if cur.distance_to(end_dir) < 0.04:
			var seg_end := [cur, end_dir]
			_road_segments.append(seg_end)
			_insert_segment_to_grid(_road_grid, seg_end)
			break
		var to_goal := (end_dir - cur * cur.dot(end_dir)).normalized()
		var side := cur.cross(to_goal).normalized()
		var best_next := (cur + to_goal * 0.032).normalized()
		var best_cost := 1e9
		for s_off: float in [-0.7, -0.35, 0.0, 0.35, 0.7]:
			var step_v := (to_goal + side * s_off).normalized()
			var cand := (cur + step_v * 0.032).normalized()
			var cb := _sample_base_elevation(cand)
			var ce := cb.x + cb.y
			var water_pen := 40.0 if ce < (base_radius - water_radius) + 0.8 else 0.0
			var height_pen := maxf(ce - 22.0, 0.0) * 1.4
			var cost := absf(s_off) * 3.5 + water_pen + height_pen
			if cost < best_cost:
				best_cost = cost
				best_next = cand
		var seg := [cur, best_next]
		_road_segments.append(seg)
		_insert_segment_to_grid(_road_grid, seg)
		cur = best_next


func _dir_to_face_cell(dir: Vector3) -> Vector3i:
	var ax := absf(dir.x)
	var ay := absf(dir.y)
	var az := absf(dir.z)
	var face := 0
	var u := 0.0
	var v := 0.0
	if ay >= ax and ay >= az:
		if dir.y > 0.0:
			face = 0; u = dir.x / ay; v = dir.z / ay
		else:
			face = 1; u = dir.x / ay; v = -dir.z / ay
	elif ax >= ay and ax >= az:
		if dir.x > 0.0:
			face = 2; u = -dir.z / ax; v = dir.y / ax
		else:
			face = 3; u = dir.z / ax; v = dir.y / ax
	else:
		if dir.z > 0.0:
			face = 4; u = dir.x / az; v = dir.y / az
		else:
			face = 5; u = -dir.x / az; v = dir.y / az
	var gx := clampi(int((u * 0.5 + 0.5) * float(GRID_RES)), 0, GRID_RES - 1)
	var gy := clampi(int((v * 0.5 + 0.5) * float(GRID_RES)), 0, GRID_RES - 1)
	return Vector3i(face, gx, gy)


func _insert_segment_to_grid(grid: Dictionary, seg: Array) -> void:
	var mid := ((seg[0] as Vector3) + (seg[1] as Vector3)).normalized()
	var c := _dir_to_face_cell(mid)
	for dx in range(-1, 2):
		for dy in range(-1, 2):
			var key := Vector3i(c.x, clampi(c.y + dx, 0, GRID_RES - 1), clampi(c.z + dy, 0, GRID_RES - 1))
			if not grid.has(key):
				grid[key] = []
			(grid[key] as Array).append(seg)


func _query_segment_dist(grid: Dictionary, dir: Vector3, max_d: float) -> float:
	var key := _dir_to_face_cell(dir)
	if not grid.has(key):
		return max_d
	var best := max_d
	for seg: Array in grid[key]:
		var a: Vector3 = seg[0]
		var b: Vector3 = seg[1]
		var ab := b - a
		var len_sq := ab.length_squared()
		var t := clampf((dir - a).dot(ab) / maxf(len_sq, 1e-6), 0.0, 1.0)
		var d := dir.distance_to(a + ab * t)
		if d < best:
			best = d
	return best


func _sample_biome_color(dir: Vector3, radius: float, normal: Vector3) -> Color:
	var slope := 1.0 - clampf(normal.dot(-dir), 0.0, 1.0)
	var altitude := base_radius - radius # > 0 выше базового уровня
	var climate := get_climate_at(dir)
	var moisture := climate.x
	var temp := climate.y

	var mud := 0.0
	var rock := maxf(smoothstep(0.06, 0.18, slope), smoothstep(26.0, 46.0, altitude) * 0.85)
	var snow_slope_cut := 1.0 - smoothstep(0.08, 0.16, slope)
	var snow := smoothstep(32.0, 50.0, altitude + (1.0 - temp) * 20.0) * snow_slope_cut
	var swamp := smoothstep(0.58, 0.78, moisture) * (1.0 - smoothstep(4.0, 18.0, altitude)) * (1.0 - rock)

	if radius > water_radius - 1.0:
		mud = clampf((radius - (water_radius - 1.0)) / 1.8, 0.0, 1.0)
	elif moisture > 0.62 and altitude < 12.0:
		mud = smoothstep(0.62, 0.82, moisture) * 0.50

	return Color(mud, rock, snow, swamp)


func _sample_extra_uv(dir: Vector3, radius: float, normal: Vector3) -> Vector2:
	var slope := 1.0 - clampf(normal.dot(-dir), 0.0, 1.0)
	var road_w := get_road_weight(dir, radius) * (1.0 - smoothstep(0.22, 0.36, slope))
	var climate := get_climate_at(dir)
	var forest_floor := smoothstep(0.45, 0.72, climate.x)
	return Vector2(road_w, forest_floor)


func _sample_extra_uv2(dir: Vector3, radius: float, normal: Vector3) -> Vector2:
	var slope := 1.0 - clampf(normal.dot(-dir), 0.0, 1.0)
	var altitude := base_radius - radius
	var climate := get_climate_at(dir)
	var moisture := climate.x
	var temp := climate.y
	var dry_steppe := smoothstep(0.55, 0.76, temp) * (1.0 - smoothstep(0.32, 0.52, moisture)) * smoothstep(0.0, 6.0, altitude)
	var shore_band := (1.0 - smoothstep(water_radius - 3.2, water_radius - 0.4, radius)) * smoothstep(water_radius - 5.0, water_radius - 2.6, radius)
	var beach := shore_band * (1.0 - smoothstep(0.48, 0.68, moisture)) * (1.0 - smoothstep(0.08, 0.20, slope))
	return Vector2(dry_steppe, beach)


func _apply_chunks_data(data: Array[Dictionary]) -> void:
	for i in data.size():
		_create_chunk_node(i, data[i])
	_finish_world_apply()


func _create_chunk_node(i: int, item: Dictionary) -> void:
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, item["arrays"])
	if terrain_material != null:
		mesh.surface_set_material(0, terrain_material)

	var mi := MeshInstance3D.new()
	mi.name = "Chunk_%d" % i
	mi.mesh = mesh
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
	add_child(mi)

	var body := StaticBody3D.new()
	body.name = "Col_%d" % i
	body.collision_layer = 1
	body.collision_mask = 0

	var shape := CollisionShape3D.new()
	shape.disabled = true
	body.add_child(shape)
	mi.add_child(body)

	_chunks.append({
		"center": item["center"],
		"shape": shape,
		"tri_verts": item["tri_verts"],
		"col_built": false,
	})


func _finish_world_apply() -> void:
	_last_player_pos = Vector3(1e9, 1e9, 1e9)
	if not Engine.is_editor_hint() and player_node != null:
		var spawn_pos := get_safe_spawn_position(Vector3(0.0, -1.0, 0.0))
		if player_node.has_method("teleport_and_reset"):
			player_node.call("teleport_and_reset", spawn_pos)
		else:
			player_node.global_position = spawn_pos
		_update_chunk_collisions(spawn_pos)
		if not defer_player_activation:
			player_node.set_physics_process(true)
			player_node.set_process(true)
			player_node.set_process_input(true)
			player_node.set_process_unhandled_input(true)

	world_generated.emit()


func _update_chunk_collisions(p_pos: Vector3) -> void:
	_last_player_pos = p_pos
	var r_sq := collision_active_radius * collision_active_radius
	for ch in _chunks:
		var center: Vector3 = ch["center"]
		var shape: CollisionShape3D = ch["shape"]
		var in_range := center.distance_squared_to(p_pos) <= r_sq
		if in_range and not ch["col_built"]:
			var conc := ConcavePolygonShape3D.new()
			conc.backface_collision = true
			conc.set_faces(ch["tri_verts"])
			shape.shape = conc
			ch["col_built"] = true
			ch["tri_verts"] = PackedVector3Array()
		shape.disabled = not in_range


func get_safe_spawn_position(preferred_dir: Vector3) -> Vector3:
	if _continent_noise == null:
		_init_noises()
	var best_dir := preferred_dir.normalized()
	var best_r := _sample_radius(best_dir)
	if best_r < water_radius - 5.0:
		return best_dir * (best_r - 2.5)

	# Ищем ближайшую сушу спиралью от preferred_dir
	for step in range(1, 120):
		var angle := float(step) * 0.45
		var spread := float(step) * 0.04
		var ref := Vector3.RIGHT if absf(preferred_dir.dot(Vector3.RIGHT)) < 0.9 else Vector3.FORWARD
		var t1 := preferred_dir.cross(ref).normalized()
		var t2 := preferred_dir.cross(t1).normalized()
		var d := (preferred_dir + (t1 * cos(angle) + t2 * sin(angle)) * spread).normalized()
		var r := _sample_radius(d)
		if r < water_radius - 5.0:
			return d * (r - 2.5)

	return best_dir * (base_radius - 10.0)
