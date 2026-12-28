extends Node3D
class_name SWScatterTreeCollisionManager

## Builds nearby tree colliders from the currently visible Generated MultiMeshes.
## It deliberately does not use placement_database.tres because that resource
## can become stale after the Scatter generator is run again.

const SPECIES_LIBRARY_PATH := "res://environment/data/species_library.tres"
const CELL_SIZE := 32.0

@export_range(4, 256, 1) var pool_size: int = 64
@export_range(5.0, 100.0, 1.0) var activation_radius: float = 28.0
@export_range(0.25, 10.0, 0.25) var player_update_distance: float = 1.0
@export_range(1, 8, 1) var collision_layer: int = 1
@export var debug_logging: bool = true

var _species_library: SWEnvironmentSpeciesLibrary
var _player: Node3D
var _runtime_root: Node3D
var _pool: Array[StaticBody3D] = []
var _records_by_cell: Dictionary = {}
var _record_count: int = 0
var _last_player_position := Vector3(INF, INF, INF)
var _initialized := false
var _update_queued := false
var _nearest_tree_distance_cache: float = INF
var _last_reported_active_count: int = -1
var _last_reported_nearest_bucket: int = -999999


func _ready() -> void:
	if Engine.is_editor_hint():
		set_physics_process(false)
		return
	_species_library = load(SPECIES_LIBRARY_PATH) as SWEnvironmentSpeciesLibrary
	call_deferred("_initialize_runtime")


func _physics_process(_delta: float) -> void:
	if not _initialized or not is_instance_valid(_player):
		return
	var current_position := _player.global_position
	if current_position.distance_squared_to(_last_player_position) < player_update_distance * player_update_distance:
		return
	_last_player_position = current_position
	if not _update_queued:
		_update_queued = true
		call_deferred("_update_pool_deferred", current_position)


func _initialize_runtime() -> void:
	if _species_library == null:
		push_error("[SW Tree Collision] Species library is missing: %s" % SPECIES_LIBRARY_PATH)
		return
	var generated := get_parent().get_node_or_null("Generated") as Node3D
	if generated == null:
		push_error("[SW Tree Collision] Parent has no Generated node.")
		return
	_player = get_tree().get_first_node_in_group("player") as Node3D
	if _player == null and get_tree().current_scene != null:
		_player = get_tree().current_scene.get_node_or_null("Player") as Node3D
	if _player == null:
		push_error("[SW Tree Collision] Player node was not found.")
		return

	_build_tree_grid(generated)
	_nearest_tree_distance_cache = _find_nearest_tree_distance(_player.global_position)
	_create_pool()
	_initialized = true
	_last_player_position = _player.global_position
	_update_pool(_last_player_position)
	set_physics_process(true)


func _update_pool_deferred(player_position: Vector3) -> void:
	_update_queued = false
	if _initialized:
		_update_pool(player_position)


func _build_tree_grid(generated: Node3D) -> void:
	_records_by_cell.clear()
	_record_count = 0
	for child in generated.get_children():
		if not (child is MultiMeshInstance3D):
			continue
		var mmi := child as MultiMeshInstance3D
		var multimesh := mmi.multimesh
		if multimesh == null or multimesh.mesh == null or multimesh.instance_count <= 0:
			continue

		var model_name := _get_model_name(mmi, multimesh.mesh)
		var species := _find_species(model_name)
		if species == null or species.collision_profile == SWEnvironmentSpecies.CollisionProfile.NONE:
			continue
		if species.collision_parts.is_empty():
			push_warning("[SW Tree Collision] %s has a collision profile but no collision parts." % String(species.key))
			continue
		if multimesh.transform_format != MultiMesh.TRANSFORM_3D:
			push_warning("[SW Tree Collision] %s does not use TRANSFORM_3D; skipped." % model_name)
			continue

		var buffer := multimesh.buffer
		if buffer.size() < multimesh.instance_count * 12:
			push_warning("[SW Tree Collision] %s has an incomplete MultiMesh buffer; skipped." % model_name)
			continue

		for instance_index in multimesh.instance_count:
			var offset := instance_index * 12
			var local_basis := Basis(
				Vector3(buffer[offset + 0], buffer[offset + 4], buffer[offset + 8]),
				Vector3(buffer[offset + 1], buffer[offset + 5], buffer[offset + 9]),
				Vector3(buffer[offset + 2], buffer[offset + 6], buffer[offset + 10])
			)
			var local_origin := Vector3(buffer[offset + 3], buffer[offset + 7], buffer[offset + 11])
			var world_transform := mmi.global_transform * Transform3D(local_basis, local_origin)
			var world_basis := world_transform.basis
			var instance_scale := Vector3(
				world_basis.x.length(),
				world_basis.y.length(),
				world_basis.z.length()
			).abs()
			if instance_scale.y < 0.05:
				continue

			var record := {
				"key": "%d:%d" % [mmi.get_instance_id(), instance_index],
				"position": world_transform.origin,
				"basis": _make_right_handed_basis(world_basis),
				"scale": instance_scale,
				"species": species,
			}
			_add_record_to_grid(record)
			_record_count += 1

	if debug_logging:
		print("[SW Tree Collision] Built %d tree placements from current Generated MultiMeshes. Bushes and CollisionProfile.NONE species were excluded." % _record_count)


