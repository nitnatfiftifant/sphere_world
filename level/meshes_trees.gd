@tool
extends Node3D

@export_category("Источники")
@export var palette_node: Node3D
@export var target_mesh: MeshInstance3D ## Необязательный явный источник; если пусто, меши ищутся автоматически.
@export var target_mesh_root: Node3D ## Необязательный корень импортированной геометрии мира.
@export var mask_texture: Texture2D
@export var masks_01_texture: Texture2D = preload("res://assets/sphere_terrain/grass_mud_road_mask.png")
@export var masks_02_texture: Texture2D = preload("res://assets/sphere_terrain/snow_ground_snow_swamp_mask.png")

@export_category("Фильтры Scatter")
@export var allowed_scatter_tags: PackedInt32Array = PackedInt32Array() ## Пустой список = разрешены все поверхности.
@export var scatter_tags_by_mesh: Dictionary = {} ## Имя дочернего MeshInstance3D -> PackedInt32Array или Array[int] разрешённых тегов.

@export_category("Устаревшие фильтры Surface ID")
@export var allowed_surface_ids: PackedInt32Array = PackedInt32Array() ## Оставлено для совместимости со старой сценой; больше не используется.
@export var surface_ids_by_mesh: Dictionary = {} ## Оставлено для совместимости со старой сценой; больше не используется.

@export_category("Устаревшие UV-фильтры")
@export var use_legacy_uv_filters: bool = false ## Включает старые UV-маски дополнительно к Scatter-тегам. По умолчанию выключено.
@export var exclude_roads: bool = false ## Устаревший фильтр, работает только при use_legacy_uv_filters.
@export var road_threshold: float = 0.25
@export var exclude_deep_snow: bool = false ## Устаревший фильтр, работает только при use_legacy_uv_filters.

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
const SCATTER_TAG_COUNT := 64
const SCATTER_WORD_COUNT := 4
const SCATTER_BITS_PER_WORD := 16
const SCATTER_FLOAT_SCALE := 65535.0

@export_category("Действия")
@export var _generate: bool = false : set = _on_generate
@export var _clear: bool = false : set = _on_clear
@export var _validate_scatter: bool = false : set = _on_validate_scatter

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
		print("[Scatter] Generated instances cleared.")
		call_deferred("set", "_clear", false)


func _on_validate_scatter(_v: bool) -> void:
	if _v and Engine.is_editor_hint():
		_validate_scatter_data()
		call_deferred("set", "_validate_scatter", false)


func _get_scene_root_for_scatter() -> Node:
	var scene_tree := get_tree()
	if scene_tree == null:
		return null
	if Engine.is_editor_hint() and scene_tree.edited_scene_root != null:
		return scene_tree.edited_scene_root
	return scene_tree.current_scene


func _is_collision_mesh_instance(mesh_instance: MeshInstance3D, stop_at: Node = null) -> bool:
	var current: Node = mesh_instance
	while current != null and current != stop_at:
		if String(current.name).to_lower().ends_with("-col"):
			return true
		current = current.get_parent()
	return false


func _mesh_has_scatter_payload(mesh: Mesh) -> bool:
	if mesh == null:
		return false
	for surface_index in range(mesh.get_surface_count()):
		if mesh.surface_get_primitive_type(surface_index) != Mesh.PRIMITIVE_TRIANGLES:
			continue
		var arrays: Array = mesh.surface_get_arrays(surface_index)
		if arrays.is_empty() or arrays.size() <= Mesh.ARRAY_CUSTOM0:
			continue
		var vertex_value: Variant = arrays[Mesh.ARRAY_VERTEX]
		var custom_value: Variant = arrays[Mesh.ARRAY_CUSTOM0]
		if not (vertex_value is PackedVector3Array) or not (custom_value is PackedFloat32Array):
			continue
		var vertices: PackedVector3Array = vertex_value
		var custom0: PackedFloat32Array = custom_value
		if vertices.size() > 0 and custom0.size() == vertices.size() * SCATTER_WORD_COUNT:
			return true
	return false


