@tool
extends Node3D

@export_category("Источники")
@export var palette_node: Node3D
@export var target_mesh: MeshInstance3D
@export var mask_texture: Texture2D
@export var masks_01_texture: Texture2D = preload("res://assets/sphere_terrain/grass_mud_road_mask.png")
@export var masks_02_texture: Texture2D = preload("res://assets/sphere_terrain/snow_ground_snow_swamp_mask.png")

@export_category("Фильтры поверхности")
@export var allowed_surface_ids: PackedInt32Array = PackedInt32Array() ## Общий фильтр; пустой = все ID.
@export var surface_ids_by_mesh: Dictionary = {} ## Имя дочернего MeshInstance3D -> PackedInt32Array допустимых Surface ID.
@export_category("Legacy UV Mask Filters")
@export var exclude_roads: bool = false ## Optional legacy UV-mask filter.
@export var road_threshold: float = 0.25
@export var exclude_deep_snow: bool = false ## Optional legacy UV-mask filter.

@export_category("Параметры")
@export_range(0.0001, 0.01, 0.0001) var density: float = 0.001
@export_range(0.5, 3.0, 0.1) var scale_min: float = 0.8
@export_range(0.5, 3.0, 0.1) var scale_max: float = 1.5
@export var random_rotation_y: bool = true
@export var invert_normal_for_hollow: bool = true
@export var align_to_center: bool = true
@export_range(0.0, 20.0, 0.5) var min_spacing: float = 5.0

@export_category("Маска")
@export_range(0.0, 1.0, 0.01) var mask_threshold: float = 0.15
@export var mask_flip_x: bool = false ## Зеркало по горизонтали (если маска смещена по X)
@export var mask_flip_y: bool = true  ## Зеркало по вертикали (стандарт: UV снизу, Image сверху)
@export var mask_debug: bool = false  ## Включи, чтобы вывести первые 5 UV→Pixel в Output

@export_category("Лимиты")
@export_range(100, 200000, 1000) var max_instances: int = 5000

@export_category("Оптимизация и коллизии")
@export var enable_tree_collisions: bool = true
@export var collision_pool_size: int = 32
@export var collision_radius: float = 20.0
@export var trunk_radius: float = 0.18
@export var trunk_height: float = 4.0
@export var min_collider_tree_scale: float = 0.55
@export var bush_visibility_distance: float = 180.0
@export var tree_bottom_tint: Color = Color(0.24, 0.26, 0.30)
@export var tree_top_tint: Color = Color(0.95, 0.95, 0.92)
@export var player_node: Node3D

const TREE_PSX_SHADER := preload("res://assets/shaders/tree_psx.gdshader")

@export_category("Действия")
@export var _generate: bool = false : set = _on_generate
@export var _clear: bool = false : set = _on_clear

const CELL_SIZE: float = 25.0
const UPDATE_THRESHOLD_SQ: float = 4.0

var _tree_grid: Dictionary = {}
var _collision_pool: Array[StaticBody3D] = []
var _collision_shapes: Array[CollisionShape3D] = []
var _last_player_pos: Vector3 = Vector3(1e9, 1e9, 1e9)
var _grid_ready: bool = false
var _grid_task_id: int = -1


func _ready() -> void:
	if Engine.is_editor_hint():
		return

	if player_node == null:
		player_node = get_tree().get_first_node_in_group("player") as Node3D
	if player_node == null and get_tree().current_scene != null:
		player_node = get_tree().current_scene.get_node_or_null("Player") as Node3D

	var tree_sources := _collect_tree_sources_and_setup_visibility()
	if enable_tree_collisions and not tree_sources.is_empty():
		_init_collision_pool()
		_grid_task_id = WorkerThreadPool.add_task(_build_tree_grid_worker.bind(tree_sources))


func _exit_tree() -> void:
	if _grid_task_id != -1:
		WorkerThreadPool.wait_for_task_completion(_grid_task_id)
		_grid_task_id = -1


