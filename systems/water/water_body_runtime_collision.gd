extends SWWaterBodyRuntime

## Collision and query corrections for the existing SWWaterBodyRuntime.
## Surface generation/subdivision stays in the parent script unchanged.

const PATCH_WATER_COLLISION_LAYER: int = 1 << 19


func _build_filled_area(mesh_instance: MeshInstance3D, source_mesh: ArrayMesh) -> bool:
	water_area = Area3D.new()
	water_area.name = "WaterArea"
	water_area.collision_layer = PATCH_WATER_COLLISION_LAYER
	water_area.collision_mask = collision_mask
	water_area.monitoring = false
	water_area.monitorable = true
	water_area.add_to_group("water_areas")
	mesh_instance.add_child(water_area)

	# The decomposition helper creates a temporary StaticBody3D. We only copy
	# its convex Shape3D resources into the Area3D; the temporary body itself
	# must never remain as a physical collider in the scene.
	var collision_source := MeshInstance3D.new()
	collision_source.name = "_WaterVolumeDecompositionSource"
	collision_source.mesh = source_mesh
	mesh_instance.add_child(collision_source)

	var settings := MeshConvexDecompositionSettings.new()
	settings.max_convex_hulls = max_convex_hulls
	settings.max_concavity = max_concavity
	settings.resolution = decomposition_resolution
	settings.max_num_vertices_per_convex_hull = 48
	settings.min_volume_per_convex_hull = 0.00001
	settings.normalize_mesh = true

	collision_source.create_multiple_convex_collisions(settings)

	var generated_body: StaticBody3D
	for child in collision_source.get_children():
		if child is StaticBody3D:
			generated_body = child as StaticBody3D
			break

	if generated_body == null:
		collision_source.free()
		water_area.free()
		water_area = null
		push_error(
			"[SWWaterBody] Convex decomposition produced no StaticBody3D. " +
			"Check that the complete WaterBody mesh is closed and manifold."
		)
		return false

	var area_inverse := water_area.global_transform.affine_inverse()
	var copied_shape_count := 0
	for child in generated_body.get_children():
		if not (child is CollisionShape3D):
			continue

		var source_shape := child as CollisionShape3D
		if source_shape.shape == null:
			continue

		var area_shape := CollisionShape3D.new()
		area_shape.name = "WaterVolumeHull_%02d" % copied_shape_count
		area_shape.shape = source_shape.shape
		area_shape.transform = area_inverse * source_shape.global_transform
		area_shape.disabled = false
		water_area.add_child(area_shape)
		copied_shape_count += 1

	# The generated body and its original CollisionShape3D nodes are temporary.
	collision_source.free()

	if copied_shape_count == 0:
		water_area.free()
		water_area = null
		push_error(
			"[SWWaterBody] Convex decomposition returned zero usable shapes. " +
			"No water collision has been installed."
		)
		return false

	water_area.body_entered.connect(_on_water_area_body_entered)
	water_area.body_exited.connect(_on_water_area_body_exited)
	water_area.monitoring = true

	print(
		"[SWWaterBody] Collision ready: %d convex hulls, layer %d, mask %d, source faces %d." % [
			copied_shape_count,
			water_area.collision_layer,
			water_area.collision_mask,
			int(source_mesh.get_faces().size() / 3)
		]
	)
	return true


func is_point_inside_water(world_position: Vector3) -> bool:
	if water_area == null or not is_instance_valid(water_area):
		return false
	if not water_area.is_inside_tree():
		return false

	var world := get_world_3d()
	if world == null:
		return false

	var query := PhysicsPointQueryParameters3D.new()
	query.position = world_position
	query.collision_mask = PATCH_WATER_COLLISION_LAYER
	query.collide_with_areas = true
	query.collide_with_bodies = false

	var hits := world.direct_space_state.intersect_point(query, 64)
	for hit in hits:
		if hit.get("collider") == water_area:
			return true
	return false


func is_body_inside_water(body: Node) -> bool:
	if body == null or not is_instance_valid(body):
		return false
	if water_area == null or not is_instance_valid(water_area):
		return false
	if not water_area.is_inside_tree():
		return false

	var world := get_world_3d()
	if world == null:
		return false

	var collision_nodes := body.find_children("*", "CollisionShape3D", true, false)
	for node in collision_nodes:
		var body_shape := node as CollisionShape3D
		if body_shape == null or body_shape.disabled or body_shape.shape == null:
			continue

		var query := PhysicsShapeQueryParameters3D.new()
		query.shape = body_shape.shape
		query.transform = body_shape.global_transform
		query.collision_mask = PATCH_WATER_COLLISION_LAYER
		query.collide_with_areas = true
		query.collide_with_bodies = false

		var hits := world.direct_space_state.intersect_shape(query, 64)
		for hit in hits:
			if hit.get("collider") == water_area:
				return true

	# Preserve the original Area3D signal result as a fallback for bodies that
	# have no CollisionShape3D child (or use a custom PhysicsServer shape).
	return super.is_body_inside_water(body)
