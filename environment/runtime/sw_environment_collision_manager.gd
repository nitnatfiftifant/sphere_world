extends Node3D
class_name SWEnvironmentCollisionManager

## Runtime collision activation from the authoritative placement database.
## Rendering, cameras and MultiMesh buffers are deliberately not consulted.

const DATABASE_PATH := "res://environment/data/placement_database.tres"
const SPATIAL_INDEX_PATH := "res://environment/data/spatial_index.tres"

@export var placement_database: SWEnvironmentPlacementDatabase
@export var spatial_index: SWEnvironmentSpatialIndex

@export_category("Activation")
@export var anchor_groups: Array[StringName] = [&"player", &"sw_environment_simulation_anchor"]
@export_range(1.0, 100.0, 0.5) var activation_radius: float = 20.0
@export_range(1.0, 120.0, 0.5) var deactivation_radius: float = 25.0
@export_range(0.0, 1.0, 0.01) var update_interval: float = 0.0
@export_range(1, 8, 1) var collision_layer: int = 1

@export_category("Safety")
## Oversized legacy primitive profiles are rejected instead of creating huge blockers.
@export_range(1.0, 128.0, 1.0) var max_shape_extent: float = 64.0
@export var clamp_oversized_shapes: bool = false
@export var reject_unsupported_shapes: bool = true
@export var log_activated_colliders: bool = true

var _elapsed := 0.0
var _last_status_signature: String = ""
var _active_bodies: Dictionary = {} # stable placement ID -> StaticBody3D
var _pool_by_species: Dictionary = {} # species ID -> Array[StaticBody3D]
var _warned_species: Dictionary = {}
var _last_anchor_positions: Array[Vector3] = []
var _ready_to_update := false
var _total_active := 0
var _total_rejected_oversized := 0
var _total_clamped_oversized := 0
var _total_rejected_shape := 0


func _ready() -> void:
	if Engine.is_editor_hint():
		return
	_load_resources()
	if not _validate_resources():
		set_physics_process(false)
		return
	set_as_top_level(true)
	global_transform = Transform3D.IDENTITY
	_ready_to_update = true
	_update_active_collisions(true)


func _physics_process(delta: float) -> void:
	if not _ready_to_update:
		return
	# With update_interval == 0, update every physics tick. This is important
	# in this project because the player can sprint at 100 m/s: a 0.2 s polling
	# interval can move the anchor 20 m and skip a narrow activation bubble.
	if update_interval > 0.0:
		_elapsed += delta
		if _elapsed < update_interval:
			return
		_elapsed = 0.0
	_update_active_collisions(false)


func register_anchor(anchor: Node3D) -> void:
	if is_instance_valid(anchor):
		anchor.add_to_group("sw_environment_simulation_anchor")
		_update_active_collisions(true)


func unregister_anchor(anchor: Node3D) -> void:
	if is_instance_valid(anchor):
		anchor.remove_from_group("sw_environment_simulation_anchor")
		_update_active_collisions(true)


func get_active_collision_count() -> int:
	return _active_bodies.size()


func _load_resources() -> void:
	if placement_database == null:
		placement_database = ResourceLoader.load(DATABASE_PATH) as SWEnvironmentPlacementDatabase
	if spatial_index == null:
		spatial_index = ResourceLoader.load(SPATIAL_INDEX_PATH) as SWEnvironmentSpatialIndex


func _validate_resources() -> bool:
	if placement_database == null or spatial_index == null:
		push_error("[SW Environment Collision] Placement database or spatial index is missing.")
		return false
	var db_errors := placement_database.validate()
	var index_errors := spatial_index.validate(placement_database)
	if not db_errors.is_empty() or not index_errors.is_empty():
		for message in db_errors:
			push_error("[SW Environment Collision] Database: " + message)
		for message in index_errors:
			push_error("[SW Environment Collision] Spatial index: " + message)
		return false
	if not placement_database.transforms_are_world_space:
		push_error("[SW Environment Collision] Only world-space placement transforms are supported.")
		return false
	return true


func _collect_anchors() -> Array[Node3D]:
	var result: Array[Node3D] = []
	var seen: Dictionary = {}
	for group_name in anchor_groups:
		for node in get_tree().get_nodes_in_group(group_name):
			if not (node is Node3D) or not is_instance_valid(node):
				continue
			var instance_id := node.get_instance_id()
			if seen.has(instance_id):
				continue
			seen[instance_id] = true
			result.append(node as Node3D)
	return result