func _physics_process(_delta: float) -> void:
	if Engine.is_editor_hint() or not enable_tree_collisions or not _grid_ready:
		return
	if player_node == null or _collision_pool.is_empty():
		return

	var p_pos := player_node.global_position
	if p_pos.distance_squared_to(_last_player_pos) < UPDATE_THRESHOLD_SQ:
		return

	_last_player_pos = p_pos
	_update_collision_pool(p_pos)


func _collect_tree_sources_and_setup_visibility() -> Array[Dictionary]:
	var sources: Array[Dictionary] = []

	for child in get_children():
		if not (child is MultiMeshInstance3D):
			continue
		var mmi := child as MultiMeshInstance3D
		var mm := mmi.multimesh
		if mm == null or mm.mesh == null:
			continue

		var mesh_path := mm.mesh.resource_path.to_lower()
		var is_bush := mesh_path.contains("bush")

		_apply_psx_tree_material(mmi, mm.mesh)

		if is_bush:
			mmi.visibility_range_end = bush_visibility_distance
			mmi.visibility_range_end_margin = 20.0
			mmi.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
			continue

		mmi.visibility_range_end = 0.0
		if mm.instance_count > 0 and mm.transform_format == MultiMesh.TRANSFORM_3D:
			sources.append({
				"buffer": mm.buffer,
				"xform": mmi.global_transform,
			})

	return sources


func _build_tree_grid_worker(sources: Array[Dictionary]) -> void:
	var grid: Dictionary = {}

	for src in sources:
		var buf: PackedFloat32Array = src["buffer"]
		var mmi_global: Transform3D = src["xform"]
		var mmi_basis := mmi_global.basis
		var count := buf.size() / 12

		for i in count:
			var idx := i * 12
			var local_pos := Vector3(buf[idx + 3], buf[idx + 7], buf[idx + 11])
			var local_up := Vector3(buf[idx + 1], buf[idx + 5], buf[idx + 9])
			if local_up.length() < min_collider_tree_scale:
				continue

			var world_pos := mmi_global * local_pos
			var world_up := (mmi_basis * local_up).normalized()
			if world_up.length_squared() < 0.001:
				world_up = Vector3.UP

			var fwd := Vector3.FORWARD
			if absf(world_up.dot(fwd)) > 0.99:
				fwd = Vector3.RIGHT
			var basis := Basis()
			basis.y = world_up
			basis.x = fwd.cross(world_up).normalized()
			basis.z = world_up.cross(basis.x).normalized()
			basis = basis.orthonormalized()

			var col_xform := Transform3D(basis, world_pos)
			var cell := _pos_to_cell(world_pos)
			if not grid.has(cell):
				grid[cell] = []
			(grid[cell] as Array).append(col_xform)

	call_deferred("_on_grid_ready", grid)


func _on_grid_ready(grid: Dictionary) -> void:
	_tree_grid = grid
	_grid_ready = true
	_last_player_pos = Vector3(1e9, 1e9, 1e9)


func _init_collision_pool() -> void:
	var shared_shape := CapsuleShape3D.new()
	shared_shape.radius = trunk_radius
	shared_shape.height = trunk_height

	for i in collision_pool_size:
		var body := StaticBody3D.new()
		body.name = "TreeCol_%d" % i
		body.collision_layer = 1
		body.collision_mask = 0

		var shape := CollisionShape3D.new()
		shape.shape = shared_shape
		shape.position = Vector3(0.0, trunk_height * 0.5, 0.0)
		shape.disabled = true

		body.add_child(shape)
		add_child(body)
		_collision_pool.append(body)
		_collision_shapes.append(shape)