func _get_model_name(mmi: MultiMeshInstance3D, mesh: Mesh) -> String:
	var name := String(mmi.get_meta("scatter_mesh_name", ""))
	if name.is_empty():
		name = mesh.resource_name
	if name.is_empty():
		name = mesh.resource_path.get_file().get_basename()
	if name.is_empty():
		var pieces := String(mmi.name).split("_")
		name = pieces[pieces.size() - 1] if not pieces.is_empty() else String(mmi.name)
	return name.to_lower()


func _find_species(model_name: String) -> SWEnvironmentSpecies:
	for definition in _species_library.definitions:
		if definition != null and String(definition.key).to_lower() == model_name:
			return definition
	return null


func _make_right_handed_basis(source: Basis) -> Basis:
	var result := source.orthonormalized()
	if result.determinant() < 0.0:
		result.x = -result.x
	return result


func _add_record_to_grid(record: Dictionary) -> void:
	var position: Vector3 = record["position"]
	var cell := _position_to_cell(position)
	if not _records_by_cell.has(cell):
		_records_by_cell[cell] = []
	var records: Array = _records_by_cell[cell]
	records.append(record)
	_records_by_cell[cell] = records


func _position_to_cell(position: Vector3) -> Vector3i:
	return Vector3i(
		floori(position.x / CELL_SIZE),
		floori(position.y / CELL_SIZE),
		floori(position.z / CELL_SIZE)
	)


func _create_pool() -> void:
	_runtime_root = Node3D.new()
	_runtime_root.name = "RuntimeTreeColliders"
	_runtime_root.top_level = true
	add_child(_runtime_root)
	_runtime_root.global_transform = Transform3D.IDENTITY

	for index in pool_size:
		var body := StaticBody3D.new()
		body.name = "TreeCollider_%03d" % index
		body.collision_layer = 0
		body.collision_mask = 0
		body.set_meta("placement_key", "")
		_runtime_root.add_child(body)
		_pool.append(body)


func _update_pool(player_position: Vector3) -> void:
	var center_cell := _position_to_cell(player_position)
	var cell_radius := ceili(activation_radius / CELL_SIZE)
	var radius_squared := activation_radius * activation_radius
	var candidates: Array[Dictionary] = []

	for x in range(-cell_radius, cell_radius + 1):
		for y in range(-cell_radius, cell_radius + 1):
			for z in range(-cell_radius, cell_radius + 1):
				var cell := center_cell + Vector3i(x, y, z)
				if not _records_by_cell.has(cell):
					continue
				for record in _records_by_cell[cell]:
					var position: Vector3 = record["position"]
					var distance_squared := position.distance_squared_to(player_position)
					if distance_squared <= radius_squared:
						candidates.append({"record": record, "distance_squared": distance_squared})

	candidates.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return float(a["distance_squared"]) < float(b["distance_squared"])
	)

	var active_count := mini(candidates.size(), _pool.size())
	for index in _pool.size():
		var body := _pool[index]
		if index < active_count:
			_activate_slot(body, candidates[index]["record"])
		else:
			_deactivate_body(body)

	if debug_logging:
		var nearest_distance := _nearest_tree_distance_cache
		if not candidates.is_empty():
			nearest_distance = sqrt(float(candidates[0]["distance_squared"]))
		var nearest_bucket := floori(nearest_distance / 5.0) if is_finite(nearest_distance) else -1
		if active_count != _last_reported_active_count or nearest_bucket != _last_reported_nearest_bucket:
			_last_reported_active_count = active_count
			_last_reported_nearest_bucket = nearest_bucket
			print("[SW Tree Collision] Active colliders: %d/%d | nearest tree: %s m | activation radius: %.1f m." % [
				active_count,
				_pool.size(),
				("%.1f" % nearest_distance) if is_finite(nearest_distance) else "none",
				activation_radius,
			])