func _update_active_collisions(force: bool) -> void:
	var anchors := _collect_anchors()
	var positions: Array[Vector3] = []
	for anchor in anchors:
		positions.append(anchor.global_position)
	if not force and _positions_match(positions, _last_anchor_positions):
		return
	_last_anchor_positions = positions.duplicate()

	var desired: Dictionary = {} # stable ID -> placement index
	if not positions.is_empty():
		var query_radius := deactivation_radius if not _active_bodies.is_empty() else activation_radius
		for region in spatial_index.regions:
			if region == null:
				continue
			var expanded_bounds := region.bounds.grow(query_radius)
			var region_relevant := false
			for anchor_position in positions:
				if expanded_bounds.has_point(anchor_position):
					region_relevant = true
					break
			if not region_relevant:
				continue

			for placement_index in region.placement_indices:
				var stable_id := placement_database.stable_ids[placement_index]
				var placement_origin := placement_database.get_instance_transform(placement_index).origin
				var inside := false
				for anchor_position in positions:
					var radius := deactivation_radius if _active_bodies.has(stable_id) else activation_radius
					if placement_origin.distance_squared_to(anchor_position) <= radius * radius:
						inside = true
						break
				if inside:
					desired[stable_id] = placement_index

	# Release bodies no longer required. A stable ID is shared across overlapping
	# anchor bubbles, so a placement can never receive duplicate colliders.
	for stable_id in _active_bodies.keys():
		if not desired.has(stable_id):
			_release_body(int(stable_id))

	for stable_id in desired.keys():
		if _active_bodies.has(stable_id):
			continue
		_activate_placement(int(stable_id), int(desired[stable_id]))

	_total_active = _active_bodies.size()
	var status_signature := "%d|%d|%d|%d|%d" % [
		positions.size(), _total_active, _get_pool_size(), _total_clamped_oversized, _total_rejected_oversized
	]
	if status_signature != _last_status_signature:
		_last_status_signature = status_signature
		print("[SW Environment Collision] Anchors: %d | Active placements: %d | Free pooled bodies: %d | Clamped oversized: %d | Rejected oversized: %d | Unsupported: %d." % [
			positions.size(), _total_active, _get_pool_size(), _total_clamped_oversized, _total_rejected_oversized, _total_rejected_shape
		])


func _positions_match(first: Array[Vector3], second: Array[Vector3]) -> bool:
	if first.size() != second.size():
		return false
	for i in first.size():
		if first[i].distance_squared_to(second[i]) > 0.0004:
			return false
	return true


func _activate_placement(stable_id: int, placement_index: int) -> void:
	var species_id := placement_database.species_ids[placement_index]
	var species := placement_database.species_library.get_species_by_id(species_id)
	if species == null or species.collision_profile == SWEnvironmentSpecies.CollisionProfile.NONE:
		return
	if species.collision_parts.is_empty():
		_warn_species(species_id, "has no collision parts; placement skipped")
		return

	var placement_transform := placement_database.get_instance_transform(placement_index)
	# Placement transforms were copied from MultiMesh instance transforms.
	# Their basis contains the visual instance scale (currently about 3x).
	# Keep that scale out of the StaticBody transform and bake it into each
	# Shape3D resource instead, because physics bodies should stay orthonormal.
	var instance_scale := Vector3(
		placement_transform.basis.x.length(),
		placement_transform.basis.y.length(),
		placement_transform.basis.z.length()
	).abs()
	var placement_rotation := placement_transform.basis.orthonormalized()
	var prepared_parts: Array[Dictionary] = []
	for part in species.collision_parts:
		if part == null or part.shape == null:
			continue
		var scaled_shape := _make_scaled_shape(part.shape, instance_scale if part.inherits_instance_scale else Vector3.ONE)
		if scaled_shape == null:
			_total_rejected_shape += 1
			if reject_unsupported_shapes:
				_warn_species(species_id, "uses an unsupported collision shape; placement skipped")
				return
			continue
		var local_transform := part.local_transform
		if part.inherits_instance_scale:
			local_transform.origin *= instance_scale
		var shape_extent := _shape_max_extent(scaled_shape)
		if shape_extent > max_shape_extent:
			if clamp_oversized_shapes and shape_extent > 0.0 and is_finite(shape_extent):
				# Preserve a bounded, proportionally scaled footprint instead of
				# making every large legacy bush completely collisionless.
				var clamp_factor := max_shape_extent / shape_extent
				var clamped_shape := _make_scaled_shape(scaled_shape, Vector3.ONE * clamp_factor)
				if clamped_shape == null:
					_total_rejected_shape += 1
					if reject_unsupported_shapes:
						_warn_species(species_id, "could not clamp its oversized collision shape")
						return
					continue
				scaled_shape = clamped_shape
				local_transform.origin *= clamp_factor
				_total_clamped_oversized += 1
			else:
				_total_rejected_oversized += 1
				_warn_species(species_id, "collision shape extent %.2fm exceeds safety limit %.2fm; placement skipped" % [shape_extent, max_shape_extent])
				return
		prepared_parts.append({"shape": scaled_shape, "transform": local_transform})

	if prepared_parts.is_empty():
		return

	var body := _get_pooled_body(species_id)
	if body == null:
		body = StaticBody3D.new()
		body.name = "EnvironmentCollider_%d" % species_id
		body.collision_layer = collision_layer
		body.collision_mask = 0
		body.add_to_group("sw_environment_active_colliders")
		add_child(body)
		# This body is active immediately. Only _release_body() may add bodies to the free pool.
		for part_data in prepared_parts:
			var collision_node := CollisionShape3D.new()
			collision_node.shape = part_data["shape"]
			collision_node.transform = part_data["transform"]
			collision_node.disabled = false
			body.add_child(collision_node)
	else:
		_clear_body_shapes(body)
		for part_data in prepared_parts:
			var collision_node := CollisionShape3D.new()
			collision_node.shape = part_data["shape"]
			collision_node.transform = part_data["transform"]
			collision_node.disabled = false
			body.add_child(collision_node)

	body.global_transform = Transform3D(placement_rotation, placement_transform.origin)
	body.collision_layer = collision_layer
	body.collision_mask = 0
	body.add_to_group("sw_environment_active_colliders")
	body.set_meta("stable_placement_id", stable_id)
	body.set_meta("species_id", species_id)
	body.set_meta("placement_index", placement_index)
	body.set_meta("instance_scale", instance_scale)
	_active_bodies[stable_id] = body
	if log_activated_colliders:
		var species_name := String(species.key)
		print("[SW Environment Collision] Activated %s at %s | instance scale=%s | parts=%d | layer=%d." % [species_name, str(placement_transform.origin), str(instance_scale), prepared_parts.size(), body.collision_layer])


