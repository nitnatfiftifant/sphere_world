@tool
extends Node3D

## Scatter generator for SphereWorld.
##
## Scene layout after the one-time cleanup:
##   MeshesTrees
##   ├── Palette   (PackedScene with source MeshInstance3D nodes)
##   └── Generated (generated MultiMeshInstance3D nodes)
##
## The source world mesh carries four RGBA_FLOAT custom channels in
## Mesh.ARRAY_CUSTOM0. Each channel stores one 16-bit word of the 64-tag mask.

const PALETTE_SCENE_PATH := "res://assets/trees/scatter_palette.tscn"
const TREE_PSX_SHADER := preload("res://assets/shaders/tree_psx.gdshader")

const SCATTER_TAG_COUNT := 64
const SCATTER_WORD_COUNT := 4
const SCATTER_BITS_PER_WORD := 16
const SCATTER_FLOAT_SCALE := 65535.0
const EXPECTED_PALETTE_MODEL_COUNT := 44

const GRID_CELL_SIZE := 25.0
const PLAYER_UPDATE_DISTANCE_SQ := 4.0

@export_category("Источники")
@export var target_mesh: MeshInstance3D
@export var target_mesh_root: Node3D
@export var palette_node: Node3D

@export_category("Scatter: правила")
@export var allowed_scatter_tags: PackedInt32Array = PackedInt32Array() ## Пусто = без общего ограничения.
@export var scatter_tags_by_mesh: Dictionary = {} ## Имя модели -> PackedInt32Array / Array[int]. Пустое правило наследует общий список.

@export_category("Scatter: размещение")
@export_range(0.01, 100.0, 0.01) var density_per_1000m2: float = 1.0
@export_range(100, 200000, 100) var max_instances: int = 150000
@export_range(0.0, 100.0, 0.1) var min_spacing: float = 0.0
@export_range(0.01, 10.0, 0.01) var scale_min: float = 0.45
@export_range(0.01, 10.0, 0.01) var scale_max: float = 0.75
@export var random_rotation_y: bool = true
@export var invert_normal_for_hollow: bool = true
@export_range(1, 100, 1) var max_sampling_attempts_per_instance: int = 30

@export_category("Runtime: видимость и коллизии")
@export var enable_tree_collisions: bool = true
@export_range(0, 256, 1) var collision_pool_size: int = 32
@export_range(1.0, 100.0, 1.0) var collision_radius: float = 20.0
@export_range(0.05, 2.0, 0.05) var trunk_radius: float = 0.18
@export_range(0.2, 20.0, 0.1) var trunk_height: float = 4.0
@export_range(0.0, 2.0, 0.05) var min_collider_tree_scale: float = 0.55
@export_range(0.0, 1000.0, 10.0) var bush_visibility_distance: float = 180.0
@export var tree_bottom_tint: Color = Color(0.24, 0.26, 0.30)
@export var tree_top_tint: Color = Color(0.95, 0.95, 0.92)
@export var player_node: Node3D

@export_category("Действия")
@export var _cleanup_scene: bool = false : set = _on_cleanup_scene
@export var _validate_scatter: bool = false : set = _on_validate_scatter
@export var _generate: bool = false : set = _on_generate
@export var _clear: bool = false : set = _on_clear

# Old serialized values are retained as hidden storage so the current level.tscn
# opens without invalid-property warnings. They are intentionally not used.
@export_storage var mask_texture: Texture2D
@export_storage var masks_01_texture: Texture2D
@export_storage var masks_02_texture: Texture2D
@export_storage var allowed_surface_ids: PackedInt32Array = PackedInt32Array()
@export_storage var surface_ids_by_mesh: Dictionary = {}
@export_storage var use_legacy_uv_filters: bool = false
@export_storage var exclude_roads: bool = false
@export_storage var road_threshold: float = 0.25
@export_storage var exclude_deep_snow: bool = false
@export_storage var mask_threshold: float = 0.15
@export_storage var mask_flip_x: bool = false
@export_storage var mask_flip_y: bool = true
@export_storage var mask_debug: bool = false
@export_storage var density: float = 0.001
@export_storage var align_to_center: bool = false

var _generated_node: Node3D
var _runtime_collisions_root: Node3D
var _tree_grid: Dictionary = {}
var _collision_pool: Array[StaticBody3D] = []
var _collision_shapes: Array[CollisionShape3D] = []
var _last_player_pos := Vector3(1e9, 1e9, 1e9)
var _grid_ready := false
var _grid_task_id := -1