func _collect_mesh_instances(root_node: Node, out_meshes: Array[MeshInstance3D], stop_at: Node = null) -> void:
	if root_node == null:
		return
	if root_node is MeshInstance3D:
		var root_mesh := root_node as MeshInstance3D
		if root_mesh.mesh != null and not _is_collision_mesh_instance(root_mesh, stop_at):
			out_meshes.append(root_mesh)
	for node in root_node.find_children("*", "MeshInstance3D", true, false):
		var mesh_instance := node as MeshInstance3D
		if mesh_instance == null or mesh_instance.mesh == null:
			continue
		if _is_collision_mesh_instance(mesh_instance, stop_at):
			continue
		if not out_meshes.has(mesh_instance):
			out_meshes.append(mesh_instance)


func _resolve_target_meshes() -> Array[MeshInstance3D]:
	var candidates: Array[MeshInstance3D] = []
	if target_mesh != null:
		if target_mesh.mesh != null and not _is_collision_mesh_instance(target_mesh):
			candidates.append(target_mesh)
		else:
			push_warning("[Scatter] target_mesh is assigned but has no usable mesh.")
		return candidates

	var scene_root := _get_scene_root_for_scatter()
	var search_root: Node = target_mesh_root
	if search_root == null:
		# Stable path in the current level.tscn: Level/Untitled is the imported
		# planet GLB. MeshesTrees lives at Level/Bioms/MeshesTrees.
		var direct_world_root := get_node_or_null("../../Untitled")
		if direct_world_root != null:
			search_root = direct_world_root
	if search_root == null and scene_root != null:
		# Fallback for renamed/restructured level scenes.
		for known_name in ["Untitled", "SphereWorld", "sphere_world"]:
			var known_root := scene_root.find_child(known_name, true, false)
			if known_root != null:
				search_root = known_root
				break

	if search_root == null and scene_root != null:
		# Older scenes may expose the terrain mesh through SurfaceSystem.
		var surface_system := scene_root.find_child("SurfaceSystem", true, false)
		if surface_system != null:
			var surface_mesh: Variant = surface_system.get("terrain_mesh_instance")
			if surface_mesh is MeshInstance3D:
				candidates.append(surface_mesh)
			elif surface_mesh is Node:
				search_root = surface_mesh

	if search_root == null:
		search_root = scene_root
	_collect_mesh_instances(search_root, candidates, search_root)

	var tagged_meshes: Array[MeshInstance3D] = []
	for mesh_instance in candidates:
		if _mesh_has_scatter_payload(mesh_instance.mesh):
			tagged_meshes.append(mesh_instance)

	# If the named GLB root has no Scatter payload, try a scene-wide search. This
	# handles renamed/reparented imported GLBs without including untagged props.
	if tagged_meshes.is_empty() and scene_root != null and search_root != scene_root:
		var scene_candidates: Array[MeshInstance3D] = []
		_collect_mesh_instances(scene_root, scene_candidates, scene_root)
		for mesh_instance in scene_candidates:
			if _mesh_has_scatter_payload(mesh_instance.mesh):
				tagged_meshes.append(mesh_instance)

	if not tagged_meshes.is_empty():
		return tagged_meshes
	return candidates


func _get_mesh_area_in_scatter_space(mesh: Mesh, mesh_to_scatter: Transform3D) -> float:
	if mesh == null:
		return 0.0
	var total_area := 0.0
	for surface_index in range(mesh.get_surface_count()):
		if mesh.surface_get_primitive_type(surface_index) != Mesh.PRIMITIVE_TRIANGLES:
			continue
		var arrays: Array = mesh.surface_get_arrays(surface_index)
		if arrays.is_empty():
			continue
		var vertex_value: Variant = arrays[Mesh.ARRAY_VERTEX]
		if not (vertex_value is PackedVector3Array):
			continue
		var vertices: PackedVector3Array = vertex_value
		var indices := PackedInt32Array()
		var index_value: Variant = arrays[Mesh.ARRAY_INDEX]
		if index_value is PackedInt32Array and not (index_value as PackedInt32Array).is_empty():
			indices = index_value
		else:
			indices.resize(vertices.size())
			for vertex_index in vertices.size():
				indices[vertex_index] = vertex_index
		for triangle_index in range(int(indices.size() / 3)):
			var base := triangle_index * 3
			var i0 := indices[base]
			var i1 := indices[base + 1]
			var i2 := indices[base + 2]
			if i0 < 0 or i1 < 0 or i2 < 0 or i0 >= vertices.size() or i1 >= vertices.size() or i2 >= vertices.size():
				continue
			var v0 := mesh_to_scatter * vertices[i0]
			var v1 := mesh_to_scatter * vertices[i1]
			var v2 := mesh_to_scatter * vertices[i2]
			var area := 0.5 * (v1 - v0).cross(v2 - v0).length()
			if area >= 0.01:
				total_area += area
	return total_area