func _release_body(stable_id: int) -> void:
	var body := _active_bodies[stable_id] as StaticBody3D
	_active_bodies.erase(stable_id)
	if not is_instance_valid(body):
		return
	body.collision_layer = 0
	body.collision_mask = 0
	body.remove_from_group("sw_environment_active_colliders")
	body.set_meta("stable_placement_id", -1)
	_clear_body_shapes(body)
	var species_id := int(body.get_meta("species_id", -1))
	_pool_add(species_id, body)


func _clear_body_shapes(body: StaticBody3D) -> void:
	for child in body.get_children():
		if child is CollisionShape3D:
			body.remove_child(child)
			child.free()


func _get_pooled_body(species_id: int) -> StaticBody3D:
	if not _pool_by_species.has(species_id):
		return null
	var pool: Array = _pool_by_species[species_id]
	while not pool.is_empty():
		var body := pool.pop_back() as StaticBody3D
		if is_instance_valid(body):
			_pool_by_species[species_id] = pool
			return body
	_pool_by_species[species_id] = pool
	return null


func _pool_add(species_id: int, body: StaticBody3D) -> void:
	if not _pool_by_species.has(species_id):
		_pool_by_species[species_id] = []
	var pool: Array = _pool_by_species[species_id]
	if not pool.has(body):
		pool.append(body)
	_pool_by_species[species_id] = pool


func _get_pool_size() -> int:
	var count := 0
	for pool in _pool_by_species.values():
		count += (pool as Array).size()
	return count


func _make_scaled_shape(source: Shape3D, scale_value: Vector3) -> Shape3D:
	var shape := source.duplicate(true) as Shape3D
	if shape == null:
		return null
	var s := scale_value.abs()
	if shape is BoxShape3D:
		var box := shape as BoxShape3D
		box.size *= s
	elif shape is SphereShape3D:
		var sphere := shape as SphereShape3D
		sphere.radius *= maxf(s.x, maxf(s.y, s.z))
	elif shape is CapsuleShape3D:
		var capsule := shape as CapsuleShape3D
		capsule.radius *= maxf(s.x, s.z)
		capsule.height *= s.y
	elif shape is CylinderShape3D:
		var cylinder := shape as CylinderShape3D
		cylinder.radius *= maxf(s.x, s.z)
		cylinder.height *= s.y
	elif shape is ConvexPolygonShape3D:
		var convex := shape as ConvexPolygonShape3D
		var points := convex.points
		for i in points.size():
			points[i] *= s
		convex.points = points
	else:
		return null
	return shape


func _shape_max_extent(shape: Shape3D) -> float:
	if shape is BoxShape3D:
		var size := (shape as BoxShape3D).size
		return maxf(size.x, maxf(size.y, size.z))
	if shape is SphereShape3D:
		return (shape as SphereShape3D).radius * 2.0
	if shape is CapsuleShape3D:
		var capsule := shape as CapsuleShape3D
		return maxf(capsule.height, capsule.radius * 2.0)
	if shape is CylinderShape3D:
		var cylinder := shape as CylinderShape3D
		return maxf(cylinder.height, cylinder.radius * 2.0)
	if shape is ConvexPolygonShape3D:
		var points := (shape as ConvexPolygonShape3D).points
		var bounds := AABB()
		if points.is_empty():
			return 0.0
		bounds = AABB(points[0], Vector3.ZERO)
		for point in points:
			bounds = bounds.expand(point)
		return maxf(bounds.size.x, maxf(bounds.size.y, bounds.size.z))
	return INF


func _warn_species(species_id: int, message: String) -> void:
	if _warned_species.has(species_id):
		return
	_warned_species[species_id] = true
	var species := placement_database.species_library.get_species_by_id(species_id)
	var species_name := String(species.key) if species != null else str(species_id)
	push_warning("[SW Environment Collision] %s: %s." % [species_name, message])
