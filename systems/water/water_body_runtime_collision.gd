extends "res://systems/water/water_body_runtime.gd"

## Runtime collision layer for the authored, closed WaterBody mesh.
## Surface extraction/subdivision stays in water_body_runtime.gd.

const WATER_AREA_LAYER: int = 1 << 19 # Physics layer 20.


func _build_filled_area(mesh_instance: MeshInstance3D, source_mesh: ArrayMesh) -> bool:
	print("[SWWaterBody] Building collision for '%s': %d surfaces, %d source faces." % [
		mesh_instance.get_path(),
		source_mesh.get_surface_count(),
		int(source_mesh.get_faces().size() / 3)
	])

	water_area = Area3D.new()
	water_area.name = "WaterArea"
	water_area.collision_layer = WATER_AREA_LAYER
	water_area.collision_mask = collision_mask
	water_area.monitoring = false
	water_area.monitorable = true
	water_area.add_to_group("water_areas")
	mesh_instance.add_child(water_area)

	# Create the VHACD result on a temporary mesh instance. It generates one
	# StaticBody3D with several convex CollisionShape3D children.
	var collision_source := MeshInstance3D.new()
	collision_source.name = "_WaterVolumeDecompositionSource"
	collision_source.mesh = source_mesh
	mesh_instance.add_child(collision_source)

	var settings := MeshConvexDecompositionSettings.new()
	settings.max_convex_hulls = max_convex_hulls
	settings.max_concavity = max_concavity
	settings.resolution = decomposition_resolution
	settings.max_num_vertices_per_convex_hull = 48
	settings.min_volume_per_convex_hull = 0.0001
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
			"[SWWaterBody] VHACD returned no StaticBody3D for '%s'. " % name +
			"The volume mesh could not be decomposed."
		)
		return false

	# The temporary source and WaterArea are siblings under the same imported
	# MeshInstance3D. Convert each generated shape's world transform to the
	# WaterArea's local space before copying it.
	var area_inverse := water_area.global_transform.affine_inverse()
	var copied_shape_count := 0
	for child in generated_body.get_children():
		if not (child is CollisionShape3D):
			continue

		var source_shape := child as CollisionShape3D
		if source_shape.shape == null:
			continue

		var target_shape := CollisionShape3D.new()
		target_shape.name = "WaterVolumeHull_%02d" % copied_shape_count
		target_shape.shape = source_shape.shape
		target_shape.transform = area_inverse * source_shape.global_transform
		target_shape.disabled = false
		water_area.add_child(target_shape)
		copied_shape_count += 1

	collision_source.free()

	if copied_shape_count == 0:
		water_area.free()
		water_area = null
		push_error("[SWWaterBody] VHACD returned a StaticBody3D, but it contained no usable collision shapes.")
		return false

	# This MUST remain enabled: CharacterController relies on body_entered and
	# body_exited to maintain its is_in_water state. monitorable also allows
	# the camera's Area3D probe to detect this WaterArea.
	water_area.body_entered.connect(_on_water_area_body_entered)
	water_area.body_exited.connect(_on_water_area_body_exited)
	water_area.monitoring = true

	water_area.body_entered.connect(_debug_body_entered)
	water_area.body_exited.connect(_debug_body_exited)

	print("[SWWaterBody] Collision ready: %d convex hulls | layer=%d mask=%d monitoring=%s monitorable=%s." % [
		copied_shape_count,
		water_area.collision_layer,
		water_area.collision_mask,
		str(water_area.monitoring),
		str(water_area.monitorable)
	])
	return true


func _debug_body_entered(body: Node3D) -> void:
	print("[SWWaterBody] Body entered WaterArea: %s" % body.get_path())


func _debug_body_exited(body: Node3D) -> void:
	print("[SWWaterBody] Body exited WaterArea: %s" % body.get_path())