func _ready() -> void:
	if Engine.is_editor_hint():
		return

	_generated_node = get_node_or_null("Generated") as Node3D
	if player_node == null:
		player_node = get_tree().get_first_node_in_group("player") as Node3D
	if player_node == null and get_tree().current_scene != null:
		player_node = get_tree().current_scene.get_node_or_null("Player") as Node3D

	var tree_sources := _collect_tree_sources_and_setup_visibility()
	if enable_tree_collisions and not tree_sources.is_empty() and collision_pool_size > 0:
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

	var player_position := player_node.global_position
	if player_position.distance_squared_to(_last_player_pos) < PLAYER_UPDATE_DISTANCE_SQ:
		return

	_last_player_pos = player_position
	_update_collision_pool(player_position)


# -----------------------------------------------------------------------------
# EDITOR ACTIONS / SCENE MIGRATION
# -----------------------------------------------------------------------------

func _on_cleanup_scene(value: bool) -> void:
	if value and Engine.is_editor_hint():
		_cleanup_legacy_scene()
		call_deferred("set", "_cleanup_scene", false)


func _on_validate_scatter(value: bool) -> void:
	if value and Engine.is_editor_hint():
		_validate_scatter_data()
		call_deferred("set", "_validate_scatter", false)


func _on_generate(value: bool) -> void:
	if value and Engine.is_editor_hint():
		_generate_scatter()
		call_deferred("set", "_generate", false)


func _on_clear(value: bool) -> void:
	if value and Engine.is_editor_hint():
		_clear_generated()
		call_deferred("set", "_clear", false)


func _cleanup_legacy_scene() -> void:
	var edited_root := get_tree().edited_scene_root
	if edited_root == null:
		push_error("[Scatter] Open level.tscn before running scene cleanup.")
		return

	var palette_scene := load(PALETTE_SCENE_PATH) as PackedScene
	if palette_scene == null:
		push_error("[Scatter] Palette scene is missing: %s" % PALETTE_SCENE_PATH)
		return

	var palette := get_node_or_null("Palette") as Node3D
	var created_palette := false
	if palette == null:
		palette = palette_scene.instantiate() as Node3D
		if palette == null:
			push_error("[Scatter] Palette scene root must be Node3D.")
			return
		palette.name = "Palette"
		add_child(palette)
		palette.owner = edited_root
		created_palette = true

	var palette_mesh_count := _count_palette_meshes(palette)
	if palette_mesh_count != EXPECTED_PALETTE_MODEL_COUNT:
		if created_palette:
			remove_child(palette)
			palette.free()
		push_error("[Scatter] Expected %d palette models, found %d. Original scene was left unchanged." % [EXPECTED_PALETTE_MODEL_COUNT, palette_mesh_count])
		return

	var generated := get_node_or_null("Generated") as Node3D
	if generated == null:
		generated = Node3D.new()
		generated.name = "Generated"
		add_child(generated)
		generated.owner = edited_root

	# Move old generated MMI nodes into their own container. Their data is kept.
	# Remove the 44 old hidden source nodes; the new Palette scene references
	# the same .tres meshes, so geometry/material resources are not duplicated.
	for child in get_children().duplicate():
		if child == palette or child == generated:
			continue
		if child is MultiMeshInstance3D:
			remove_child(child)
			generated.add_child(child)
			child.owner = edited_root
		elif child is MeshInstance3D:
			remove_child(child)
			child.free()

	palette.visible = false
	generated.visible = true
	visible = true
	palette_node = palette
	_generated_node = generated
	if target_mesh_root == null:
		target_mesh_root = _resolve_world_root()
	if target_mesh_root == null:
		push_warning("[Scatter] Palette was migrated, but the world root could not be linked automatically. Assign target_mesh_root to the imported Untitled scene.")

	# Clear serialized links to the old UV-mask system.
	mask_texture = null
	masks_01_texture = null
	masks_02_texture = null
	allowed_surface_ids.clear()
	surface_ids_by_mesh.clear()
	use_legacy_uv_filters = false
	exclude_roads = false
	exclude_deep_snow = false

	print("[Scatter] Scene cleanup complete: %d palette models moved to Palette; generated MMI nodes are under Generated." % palette_mesh_count)
	print("[Scatter] Save level.tscn (Ctrl+S) to keep the cleaned hierarchy.")


func _count_palette_meshes(root: Node) -> int:
	var count := 0
	for child in root.get_children():
		if child is MeshInstance3D and (child as MeshInstance3D).mesh != null:
			count += 1
	return count