func _validate_scatter_data() -> void:
	var mesh_instances := _resolve_target_meshes()
	if mesh_instances.is_empty():
		push_error("[Scatter] No target mesh found. Expected the imported world GLB under `Untitled`, or assign target_mesh / target_mesh_root.")
		return

	var total_valid_surfaces := 0
	var total_surfaces := 0
	for mesh_instance in mesh_instances:
		var mesh := mesh_instance.mesh
		var valid_surfaces := 0
		var mesh_surface_count := mesh.get_surface_count()
		var tag_face_counts := PackedInt32Array()
		tag_face_counts.resize(SCATTER_TAG_COUNT)
		var tagged_face_count := 0
		var triangle_count := 0
		for surface_index in range(mesh_surface_count):
			if mesh.surface_get_primitive_type(surface_index) != Mesh.PRIMITIVE_TRIANGLES:
				continue
			var arrays: Array = mesh.surface_get_arrays(surface_index)
			if arrays.is_empty() or arrays.size() <= Mesh.ARRAY_CUSTOM0:
				continue
			var vertex_value: Variant = arrays[Mesh.ARRAY_VERTEX]
			var custom_value: Variant = arrays[Mesh.ARRAY_CUSTOM0]
			if not (vertex_value is PackedVector3Array) or not (custom_value is PackedFloat32Array):
				continue
			var vertices: PackedVector3Array = vertex_value
			var custom0: PackedFloat32Array = custom_value
			if custom0.size() != vertices.size() * SCATTER_WORD_COUNT:
				continue
			valid_surfaces += 1
			var index_value: Variant = arrays[Mesh.ARRAY_INDEX]
			var indices := PackedInt32Array()
			if index_value is PackedInt32Array and not (index_value as PackedInt32Array).is_empty():
				indices = index_value
			else:
				indices.resize(vertices.size())
				for vertex_index in vertices.size():
					indices[vertex_index] = vertex_index
			for triangle_index in range(int(indices.size() / 3)):
				var base := triangle_index * 3
				var i0 := indices[base]
				var i1 := indices[base + 1]
				var i2 := indices[base + 2]
				if i0 < 0 or i1 < 0 or i2 < 0 or i0 >= vertices.size() or i1 >= vertices.size() or i2 >= vertices.size():
					continue
				triangle_count += 1
				var has_any_tag := false
				for word_index in SCATTER_WORD_COUNT:
					var averaged := (custom0[i0 * SCATTER_WORD_COUNT + word_index]
						+ custom0[i1 * SCATTER_WORD_COUNT + word_index]
						+ custom0[i2 * SCATTER_WORD_COUNT + word_index]) / 3.0
					var word := clampi(roundi(averaged * SCATTER_FLOAT_SCALE), 0, 65535)
					for bit_index in SCATTER_BITS_PER_WORD:
						if (word & (1 << bit_index)) != 0:
							tag_face_counts[word_index * SCATTER_BITS_PER_WORD + bit_index] += 1
							has_any_tag = true
				if has_any_tag:
					tagged_face_count += 1
		total_valid_surfaces += valid_surfaces
		total_surfaces += mesh_surface_count
		var tags_found := PackedStringArray()
		for tag_index in SCATTER_TAG_COUNT:
			if tag_face_counts[tag_index] > 0:
				tags_found.append("%02d:%d" % [tag_index, tag_face_counts[tag_index]])
		print("[Scatter] %s | surfaces with RGBA_FLOAT payload: %d/%d | triangles: %d | tagged triangles: %d | tags: %s" % [mesh_instance.get_path(), valid_surfaces, mesh_surface_count, triangle_count, tagged_face_count, ", ".join(tags_found)])

	if total_valid_surfaces == 0:
		push_error("[Scatter] No RGBA_FLOAT payload found in ARRAY_CUSTOM0. Re-export the world GLB using the unified Blender export preparation (UV2 + UV3 as TEXCOORD_2/3).")
	else:
		print("[Scatter] Validation complete: %d/%d surfaces contain Scatter data." % [total_valid_surfaces, total_surfaces])


