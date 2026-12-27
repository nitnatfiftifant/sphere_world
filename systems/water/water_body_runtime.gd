class_name SWWaterBodyRuntime
extends Node3D

## Runtime wrapper for a single-mesh SphereWorld WaterBody GLB.
## The source mesh uses two material slots:
## - SW_Water_Surface: rendered.
## - SW_Water_Volume: hidden, but used to build the filled Area3D volume.

signal body_entered_water(body: Node3D)
signal body_exited_water(body: Node3D)

@export var collision_mask: int = 1
@export_range(4, 128, 1) var max_convex_hulls: int = 32
@export_range(0.0, 1.0, 0.01) var max_concavity: float = 0.05
@export_range(10000, 500000, 1000) var decomposition_resolution: int = 50000
@export var visible_surface_material: Material

var water_area: Area3D
var _inside_bodies: Dictionary = {}
var _initialized: bool = false

const SURFACE_MATERIAL_NAME := "sw_water_surface"
const WATER_AREA_COLLISION_LAYER: int = 1 << 19


func _ready() -> void:
	if Engine.is_editor_hint():
		return
	add_to_group("water_bodies")
	_initialize_water_body.call_deferred()


func _initialize_water_body() -> void:
	if _initialized or not is_inside_tree():
		return

	var water_mesh_instance := _find_water_mesh_instance()
	if water_mesh_instance == null:
		push_error("[SWWaterBody] No MeshInstance3D was found under '%s'." % name)
		return
	if not (water_mesh_instance.mesh is ArrayMesh):
		push_error("[SWWaterBody] WaterBody must import as an ArrayMesh.")
		return

	var source_mesh := water_mesh_instance.mesh as ArrayMesh
	if source_mesh.get_surface_count() < 2:
		push_error("[SWWaterBody] Expected separate surface and volume material surfaces. Re-export with SphereWorld Water 0.2.0.")
		return

	var render_mesh := _build_visible_surface_mesh(water_mesh_instance, source_mesh)
	if render_mesh == null or render_mesh.get_surface_count() == 0:
		push_error("[SWWaterBody] No faces use the '%s' material. Assign visible water faces in Blender." % SURFACE_MATERIAL_NAME)
		return

	if not _build_filled_area(water_mesh_instance, source_mesh):
		return

	water_mesh_instance.mesh = render_mesh
	water_mesh_instance.add_to_group("surface_water")
	_initialized = true
	print("[SWWaterBody] Initialized '%s' with %d convex water-volume hull(s)." % [name, _get_collision_shape_count()])


func _find_water_mesh_instance() -> MeshInstance3D:
	var candidates := find_children("*", "MeshInstance3D", true, false)
	if candidates.size() == 1:
		return candidates[0] as MeshInstance3D
	if candidates.size() > 1:
		push_error("[SWWaterBody] Expected one authored mesh object, found %d." % candidates.size())
	return null


func _build_visible_surface_mesh(
	mesh_instance: MeshInstance3D,
	source_mesh: ArrayMesh
) -> ArrayMesh:
	var visible_mesh := ArrayMesh.new()
	visible_mesh.resource_name = "%s_VisibleSurface" % source_mesh.resource_name

	for source_surface_index in source_mesh.get_surface_count():
		var material := mesh_instance.get_active_material(source_surface_index)
		if not _is_surface_material(material):
			continue

		var new_surface_index := visible_mesh.get_surface_count()
		visible_mesh.add_surface_from_arrays(
			source_mesh.surface_get_primitive_type(source_surface_index),
			source_mesh.surface_get_arrays(source_surface_index),
			[],
			{},
			source_mesh.surface_get_format(source_surface_index)
		)
		var selected_material: Material = visible_surface_material if visible_surface_material != null else material
		visible_mesh.surface_set_material(new_surface_index, selected_material)

	return visible_mesh


func _is_surface_material(material: Material) -> bool:
	if material == null:
		return false
	var material_name := material.resource_name.strip_edges().to_lower()
	if material_name.is_empty() and not material.resource_path.is_empty():
		material_name = material.resource_path.get_file().get_basename().to_lower()
	return material_name == SURFACE_MATERIAL_NAME


func _build_filled_area(
	mesh_instance: MeshInstance3D,
	source_mesh: ArrayMesh
) -> bool:
	water_area = Area3D.new()
	water_area.name = "WaterArea"
	water_area.collision_layer = WATER_AREA_COLLISION_LAYER
	water_area.collision_mask = collision_mask
	water_area.monitoring = true
	water_area.monitorable = true
	water_area.add_to_group("water_areas")
	mesh_instance.add_child(water_area)

	var collision_source := MeshInstance3D.new()
	collision_source.name = "_WaterVolumeDecompositionSource"
	collision_source.mesh = source_mesh
	mesh_instance.add_child(collision_source)

	var settings := MeshConvexDecompositionSettings.new()
	settings.max_convex_hulls = max_convex_hulls
	settings.max_concavity = max_concavity
	settings.resolution = decomposition_resolution
	settings.max_num_vertices_per_convex_hull = 48
	collision_source.create_multiple_convex_collisions(settings)

	var generated_body: StaticBody3D
	for child in collision_source.get_children():
		if child is StaticBody3D:
			generated_body = child as StaticBody3D
			break

	if generated_body == null:
		collision_source.free()
		water_area.queue_free()
		water_area = null
		push_error("[SWWaterBody] Godot could not generate convex volume shapes from this mesh.")
		return false

	var moved_shape_count := 0
	for child in generated_body.get_children():
		if child is CollisionShape3D:
			(child as CollisionShape3D).reparent(water_area, true)
			moved_shape_count += 1

	collision_source.free()
	if moved_shape_count == 0:
		water_area.queue_free()
		water_area = null
		push_error("[SWWaterBody] Convex decomposition returned no CollisionShape3D nodes.")
		return false

	water_area.body_entered.connect(_on_water_area_body_entered)
	water_area.body_exited.connect(_on_water_area_body_exited)
	return true


func _get_collision_shape_count() -> int:
	if water_area == null:
		return 0
	var count := 0
	for child in water_area.get_children():
		if child is CollisionShape3D:
			count += 1
	return count


func _on_water_area_body_entered(body: Node3D) -> void:
	if not is_instance_valid(body):
		return
	_inside_bodies[body.get_instance_id()] = weakref(body)
	body_entered_water.emit(body)


func _on_water_area_body_exited(body: Node3D) -> void:
	if not is_instance_valid(body):
		return
	_inside_bodies.erase(body.get_instance_id())
	body_exited_water.emit(body)


func is_body_inside_water(body: Node) -> bool:
	if body == null or not is_instance_valid(body):
		return false
	return _inside_bodies.has(body.get_instance_id())