func _update_collision_pool(player_pos: Vector3) -> void:
	var center_cell := _pos_to_cell(player_pos)
	var radius_sq := collision_radius * collision_radius
	var candidates: Array = []

	for dx in range(-1, 2):
		for dy in range(-1, 2):
			for dz in range(-1, 2):
				var cell := center_cell + Vector3i(dx, dy, dz)
				if not _tree_grid.has(cell):
					continue
				var list: Array = _tree_grid[cell]
				for xform in list:
					var d_sq := (xform as Transform3D).origin.distance_squared_to(player_pos)
					if d_sq <= radius_sq:
						candidates.append([d_sq, xform])

	candidates.sort_custom(func(a: Array, b: Array) -> bool: return a[0] < b[0])

	var active_count := mini(candidates.size(), _collision_pool.size())
	for i in _collision_pool.size():
		if i < active_count:
			_collision_pool[i].global_transform = candidates[i][1]
			_collision_shapes[i].disabled = false
		else:
			_collision_shapes[i].disabled = true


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


func _pos_to_cell(pos: Vector3) -> Vector3i:
	return Vector3i(
		floori(pos.x / CELL_SIZE),
		floori(pos.y / CELL_SIZE),
		floori(pos.z / CELL_SIZE)
	)


func _on_generate(_v: bool) -> void:
	if _v and Engine.is_editor_hint():
		_generate_standard()
		call_deferred("set", "_generate", false)


func _on_clear(_v: bool) -> void:
	if _v and Engine.is_editor_hint():
		for c in get_children():
			if c is MultiMeshInstance3D:
				c.queue_free()
		print("🗑️ Очищено.")
		call_deferred("set", "_clear", false)


func _generate_standard() -> void:
	if not palette_node or not target_mesh or not target_mesh.mesh:
		push_error("❌ Не назначены источники!")
		return

	for c in get_children():
		if c is MultiMeshInstance3D:
			remove_child(c)
			c.queue_free()

	var meshes: Array[Mesh] = []
	var mesh_names := PackedStringArray()
	for c in palette_node.get_children():
		if c is MeshInstance3D and c.mesh and not meshes.has(c.mesh):
			meshes.append(c.mesh)
			mesh_names.append(c.name)
	if meshes.is_empty():
		push_error("❌ Палитра пуста!")
		return

	var positions := PackedVector3Array()
	var normals   := PackedVector3Array()
	var sampled_surface_ids := PackedInt32Array()
	_sample_local(target_mesh.mesh, max_instances, positions, normals, sampled_surface_ids)

	if positions.is_empty():
		push_error("❌ Не сгенерировано точек!")
		return
	print("✅ Точек: %d" % positions.size())

	var assignments: Array = []
	for i in meshes.size():
		assignments.append(PackedInt32Array())
	for j in positions.size():
		var eligible: Array[int] = []
		var sampled_id := sampled_surface_ids[j]
		for mesh_index in meshes.size():
			var mesh_name := mesh_names[mesh_index]
			var rule: Variant = surface_ids_by_mesh.get(mesh_name, allowed_surface_ids)
			var permitted: PackedInt32Array = allowed_surface_ids
			if rule is PackedInt32Array and not (rule as PackedInt32Array).is_empty():
				permitted = rule as PackedInt32Array
			if permitted.is_empty() or permitted.has(sampled_id):
				eligible.append(mesh_index)
		if not eligible.is_empty():
			assignments[eligible[randi() % eligible.size()]].append(j)

	for i in range(meshes.size()):
		var indices: PackedInt32Array = assignments[i]
		if indices.is_empty(): continue

		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.instance_count   = indices.size()
		mm.mesh             = meshes[i]

		var buf := PackedFloat32Array()
		buf.resize(indices.size() * 12)

		for k in indices.size():
			var j := indices[k]
			var up := (-positions[j]).normalized() if align_to_center else normals[j]
			if not align_to_center and invert_normal_for_hollow:
				up = -up
			up = up.normalized()

			var fwd := Vector3.FORWARD
			if abs(up.dot(fwd)) > 0.99: fwd = Vector3.RIGHT
			var basis := Basis()
			basis.y = up
			basis.x = fwd.cross(up).normalized()
			basis.z = up.cross(basis.x).normalized()
			basis = basis.orthonormalized()

			if random_rotation_y:
				basis = basis.rotated(up, randf_range(0.0, TAU))

			var s := randf_range(scale_min, scale_max)
			basis = basis.scaled(Vector3.ONE * s)

			var p := positions[j]
			var idx := k * 12
			buf[idx + 0] = basis.x.x; buf[idx + 1] = basis.y.x; buf[idx + 2] = basis.z.x; buf[idx + 3] = p.x
			buf[idx + 4] = basis.x.y; buf[idx + 5] = basis.y.y; buf[idx + 6] = basis.z.y; buf[idx + 7] = p.y
			buf[idx + 8] = basis.x.z; buf[idx + 9] = basis.y.z; buf[idx + 10] = basis.z.z; buf[idx + 11] = p.z

		mm.buffer = buf

		var mmi := MultiMeshInstance3D.new()
		mmi.name        = "MMI_%d" % i
		mmi.multimesh   = mm
		mmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		mmi.transform   = target_mesh.transform
		add_child(mmi)
		if Engine.is_editor_hint() and get_tree().edited_scene_root:
			mmi.owner = get_tree().edited_scene_root

	print("🎉 Готово: %d MMI создано." % meshes.size())