func _generate_standard() -> void:
	if palette_node == null:
		push_error("[Scatter] Palette node is not assigned.")
		return

	var target_meshes := _resolve_target_meshes()
	if target_meshes.is_empty():
		push_error("[Scatter] No target mesh with Scatter data found. Assign target_mesh / target_mesh_root or check the imported GLB.")
		return
	var valid_target_meshes: Array[MeshInstance3D] = []
	for mesh_instance in target_meshes:
		if _mesh_has_scatter_payload(mesh_instance.mesh):
			valid_target_meshes.append(mesh_instance)
		else:
			push_warning("[Scatter] Skipping %s: ARRAY_CUSTOM0 does not contain four Scatter float channels. Re-export this mesh from Blender." % mesh_instance.get_path())
	target_meshes = valid_target_meshes
	if target_meshes.is_empty():
		push_error("[Scatter] The imported world mesh has no Scatter payload. Re-export from Blender with the unified Prepare for Godot Export button.")
		return

	var meshes: Array[Mesh] = []
	var mesh_names := PackedStringArray()
	for child in palette_node.get_children():
		if child is MeshInstance3D and (child as MeshInstance3D).mesh != null and not meshes.has((child as MeshInstance3D).mesh):
			meshes.append((child as MeshInstance3D).mesh)
			mesh_names.append(child.name)
	if meshes.is_empty():
		push_error("[Scatter] Palette is empty. Add MeshInstance3D children to palette_node.")
		return

	var sources: Array[Dictionary] = []
	var total_area := 0.0
	var scatter_inverse := global_transform.affine_inverse()
	for mesh_instance in target_meshes:
		var mesh_to_scatter := scatter_inverse * mesh_instance.global_transform
		var area := _get_mesh_area_in_scatter_space(mesh_instance.mesh, mesh_to_scatter)
		if area <= 0.01:
			continue
		sources.append({
			"mesh_instance": mesh_instance,
			"mesh_to_scatter": mesh_to_scatter,
			"area": area,
		})
		total_area += area

	if sources.is_empty() or total_area <= 0.01:
		push_error("[Scatter] Target meshes contain no usable triangle geometry.")
		return

	var total_target_count := mini(max_instances, int(total_area * density * 1000.0))
	if total_target_count <= 0:
		push_warning("[Scatter] Target count is zero. Increase density or check mesh area.")
		return

	var positions := PackedVector3Array()
	var normals := PackedVector3Array()
	var sampled_scatter_masks := PackedInt32Array()
	var remaining_count := total_target_count
	for source_index in sources.size():
		var source: Dictionary = sources[source_index]
		var allocated_count := remaining_count
		if source_index < sources.size() - 1:
			allocated_count = mini(remaining_count, maxi(0, roundi(float(total_target_count) * float(source["area"]) / total_area)))
		remaining_count -= allocated_count
		if allocated_count <= 0:
			continue
		var source_positions := PackedVector3Array()
		var source_normals := PackedVector3Array()
		var source_masks := PackedInt32Array()
		var mesh_instance := source["mesh_instance"] as MeshInstance3D
		_sample_local(mesh_instance.mesh, allocated_count, source_positions, source_normals, source_masks, source["mesh_to_scatter"])
		positions.append_array(source_positions)
		normals.append_array(source_normals)
		sampled_scatter_masks.append_array(source_masks)

	if positions.is_empty():
		push_error("[Scatter] No points were sampled. Check triangle data, density, and min_spacing.")
		return
	print("[Scatter] Sampled %d points from %d world mesh(es), surface area %.1f." % [positions.size(), sources.size(), total_area])

	var assignments: Array = []
	for i in meshes.size():
		assignments.append(PackedInt32Array())

	for sample_index in positions.size():
		var eligible: Array[int] = []
		for mesh_index in meshes.size():
			var mesh_name := mesh_names[mesh_index]
			var permitted := _get_allowed_tags_for_mesh(mesh_name)
			if permitted.is_empty() or _scatter_mask_matches(sampled_scatter_masks, sample_index, permitted):
				eligible.append(mesh_index)
		if not eligible.is_empty():
			assignments[eligible[randi() % eligible.size()]].append(sample_index)

	var assigned_sample_count := 0
	for mesh_index in range(meshes.size()):
		var assigned_indices: PackedInt32Array = assignments[mesh_index]
		assigned_sample_count += assigned_indices.size()
	if assigned_sample_count == 0:
		push_warning("[Scatter] No samples match the configured Scatter tags. Previous generated instances were kept.")
		return

	# Replace the previous generated result only after the new rules produced
	# at least one valid assignment. This avoids deleting the last good result
	# when the user enters an incorrect tag ID.
	for child in get_children():
		if child is MultiMeshInstance3D:
			remove_child(child)
			child.queue_free()

	var created_multimesh_count := 0
	for mesh_index in range(meshes.size()):
		var indices: PackedInt32Array = assignments[mesh_index]
		if indices.is_empty():
			continue

		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.instance_count = indices.size()
		mm.mesh = meshes[mesh_index]

		var buffer := PackedFloat32Array()
		buffer.resize(indices.size() * 12)
		for instance_index in indices.size():
			var sample_index := indices[instance_index]
			var up := (-positions[sample_index]).normalized() if align_to_center else normals[sample_index]
			if not align_to_center and invert_normal_for_hollow:
				up = -up
			up = up.normalized()

			var forward := Vector3.FORWARD
			if absf(up.dot(forward)) > 0.99:
				forward = Vector3.RIGHT
			var basis := Basis()
			basis.y = up
			basis.x = forward.cross(up).normalized()
			basis.z = up.cross(basis.x).normalized()
			basis = basis.orthonormalized()
			if random_rotation_y:
				basis = basis.rotated(up, randf_range(0.0, TAU))
			var scale_value := randf_range(scale_min, scale_max)
			basis = basis.scaled(Vector3.ONE * scale_value)

			var position := positions[sample_index]
			var buffer_index := instance_index * 12
			buffer[buffer_index + 0] = basis.x.x; buffer[buffer_index + 1] = basis.y.x; buffer[buffer_index + 2] = basis.z.x; buffer[buffer_index + 3] = position.x
			buffer[buffer_index + 4] = basis.x.y; buffer[buffer_index + 5] = basis.y.y; buffer[buffer_index + 6] = basis.z.y; buffer[buffer_index + 7] = position.y
			buffer[buffer_index + 8] = basis.x.z; buffer[buffer_index + 9] = basis.y.z; buffer[buffer_index + 10] = basis.z.z; buffer[buffer_index + 11] = position.z

		mm.buffer = buffer
		var multimesh_instance := MultiMeshInstance3D.new()
		multimesh_instance.name = "MMI_%d" % mesh_index
		multimesh_instance.multimesh = mm
		multimesh_instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		multimesh_instance.transform = Transform3D.IDENTITY
		add_child(multimesh_instance)
		if Engine.is_editor_hint() and get_tree().edited_scene_root:
			multimesh_instance.owner = get_tree().edited_scene_root
		created_multimesh_count += 1

	# The scene kept this node hidden to suppress old generated instances. New
	# MultiMeshes should become visible after a successful generation.
	visible = true
	print("[Scatter] Done: %d MultiMesh node(s) created, %d/%d samples assigned." % [created_multimesh_count, assigned_sample_count, positions.size()])