func _get_edited_scene_owner() -> Node:
	if not Engine.is_editor_hint():
		return null
	var edited_root := get_tree().edited_scene_root
	if edited_root != null and (edited_root == self or edited_root.is_ancestor_of(self)):
		return edited_root
	return null


func _ensure_scene_nodes() -> bool:
	var edited_root := _get_edited_scene_owner()
	var palette := get_node_or_null("Palette") as Node3D
	var generated := get_node_or_null("Generated") as Node3D

	if palette == null:
		push_error("[Scatter] Run _cleanup_scene once to separate the source palette from generated instances.")
		return false
	if generated == null:
		generated = Node3D.new()
		generated.name = "Generated"
		add_child(generated)
		if edited_root != null:
			generated.owner = edited_root

	palette_node = palette
	_generated_node = generated
	return true


# -----------------------------------------------------------------------------
# TARGET GEOMETRY / PALETTE
# -----------------------------------------------------------------------------

func _resolve_world_root() -> Node3D:
	if target_mesh_root != null:
		return target_mesh_root

	var scene_root: Node = null
	if Engine.is_editor_hint():
		scene_root = _get_edited_scene_owner()
	else:
		scene_root = get_tree().current_scene

	# In level.tscn, Untitled is a direct child of the scene root. Prefer this
	# explicit relationship over scanning arbitrary world nodes.
	if scene_root != null:
		var imported_world := scene_root.get_node_or_null("Untitled") as Node3D
		if imported_world != null:
			return imported_world

	# Relative fallback for the current hierarchy:
	# Level / Level / Bioms / MeshesTrees, with Untitled next to the outer Level.
	for relative_path in ["../../../Untitled", "../../Untitled"]:
		var candidate := get_node_or_null(relative_path) as Node3D
		if candidate != null:
			return candidate
	return null


func _resolve_target_meshes() -> Array[MeshInstance3D]:
	var result: Array[MeshInstance3D] = []
	if target_mesh != null:
		if target_mesh.mesh != null and not _is_collision_mesh(target_mesh):
			result.append(target_mesh)
		return result

	var root := _resolve_world_root()
	if root == null:
		push_error("[Scatter] World root not found. Expected the imported Untitled scene at the level root, or assign target_mesh_root.")
		return result

	_collect_mesh_instances(root, root, result)
	return result


func _collect_mesh_instances(root: Node, stop_at: Node, output: Array[MeshInstance3D]) -> void:
	if root is MeshInstance3D:
		var root_mesh := root as MeshInstance3D
		if root_mesh.mesh != null and not _is_collision_mesh(root_mesh, stop_at):
			output.append(root_mesh)

	for child in root.find_children("*", "MeshInstance3D", true, false):
		var mesh_instance := child as MeshInstance3D
		if mesh_instance == null or mesh_instance.mesh == null:
			continue
		if _is_collision_mesh(mesh_instance, stop_at):
			continue
		if not output.has(mesh_instance):
			output.append(mesh_instance)


func _is_collision_mesh(mesh_instance: MeshInstance3D, stop_at: Node = null) -> bool:
	var current: Node = mesh_instance
	while current != null and current != stop_at:
		if String(current.name).to_lower().ends_with("-col"):
			return true
		current = current.get_parent()
	return false


func _collect_palette_models() -> Array[Dictionary]:
	var models: Array[Dictionary] = []
	if palette_node == null:
		return models

	for child in palette_node.get_children():
		if not (child is MeshInstance3D):
			continue
		var mesh_instance := child as MeshInstance3D
		if mesh_instance.mesh == null:
			continue

		var model_name := String(mesh_instance.name)
		models.append({
			"name": model_name,
			"mesh": mesh_instance.mesh,
			"allowed_tags": _get_allowed_tags_for_mesh(model_name),
		})
	return models


func _get_allowed_tags_for_mesh(mesh_name: String) -> PackedInt32Array:
	var rule: Variant = scatter_tags_by_mesh.get(mesh_name, null)
	if rule is PackedInt32Array:
		var packed_rule: PackedInt32Array = rule
		if not packed_rule.is_empty():
			return packed_rule
	elif rule is Array:
		var array_rule: Array = rule
		if not array_rule.is_empty():
			var converted := PackedInt32Array()
			for value in array_rule:
				converted.append(int(value))
			return converted
	return allowed_scatter_tags