func _sample_local(mesh: Mesh, limit: int,
		out_pos: PackedVector3Array, out_norm: PackedVector3Array, out_surface_ids: PackedInt32Array) -> void:
	if density <= 0.0 or limit <= 0: return

	var mask_img: Image = null
	var img_w := 1; var img_h := 1
	if mask_texture:
		mask_img = mask_texture.get_image()
		if mask_img:
			if mask_img.is_compressed(): mask_img.decompress()
			img_w = mask_img.get_width()
			img_h = mask_img.get_height()
		else:
			push_warning("⚠️ Не удалось получить Image — отключи Compress → Disabled")

	var m1_img: Image = null
	if exclude_roads and masks_01_texture:
		m1_img = masks_01_texture.get_image()
		if m1_img and m1_img.is_compressed(): m1_img.decompress()

	var m2_img: Image = null
	if exclude_deep_snow and masks_02_texture:
		m2_img = masks_02_texture.get_image()
		if m2_img and m2_img.is_compressed(): m2_img.decompress()

	var face_data: Array = []
	var total_area := 0.0

	for s in range(mesh.get_surface_count()):
		var mdt := MeshDataTool.new()
		if mdt.create_from_surface(mesh, s) != OK: continue
		for i in range(mdt.get_face_count()):
			var v0 := mdt.get_vertex(mdt.get_face_vertex(i, 0))
			var v1 := mdt.get_vertex(mdt.get_face_vertex(i, 1))
			var v2 := mdt.get_vertex(mdt.get_face_vertex(i, 2))

			var uv0 := mdt.get_vertex_uv(mdt.get_face_vertex(i, 0))
			var uv1 := mdt.get_vertex_uv(mdt.get_face_vertex(i, 1))
			var uv2 := mdt.get_vertex_uv(mdt.get_face_vertex(i, 2))

			# Surface ID is stored in UV2.x and is constant per face.
			var su0 := mdt.get_vertex_uv2(mdt.get_face_vertex(i, 0))
			var su1 := mdt.get_vertex_uv2(mdt.get_face_vertex(i, 1))
			var su2 := mdt.get_vertex_uv2(mdt.get_face_vertex(i, 2))
			var surface_id := clampi(int(floor(clampf((su0.x + su1.x + su2.x) / 3.0, 0.0, 0.999999) * 64.0)), 0, 63)

			var e1 := v1 - v0; var e2 := v2 - v0
			var n  := e1.cross(e2).normalized()
			var a  := 0.5 * e1.cross(e2).length()
			if a < 0.01: continue

			face_data.append([v0, v1, v2, uv0, uv1, uv2, n, a, surface_id])
			total_area += a

	if face_data.is_empty(): return
	print("📐 Граней: %d  |  Площадь: %.1f" % [face_data.size(), total_area])

	var target_count = min(limit, int(total_area * density * 1000.0))
	if target_count == 0:
		push_warning("⚠️ target_count = 0, увеличь density")
		return

	var cum_weights := PackedFloat32Array()
	cum_weights.resize(face_data.size())
	var acc := 0.0
	for i in face_data.size():
		acc += face_data[i][7]
		cum_weights[i] = acc

	var placed := 0; var attempts := 0;
	var max_attempts = target_count * 25
	var spacing_grid: Dictionary = {}
	var use_spacing := min_spacing > 0.05
	var spacing_sq := min_spacing * min_spacing
	var cell_sz := maxf(min_spacing, 1.0)

	while placed < target_count and attempts < max_attempts:
		attempts += 1
		var r_area := randf() * total_area
		var lo := 0; var hi := cum_weights.size() - 1
		while lo < hi:
			var mid := (lo + hi) / 2
			if cum_weights[mid] < r_area: lo = mid + 1
			else: hi = mid

		# ✅ ИСПРАВЛЕНО: добавлено имя переменной `data`
		var data: Array = face_data[lo]
		var v0: Vector3 = data[0]; var v1: Vector3 = data[1]; var v2: Vector3 = data[2]
		var uv0: Vector2 = data[3]; var uv1: Vector2 = data[4]; var uv2: Vector2 = data[5]
		var normal: Vector3 = data[6]
		var sample_surface_id: int = data[8]

		var r1 := sqrt(randf())
		var r2 := randf()
		var w0 := 1.0 - r1
		var w1 := r1 * (1.0 - r2)
		var w2 := r1 * r2

		var point := v0 * w0 + v1 * w1 + v2 * w2

		var uv    := uv0 * w0 + uv1 * w1 + uv2 * w2
		var u_norm := fposmod(uv.x, 1.0)
		var v_norm := fposmod(uv.y, 1.0)

		if m1_img:
			var x1 := clampi(int(u_norm * m1_img.get_width()), 0, m1_img.get_width() - 1)
			var y1 := clampi(int(v_norm * m1_img.get_height()), 0, m1_img.get_height() - 1)
			if m1_img.get_pixel(x1, y1).b > road_threshold:
				continue

		if m2_img:
			var x2 := clampi(int(u_norm * m2_img.get_width()), 0, m2_img.get_width() - 1)
			var y2 := clampi(int(v_norm * m2_img.get_height()), 0, m2_img.get_height() - 1)
			var m2 := m2_img.get_pixel(x2, y2)
			if m2.a > 0.2 and m2.g > 0.55:
				continue

		if mask_img:
			var px := clampi(int(uv.x * img_w), 0, img_w - 1)
			var py_raw := uv.y if mask_flip_y else 1.0 - uv.y
			var py := clampi(int(py_raw * img_h), 0, img_h - 1)

			var mask_val := mask_img.get_pixel(px, py).r
			if mask_val < 0.1 or randf() > mask_val:
				continue

		if use_spacing:
			var cx := floori(point.x / cell_sz)
			var cy := floori(point.y / cell_sz)
			var cz := floori(point.z / cell_sz)
			var too_close := false
			for dx in range(-1, 2):
				for dy in range(-1, 2):
					for dz in range(-1, 2):
						var key := Vector3i(cx + dx, cy + dy, cz + dz)
						if spacing_grid.has(key):
							for existing: Vector3 in spacing_grid[key]:
								if existing.distance_squared_to(point) < spacing_sq:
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
			(spacing_grid[own_key] as Array).append(point)

		out_pos.push_back(point)
		out_norm.push_back(normal)
		out_surface_ids.push_back(sample_surface_id)
		placed += 1

	print("📍 Размещено: %d  |  Попыток: %d" % [placed, attempts])