func _get_allowed_tags_for_mesh(mesh_name: String) -> PackedInt32Array:
	var rule: Variant = scatter_tags_by_mesh.get(mesh_name, null)
	if rule is PackedInt32Array:
		var packed_rule: PackedInt32Array = rule
		if not packed_rule.is_empty():
			return packed_rule
	if rule is Array and not rule.is_empty():
		var converted := PackedInt32Array()
		for value in rule:
			converted.append(int(value))
		if not converted.is_empty():
			return converted
	return allowed_scatter_tags


func _scatter_mask_matches(masks: PackedInt32Array, sample_index: int, allowed_tags: PackedInt32Array) -> bool:
	var base_index := sample_index * SCATTER_WORD_COUNT
	if base_index + SCATTER_WORD_COUNT > masks.size():
		return false
	for tag_value in allowed_tags:
		var tag := int(tag_value)
		if tag < 0 or tag >= SCATTER_TAG_COUNT:
			continue
		var word_index := base_index + (tag >> 4)
		var bit_index := tag & 15
		if (masks[word_index] & (1 << bit_index)) != 0:
			return true
	return false


func _sample_local(mesh: Mesh, limit: int,
		out_pos: PackedVector3Array, out_norm: PackedVector3Array,
		out_scatter_masks: PackedInt32Array,
		mesh_to_scatter: Transform3D = Transform3D.IDENTITY) -> void:
	if density <= 0.0 or limit <= 0:
		return

	out_pos.clear()
	out_norm.clear()
	out_scatter_masks.clear()

	var mask_img: Image = null
	var img_w := 1
	var img_h := 1
	if use_legacy_uv_filters and mask_texture:
		mask_img = mask_texture.get_image()
		if mask_img:
			if mask_img.is_compressed():
				mask_img.decompress()
			img_w = mask_img.get_width()
			img_h = mask_img.get_height()
		else:
			push_warning("⚠️ Не удалось получить Image — отключи Compress → Disabled")

	var m1_img: Image = null
	if use_legacy_uv_filters and exclude_roads and masks_01_texture:
		m1_img = masks_01_texture.get_image()
		if m1_img and m1_img.is_compressed():
			m1_img.decompress()

	var m2_img: Image = null
	if use_legacy_uv_filters and exclude_deep_snow and masks_02_texture:
		m2_img = masks_02_texture.get_image()
		if m2_img and m2_img.is_compressed():
			m2_img.decompress()

	var face_data: Array = []
	var total_area := 0.0

	for surface_index in range(mesh.get_surface_count()):
		if mesh.surface_get_primitive_type(surface_index) != Mesh.PRIMITIVE_TRIANGLES:
			continue

		var arrays: Array = mesh.surface_get_arrays(surface_index)
		if arrays.is_empty():
			continue

		var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
		var uv_value: Variant = arrays[Mesh.ARRAY_TEX_UV]
		var uvs := PackedVector2Array()
		if uv_value is PackedVector2Array:
			uvs = uv_value
		var custom_value: Variant = null
		if arrays.size() > Mesh.ARRAY_CUSTOM0:
			custom_value = arrays[Mesh.ARRAY_CUSTOM0]
		var custom0 := PackedFloat32Array()
		if custom_value is PackedFloat32Array:
			custom0 = custom_value

		var indices := PackedInt32Array()
		var index_value: Variant = arrays[Mesh.ARRAY_INDEX]
		if index_value is PackedInt32Array and not (index_value as PackedInt32Array).is_empty():
			indices = index_value
		else:
			indices.resize(vertices.size())
			for vertex_index in vertices.size():
				indices[vertex_index] = vertex_index

		if indices.size() < 3:
			continue

		var has_uv := uvs.size() == vertices.size()
		var has_scatter := custom0.size() == vertices.size() * SCATTER_WORD_COUNT
		if not has_scatter:
			push_warning("[Scatter] Surface %d of %s has no RGBA_FLOAT Scatter payload; its faces receive zero tags." % [surface_index, mesh.resource_path])

		for triangle_index in range(int(indices.size() / 3)):
			var base := triangle_index * 3
			var i0 := indices[base]
			var i1 := indices[base + 1]
			var i2 := indices[base + 2]
			if i0 < 0 or i1 < 0 or i2 < 0 or i0 >= vertices.size() or i1 >= vertices.size() or i2 >= vertices.size():
				continue

			var v0 := mesh_to_scatter * vertices[i0]
			var v1 := mesh_to_scatter * vertices[i1]
			var v2 := mesh_to_scatter * vertices[i2]
			var e1 := v1 - v0
			var e2 := v2 - v0
			var cross := e1.cross(e2)
			var area := 0.5 * cross.length()
			if area < 0.01:
				continue
			var normal := cross.normalized()

			var uv0 := uvs[i0] if has_uv else Vector2.ZERO
			var uv1 := uvs[i1] if has_uv else Vector2.ZERO
			var uv2 := uvs[i2] if has_uv else Vector2.ZERO
			var scatter_words := PackedInt32Array()
			for word_index in SCATTER_WORD_COUNT:
				var word := 0
				if has_scatter:
					var averaged := (custom0[i0 * SCATTER_WORD_COUNT + word_index]
						+ custom0[i1 * SCATTER_WORD_COUNT + word_index]
						+ custom0[i2 * SCATTER_WORD_COUNT + word_index]) / 3.0
					word = clampi(roundi(averaged * SCATTER_FLOAT_SCALE), 0, 65535)
				scatter_words.append(word)

			face_data.append([v0, v1, v2, uv0, uv1, uv2, normal, area,
				scatter_words[0], scatter_words[1], scatter_words[2], scatter_words[3]])
			total_area += area

	if face_data.is_empty():
		return
	print("📐 Треугольников: %d  |  Площадь: %.1f" % [face_data.size(), total_area])

	var target_count := mini(limit, int(total_area * density * 1000.0))
	if target_count == 0:
		push_warning("⚠️ target_count = 0, увеличь density")
		return

	var cumulative_areas := PackedFloat32Array()
	cumulative_areas.resize(face_data.size())
	var accumulated_area := 0.0
	for i in face_data.size():
		accumulated_area += face_data[i][7]
		cumulative_areas[i] = accumulated_area

	var placed := 0
	var attempts := 0
	var max_attempts := target_count * 25
	var spacing_grid: Dictionary = {}
	var use_spacing := min_spacing > 0.05
	var spacing_sq := min_spacing * min_spacing
	var cell_size := maxf(min_spacing, 1.0)

	while placed < target_count and attempts < max_attempts:
		attempts += 1
		var random_area := randf() * total_area
		var low := 0
		var high := cumulative_areas.size() - 1
		while low < high:
			var middle := (low + high) / 2
			if cumulative_areas[middle] < random_area:
				low = middle + 1
			else:
				high = middle

		var data: Array = face_data[low]
		var v0: Vector3 = data[0]
		var v1: Vector3 = data[1]
		var v2: Vector3 = data[2]
		var uv0: Vector2 = data[3]
		var uv1: Vector2 = data[4]
		var uv2: Vector2 = data[5]
		var normal: Vector3 = data[6]

		var random_root := sqrt(randf())
		var random_second := randf()
		var weight0 := 1.0 - random_root
		var weight1 := random_root * (1.0 - random_second)
		var weight2 := random_root * random_second
		var point := v0 * weight0 + v1 * weight1 + v2 * weight2
		var uv := uv0 * weight0 + uv1 * weight1 + uv2 * weight2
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
			var mask_value := mask_img.get_pixel(px, py).r
			if mask_value < 0.1 or randf() > mask_value:
				continue

		if use_spacing:
			var cx := floori(point.x / cell_size)
			var cy := floori(point.y / cell_size)
			var cz := floori(point.z / cell_size)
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
					if too_close:
						break
				if too_close:
					break
			if too_close:
				continue

			var own_key := Vector3i(cx, cy, cz)
			if not spacing_grid.has(own_key):
				spacing_grid[own_key] = []
			(spacing_grid[own_key] as Array).append(point)

		out_pos.push_back(point)
		out_norm.push_back(normal)
		out_scatter_masks.append(int(data[8]))
		out_scatter_masks.append(int(data[9]))
		out_scatter_masks.append(int(data[10]))
		out_scatter_masks.append(int(data[11]))
		placed += 1

	print("📍 Размещено точек: %d  |  Попыток: %d" % [placed, attempts])