# -----------------------------------------------------------------------------
# SCATTER DATA VALIDATION
# -----------------------------------------------------------------------------

func _mesh_surface_has_scatter_payload(mesh: Mesh, surface_index: int) -> bool:
	if mesh == null or surface_index < 0 or surface_index >= mesh.get_surface_count():
		return false
	if mesh.surface_get_primitive_type(surface_index) != Mesh.PRIMITIVE_TRIANGLES:
		return false

	var arrays: Array = mesh.surface_get_arrays(surface_index)
	if arrays.is_empty() or arrays.size() <= Mesh.ARRAY_CUSTOM0:
		return false
	var vertices_value: Variant = arrays[Mesh.ARRAY_VERTEX]
	var custom_value: Variant = arrays[Mesh.ARRAY_CUSTOM0]
	if not (vertices_value is PackedVector3Array) or not (custom_value is PackedFloat32Array):
		return false
	var vertices: PackedVector3Array = vertices_value
	var custom0: PackedFloat32Array = custom_value
	return not vertices.is_empty() and custom0.size() == vertices.size() * SCATTER_WORD_COUNT


func _read_triangle_words(custom0: PackedFloat32Array, i0: int, i1: int, i2: int) -> PackedInt32Array:
	var words := PackedInt32Array()
	words.resize(SCATTER_WORD_COUNT)
	for word_index in SCATTER_WORD_COUNT:
		var average := (
			custom0[i0 * SCATTER_WORD_COUNT + word_index]
			+ custom0[i1 * SCATTER_WORD_COUNT + word_index]
			+ custom0[i2 * SCATTER_WORD_COUNT + word_index]
		) / 3.0
		words[word_index] = clampi(roundi(average * SCATTER_FLOAT_SCALE), 0, 65535)
	return words


func _mask_matches(words: PackedInt32Array, allowed_tags: PackedInt32Array) -> bool:
	if allowed_tags.is_empty():
		return true
	if words.size() != SCATTER_WORD_COUNT:
		return false

	for tag_value in allowed_tags:
		var tag := int(tag_value)
		if tag < 0 or tag >= SCATTER_TAG_COUNT:
			continue
		var word_index := tag >> 4
		var bit_index := tag & 15
		if (words[word_index] & (1 << bit_index)) != 0:
			return true
	return false


func _validate_scatter_data() -> void:
	var mesh_instances := _resolve_target_meshes()
	if mesh_instances.is_empty():
		push_error("[Scatter] No target world mesh found.")
		return

	var valid_surface_count := 0
	var total_surface_count := 0
	var total_triangle_count := 0
	var total_tagged_triangle_count := 0
	var total_tag_counts := PackedInt32Array()
	total_tag_counts.resize(SCATTER_TAG_COUNT)

	for mesh_instance in mesh_instances:
		var mesh := mesh_instance.mesh
		for surface_index in mesh.get_surface_count():
			total_surface_count += 1
			if not _mesh_surface_has_scatter_payload(mesh, surface_index):
				continue
			valid_surface_count += 1

			var arrays: Array = mesh.surface_get_arrays(surface_index)
			var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
			var custom0: PackedFloat32Array = arrays[Mesh.ARRAY_CUSTOM0]
			var indices := _get_surface_indices(arrays, vertices.size())
			for triangle_offset in range(0, indices.size() - 2, 3):
				var i0 := indices[triangle_offset]
				var i1 := indices[triangle_offset + 1]
				var i2 := indices[triangle_offset + 2]
				if not _valid_triangle_indices(i0, i1, i2, vertices.size()):
					continue
				total_triangle_count += 1
				var words := _read_triangle_words(custom0, i0, i1, i2)
				var has_any_tag := false
				for word_index in SCATTER_WORD_COUNT:
					for bit_index in SCATTER_BITS_PER_WORD:
						if (words[word_index] & (1 << bit_index)) != 0:
							total_tag_counts[word_index * SCATTER_BITS_PER_WORD + bit_index] += 1
							has_any_tag = true
				if has_any_tag:
					total_tagged_triangle_count += 1

	var found_tags := PackedStringArray()
	for tag_index in SCATTER_TAG_COUNT:
		if total_tag_counts[tag_index] > 0:
			found_tags.append("%02d:%d" % [tag_index, total_tag_counts[tag_index]])

	print("[Scatter] Validation: %d/%d surfaces have RGBA_FLOAT payload; triangles=%d; tagged=%d; tags=%s" % [
		valid_surface_count,
		total_surface_count,
		total_triangle_count,
		total_tagged_triangle_count,
		", ".join(found_tags),
	])

	if valid_surface_count == 0:
		push_error("[Scatter] No ARRAY_CUSTOM0 RGBA_FLOAT payload found. Re-export the world GLB from Blender.")
	else:
		print("[Scatter] Validation complete.")