func _find_nearest_tree_distance(position: Vector3) -> float:
	var best_squared := INF
	for records in _records_by_cell.values():
		for record in records:
			var tree_position: Vector3 = record["position"]
			best_squared = minf(best_squared, tree_position.distance_squared_to(position))
	return sqrt(best_squared) if is_finite(best_squared) else INF


func _activate_slot(body: StaticBody3D, record: Dictionary) -> void:
	var key := String(record["key"])
	if String(body.get_meta("placement_key", "")) != key:
		_clear_body_shapes(body)
		var species := record["species"] as SWEnvironmentSpecies
		var instance_scale: Vector3 = record["scale"]
		for part in species.collision_parts:
			if part == null or part.shape == null:
				continue
			var part_scale := instance_scale if part.inherits_instance_scale else Vector3.ONE
			var shape := _make_scaled_shape(part.shape, part_scale)
			if shape == null:
				push_warning("[SW Tree Collision] Unsupported shape on %s." % String(species.key))
				continue
			var part_transform := part.local_transform
			if part.inherits_instance_scale:
				part_transform.origin = Vector3(
					part_transform.origin.x * instance_scale.x,
					part_transform.origin.y * instance_scale.y,
					part_transform.origin.z * instance_scale.z
				)
			var collision_node := CollisionShape3D.new()
			collision_node.shape = shape
			collision_node.transform = part_transform
			collision_node.disabled = false
			body.add_child(collision_node)
		body.set_meta("placement_key", key)

	var body_basis: Basis = record["basis"]
	var body_position: Vector3 = record["position"]
	body.global_transform = Transform3D(body_basis, body_position)
	body.collision_layer = collision_layer
	body.collision_mask = 0


func _deactivate_body(body: StaticBody3D) -> void:
	body.collision_layer = 0
	body.collision_mask = 0
	if String(body.get_meta("placement_key", "")) != "":
		_clear_body_shapes(body)
		body.set_meta("placement_key", "")


func _clear_body_shapes(body: StaticBody3D) -> void:
	for child in body.get_children():
		if child is CollisionShape3D:
			body.remove_child(child)
			child.free()


func _make_scaled_shape(source: Shape3D, scale_value: Vector3) -> Shape3D:
	var shape := source.duplicate(true) as Shape3D
	if shape == null:
		return null
	var scale := scale_value.abs()
	if shape is BoxShape3D:
		var box := shape as BoxShape3D
		box.size = box.size * scale
	elif shape is SphereShape3D:
		var sphere := shape as SphereShape3D
		sphere.radius *= maxf(scale.x, maxf(scale.y, scale.z))
	elif shape is CapsuleShape3D:
		var capsule := shape as CapsuleShape3D
		capsule.radius *= maxf(scale.x, scale.z)
		capsule.height *= scale.y
	elif shape is CylinderShape3D:
		var cylinder := shape as CylinderShape3D
		cylinder.radius *= maxf(scale.x, scale.z)
		cylinder.height *= scale.y
	elif shape is ConvexPolygonShape3D:
		var convex := shape as ConvexPolygonShape3D
		var points := convex.points
		for index in points.size():
			points[index] = Vector3(points[index].x * scale.x, points[index].y * scale.y, points[index].z * scale.z)
		convex.points = points
	else:
		return null
	return shape


func _clear_pool() -> void:
	for body in _pool:
		if is_instance_valid(body):
			body.queue_free()
	_pool.clear()