func _get_surface_indices(arrays: Array, vertex_count: int) -> PackedInt32Array:
	var index_value: Variant = arrays[Mesh.ARRAY_INDEX]
	if index_value is PackedInt32Array:
		var packed_indices: PackedInt32Array = index_value
		if not packed_indices.is_empty():
			return packed_indices

	var indices := PackedInt32Array()
	indices.resize(vertex_count)
	for i in vertex_count:
		indices[i] = i
	return indices


func _valid_triangle_indices(i0: int, i1: int, i2: int, vertex_count: int) -> bool:
	return i0 >= 0 and i1 >= 0 and i2 >= 0 and i0 < vertex_count and i1 < vertex_count and i2 < vertex_count


# -----------------------------------------------------------------------------
# GENERATION
# -----------------------------------------------------------------------------

func _generate_scatter() -> void:
	if not _ensure_scene_nodes():
		return
	if palette_node == null or _count_palette_meshes(palette_node) == 0:
		push_error("[Scatter] Palette is empty. Run _cleanup_scene or restore the Palette scene.")
		return

	var models := _collect_palette_models()
	if models.is_empty():
		push_error("[Scatter] Palette contains no usable MeshInstance3D models.")
		return

	var mesh_instances := _resolve_target_meshes()
	if mesh_instances.is_empty():
		push_error("[Scatter] No target world mesh found. Assign target_mesh_root or check Level/Untitled.")
		return

	var triangles: Array[Dictionary] = []
	var eligible_area := 0.0
	var source_triangle_count := 0
	var invalid_surface_count := 0
	var scatter_inverse := global_transform.affine_inverse()

	for mesh_instance in mesh_instances:
		var mesh_to_scatter := scatter_inverse * mesh_instance.global_transform
		for surface_index in mesh_instance.mesh.get_surface_count():
			if not _mesh_surface_has_scatter_payload(mesh_instance.mesh, surface_index):
				invalid_surface_count += 1
				continue

			var arrays: Array = mesh_instance.mesh.surface_get_arrays(surface_index)
			var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
			var custom0: PackedFloat32Array = arrays[Mesh.ARRAY_CUSTOM0]
			var indices := _get_surface_indices(arrays, vertices.size())

			for triangle_offset in range(0, indices.size() - 2, 3):
				var i0 := indices[triangle_offset]
				var i1 := indices[triangle_offset + 1]
				var i2 := indices[triangle_offset + 2]
				if not _valid_triangle_indices(i0, i1, i2, vertices.size()):
					continue
				source_triangle_count += 1

				var a := mesh_to_scatter * vertices[i0]
				var b := mesh_to_scatter * vertices[i1]
				var c := mesh_to_scatter * vertices[i2]
				var cross := (b - a).cross(c - a)
				var area := 0.5 * cross.length()
				if area < 0.01:
					continue

				var words := _read_triangle_words(custom0, i0, i1, i2)
				var eligible_models := PackedInt32Array()
				for model_index in models.size():
					var allowed_tags: PackedInt32Array = models[model_index]["allowed_tags"]
					if _mask_matches(words, allowed_tags):
						eligible_models.append(model_index)
				if eligible_models.is_empty():
					continue

				var normal := cross.normalized()
				if invert_normal_for_hollow:
					normal = -normal
				triangles.append({
					"a": a,
					"b": b,
					"c": c,
					"normal": normal,
					"area": area,
					"eligible_models": eligible_models,
				})
				eligible_area += area

	if invalid_surface_count > 0:
		push_warning("[Scatter] Skipped %d target surface(s) without the four-channel Scatter payload." % invalid_surface_count)
	if triangles.is_empty() or eligible_area <= 0.01:
		push_error("[Scatter] No triangles match the current Scatter rules. Previous generated instances were kept.")
		return

	var target_count := mini(max_instances, int(floor(eligible_area * density_per_1000m2 / 1000.0)))
	if target_count <= 0:
		push_warning("[Scatter] Target count is zero. Increase density_per_1000m2 or check eligible area.")
		return

	var cumulative_areas := PackedFloat64Array()
	cumulative_areas.resize(triangles.size())
	var accumulated_area := 0.0
	for triangle_index in triangles.size():
		accumulated_area += float(triangles[triangle_index]["area"])
		cumulative_areas[triangle_index] = accumulated_area

	var model_positions: Array[PackedVector3Array] = []
	var model_normals: Array[PackedVector3Array] = []
	for _model_index in models.size():
		model_positions.append(PackedVector3Array())
		model_normals.append(PackedVector3Array())

	var rng := RandomNumberGenerator.new()
	rng.randomize()
	var spacing_grid: Dictionary = {}
	var use_spacing := min_spacing > 0.05
	var cell_size := maxf(min_spacing, 1.0)
	var min_spacing_sq := min_spacing * min_spacing
	var placed_count := 0
	var attempts := 0
	var max_attempts := maxi(target_count, target_count * max_sampling_attempts_per_instance)

	while placed_count < target_count and attempts < max_attempts:
		attempts += 1
		var random_area := rng.randf() * eligible_area
		var triangle_index := _find_area_index(cumulative_areas, random_area)
		var triangle: Dictionary = triangles[triangle_index]

		var root_random := sqrt(rng.randf())
		var second_random := rng.randf()
		var weight_a := 1.0 - root_random
		var weight_b := root_random * (1.0 - second_random)
		var weight_c := root_random * second_random
		var point: Vector3 = triangle["a"] * weight_a + triangle["b"] * weight_b + triangle["c"] * weight_c

		if use_spacing and _is_too_close(point, spacing_grid, cell_size, min_spacing_sq):
			continue

		var eligible_models: PackedInt32Array = triangle["eligible_models"]
		var model_index := eligible_models[rng.randi_range(0, eligible_models.size() - 1)]
		var positions := model_positions[model_index]
		var normals := model_normals[model_index]
		positions.append(point)
		normals.append(triangle["normal"])
		model_positions[model_index] = positions
		model_normals[model_index] = normals

		if use_spacing:
			_add_spacing_point(point, spacing_grid, cell_size)
		placed_count += 1

	if placed_count == 0:
		push_warning("[Scatter] No instances were placed. Previous generated instances were kept.")
		return

	_clear_generated()
	var created_mmi_count := 0
	var scene_owner := _get_edited_scene_owner()
	for model_index in models.size():
		var positions := model_positions[model_index]
		if positions.is_empty():
			continue
		var normals := model_normals[model_index]
		var model: Dictionary = models[model_index]
		var model_name: String = model["name"]
		var model_mesh: Mesh = model["mesh"]
		var multimesh := _build_multimesh(model_mesh, positions, normals, rng)
		var multimesh_instance := MultiMeshInstance3D.new()
		multimesh_instance.name = "MMI_%02d_%s" % [model_index, model_name]
		multimesh_instance.multimesh = multimesh
		multimesh_instance.transform = Transform3D.IDENTITY
		multimesh_instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		multimesh_instance.set_meta("scatter_mesh_name", model_name)
		_generated_node.add_child(multimesh_instance)
		if scene_owner != null:
			multimesh_instance.owner = scene_owner
		created_mmi_count += 1

	_generated_node.visible = true
	visible = true
	print("[Scatter] Source triangles: %d | eligible triangles: %d | eligible area: %.1f m²." % [source_triangle_count, triangles.size(), eligible_area])
	print("[Scatter] Placed %d/%d instances in %d MultiMesh node(s), attempts: %d." % [placed_count, target_count, created_mmi_count, attempts])


func _find_area_index(cumulative_areas: PackedFloat64Array, value: float) -> int:
	var low := 0
	var high := cumulative_areas.size() - 1
	while low < high:
		var middle := (low + high) >> 1
		if cumulative_areas[middle] < value:
			low = middle + 1
		else:
			high = middle
	return low


func _is_too_close(point: Vector3, grid: Dictionary, cell_size: float, spacing_sq: float) -> bool:
	var cell := _position_to_cell(point, cell_size)
	for x in range(-1, 2):
		for y in range(-1, 2):
			for z in range(-1, 2):
				var key := cell + Vector3i(x, y, z)
				if not grid.has(key):
					continue
				for existing_point in grid[key]:
					var existing: Vector3 = existing_point
					if existing.distance_squared_to(point) < spacing_sq:
						return true
	return false


func _add_spacing_point(point: Vector3, grid: Dictionary, cell_size: float) -> void:
	var cell := _position_to_cell(point, cell_size)
	if not grid.has(cell):
		grid[cell] = []
	var cell_points: Array = grid[cell]
	cell_points.append(point)


func _position_to_cell(point: Vector3, cell_size: float) -> Vector3i:
	return Vector3i(floori(point.x / cell_size), floori(point.y / cell_size), floori(point.z / cell_size))


func _build_multimesh(mesh: Mesh, positions: PackedVector3Array, normals: PackedVector3Array, rng: RandomNumberGenerator) -> MultiMesh:
	var multimesh := MultiMesh.new()
	multimesh.transform_format = MultiMesh.TRANSFORM_3D
	multimesh.mesh = mesh
	multimesh.instance_count = positions.size()

	var buffer := PackedFloat32Array()
	buffer.resize(positions.size() * 12)
	var min_scale := minf(scale_min, scale_max)
	var max_scale := maxf(scale_min, scale_max)

	for instance_index in positions.size():
		var up := normals[instance_index].normalized()
		var forward := Vector3.FORWARD
		if absf(up.dot(forward)) > 0.99:
			forward = Vector3.RIGHT

		var basis := Basis()
		basis.y = up
		basis.x = forward.cross(up).normalized()
		basis.z = basis.x.cross(up).normalized()
		basis = basis.orthonormalized()
		if random_rotation_y:
			basis = basis.rotated(up, rng.randf_range(0.0, TAU))
		var scale_value := rng.randf_range(min_scale, max_scale)
		basis = basis.scaled(Vector3.ONE * scale_value)

		var position := positions[instance_index]
		var offset := instance_index * 12
		buffer[offset + 0] = basis.x.x
		buffer[offset + 1] = basis.y.x
		buffer[offset + 2] = basis.z.x
		buffer[offset + 3] = position.x
		buffer[offset + 4] = basis.x.y
		buffer[offset + 5] = basis.y.y
		buffer[offset + 6] = basis.z.y
		buffer[offset + 7] = position.y
		buffer[offset + 8] = basis.x.z
		buffer[offset + 9] = basis.y.z
		buffer[offset + 10] = basis.z.z
		buffer[offset + 11] = position.z

	multimesh.buffer = buffer
	return multimesh


func _clear_generated() -> void:
	if not Engine.is_editor_hint():
		return
	if _generated_node == null:
		_generated_node = get_node_or_null("Generated") as Node3D
	if _generated_node == null:
		return

	for child in _generated_node.get_children():
		_generated_node.remove_child(child)
		child.free()
	print("[Scatter] Generated MultiMesh instances cleared.")


# -----------------------------------------------------------------------------
# RUNTIME VEGETATION SETUP / COLLISIONS
# -----------------------------------------------------------------------------

func _collect_tree_sources_and_setup_visibility() -> Array[Dictionary]:
	var sources: Array[Dictionary] = []
	if _generated_node == null:
		return sources

	for child in _generated_node.get_children():
		if not (child is MultiMeshInstance3D):
			continue
		var mmi := child as MultiMeshInstance3D
		var multimesh := mmi.multimesh
		if multimesh == null or multimesh.mesh == null or multimesh.instance_count <= 0:
			continue

		var model_name := String(mmi.get_meta("scatter_mesh_name", _infer_mesh_name(multimesh.mesh))).to_lower()
		_apply_psx_tree_material(mmi, multimesh.mesh)

		if model_name.begins_with("bush"):
			mmi.visibility_range_end = bush_visibility_distance
			mmi.visibility_range_end_margin = 20.0
			mmi.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
			continue

		mmi.visibility_range_end = 0.0
		if multimesh.transform_format == MultiMesh.TRANSFORM_3D:
			sources.append({
				"buffer": multimesh.buffer,
				"transform": mmi.global_transform,
			})
	return sources


func _infer_mesh_name(mesh: Mesh) -> String:
	if mesh == null:
		return ""
	if not mesh.resource_name.is_empty():
		return mesh.resource_name
	return mesh.resource_path.get_file().get_basename()


func _apply_psx_tree_material(mmi: MultiMeshInstance3D, mesh: Mesh) -> void:
	if mesh.get_surface_count() == 0:
		return
	var base_material := mesh.surface_get_material(0)
	var albedo_texture: Texture2D
	var alpha_scissor := 0.25
	if base_material is BaseMaterial3D:
		var base := base_material as BaseMaterial3D
		albedo_texture = base.albedo_texture
		alpha_scissor = base.alpha_scissor_threshold
	if albedo_texture == null:
		return

	var bounds := mesh.get_aabb()
	var material := ShaderMaterial.new()
	material.shader = TREE_PSX_SHADER
	material.set_shader_parameter("albedo_tex", albedo_texture)
	material.set_shader_parameter("alpha_scissor", alpha_scissor)
	material.set_shader_parameter("bottom_tint", Vector3(tree_bottom_tint.r, tree_bottom_tint.g, tree_bottom_tint.b))
	material.set_shader_parameter("top_tint", Vector3(tree_top_tint.r, tree_top_tint.g, tree_top_tint.b))
	material.set_shader_parameter("gradient_min_y", bounds.position.y)
	material.set_shader_parameter("gradient_max_y", bounds.position.y + bounds.size.y)
	mmi.material_override = material


func _init_collision_pool() -> void:
	_runtime_collisions_root = Node3D.new()
	_runtime_collisions_root.name = "RuntimeCollisions"
	add_child(_runtime_collisions_root)

	var shared_shape := CapsuleShape3D.new()
	shared_shape.radius = trunk_radius
	shared_shape.height = trunk_height

	for index in collision_pool_size:
		var body := StaticBody3D.new()
		body.name = "TreeCollider_%d" % index
		body.collision_layer = 1
		body.collision_mask = 0

		var shape := CollisionShape3D.new()
		shape.shape = shared_shape
		shape.position = Vector3(0.0, trunk_height * 0.5, 0.0)
		shape.disabled = true
		body.add_child(shape)
		_runtime_collisions_root.add_child(body)
		_collision_pool.append(body)
		_collision_shapes.append(shape)


func _build_tree_grid_worker(sources: Array[Dictionary]) -> void:
	var grid: Dictionary = {}
	for source in sources:
		var buffer: PackedFloat32Array = source["buffer"]
		var instance_transform: Transform3D = source["transform"]
		var instance_basis := instance_transform.basis
		var instance_count := int(buffer.size() / 12)

		for instance_index in instance_count:
			var offset := instance_index * 12
			var local_position := Vector3(buffer[offset + 3], buffer[offset + 7], buffer[offset + 11])
			var local_up := Vector3(buffer[offset + 1], buffer[offset + 5], buffer[offset + 9])
			if local_up.length() < min_collider_tree_scale:
				continue

			var world_position := instance_transform * local_position
			var world_up := (instance_basis * local_up).normalized()
			if world_up.length_squared() < 0.001:
				world_up = Vector3.UP

			var forward := Vector3.FORWARD
			if absf(world_up.dot(forward)) > 0.99:
				forward = Vector3.RIGHT
			var basis := Basis()
			basis.y = world_up
			basis.x = forward.cross(world_up).normalized()
			basis.z = basis.x.cross(world_up).normalized()
			basis = basis.orthonormalized()

			var cell := _position_to_cell(world_position, GRID_CELL_SIZE)
			if not grid.has(cell):
				grid[cell] = []
			var cell_transforms: Array = grid[cell]
			cell_transforms.append(Transform3D(basis, world_position))

	call_deferred("_on_tree_grid_ready", grid)


func _on_tree_grid_ready(grid: Dictionary) -> void:
	_tree_grid = grid
	_grid_ready = true
	_last_player_pos = Vector3(1e9, 1e9, 1e9)


func _update_collision_pool(player_position: Vector3) -> void:
	var center_cell := _position_to_cell(player_position, GRID_CELL_SIZE)
	var radius_sq := collision_radius * collision_radius
	var cell_radius := ceili(collision_radius / GRID_CELL_SIZE)
	var candidates: Array = []

	for x in range(-cell_radius, cell_radius + 1):
		for y in range(-cell_radius, cell_radius + 1):
			for z in range(-cell_radius, cell_radius + 1):
				var cell := center_cell + Vector3i(x, y, z)
				if not _tree_grid.has(cell):
					continue
				for transform_value in _tree_grid[cell]:
					var transform: Transform3D = transform_value
					var distance_sq := transform.origin.distance_squared_to(player_position)
					if distance_sq <= radius_sq:
						candidates.append([distance_sq, transform])

	candidates.sort_custom(func(a: Array, b: Array) -> bool: return float(a[0]) < float(b[0]))
	var active_count := mini(candidates.size(), _collision_pool.size())
	for index in _collision_pool.size():
		if index < active_count:
			_collision_pool[index].global_transform = candidates[index][1]
			_collision_shapes[index].disabled = false
		else:
			_collision_shapes[index].disabled = true
