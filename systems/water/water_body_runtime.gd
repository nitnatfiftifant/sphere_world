class_name SWWaterBodyRuntime
extends Node3D

## Runtime wrapper for one closed, authored SphereWorld WaterBody mesh.
## The source mesh remains untouched for convex volume decomposition.
## Only SW_Water_Surface faces are Loop-subdivided for rendering.

signal body_entered_water(body: Node3D)
signal body_exited_water(body: Node3D)

const DEFAULT_SURFACE_MATERIAL: ShaderMaterial = preload("res://systems/water/materials/water_surface_material.tres")
const SURFACE_MATERIAL_NAME := "sw_water_surface"
const WATER_AREA_COLLISION_LAYER: int = 1 << 19

@export var collision_mask: int = 1
@export_range(4, 128, 1) var max_convex_hulls: int = 32
@export_range(0.0, 1.0, 0.01) var max_concavity: float = 0.05
@export_range(10000, 500000, 1000) var decomposition_resolution: int = 50000
@export_range(0, 3, 1) var render_subdivision_levels: int = 2
@export var visible_surface_material: Material
@export var smooth_surface_normals: bool = true

var water_area: Area3D
var _inside_bodies: Dictionary = {}
var _initialized: bool = false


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
		push_error("[SWWaterBody] Expected separate surface and volume material surfaces. Re-export the WaterBody from Blender.")
		return

	var render_mesh := _build_visible_surface_mesh(water_mesh_instance, source_mesh)
	if render_mesh == null or render_mesh.get_surface_count() == 0:
		push_error("[SWWaterBody] No faces use the '%s' material. Assign visible water faces in Blender." % SURFACE_MATERIAL_NAME)
		return

	# The closed authoring mesh is passed to collision decomposition before the
	# render-only mesh replaces it. Subdivision therefore never inflates collision cost.
	if not _build_filled_area(water_mesh_instance, source_mesh):
		return

	water_mesh_instance.mesh = render_mesh
	water_mesh_instance.add_to_group("surface_water")
	_initialized = true
	print("[SWWaterBody] Initialized '%s': %d render triangles, %d convex volume hull(s), subdivision level %d." % [
		name,
		_get_render_triangle_count(render_mesh),
		_get_collision_shape_count(),
		render_subdivision_levels
	])


func _find_water_mesh_instance() -> MeshInstance3D:
	var candidates := find_children("*", "MeshInstance3D", true, false)
	if candidates.size() == 1:
		return candidates[0] as MeshInstance3D
	if candidates.size() > 1:
		push_error("[SWWaterBody] Expected one authored mesh object, found %d." % candidates.size())
	return null


func _build_visible_surface_mesh(mesh_instance: MeshInstance3D, source_mesh: ArrayMesh) -> ArrayMesh:
	var visible_mesh := ArrayMesh.new()
	visible_mesh.resource_name = "%s_VisibleSurface" % source_mesh.resource_name

	var selected_material: Material = visible_surface_material
	if selected_material == null:
		selected_material = DEFAULT_SURFACE_MATERIAL
	selected_material = selected_material.duplicate(true) as Material

	for source_surface_index in source_mesh.get_surface_count():
		var source_material := mesh_instance.get_active_material(source_surface_index)
		if not _is_surface_material(source_material):
			continue

		var source_for_render: ArrayMesh
		if render_subdivision_levels > 0 and source_mesh.surface_get_primitive_type(source_surface_index) == Mesh.PRIMITIVE_TRIANGLES:
			source_for_render = _build_loop_subdivided_surface(source_mesh, source_surface_index, render_subdivision_levels)
		elif smooth_surface_normals and source_mesh.surface_get_primitive_type(source_surface_index) == Mesh.PRIMITIVE_TRIANGLES:
			source_for_render = _build_smoothed_surface(source_mesh, source_surface_index)

		var arrays: Array
		var format: int
		if source_for_render != null and source_for_render.get_surface_count() > 0:
			arrays = source_for_render.surface_get_arrays(0)
			format = source_for_render.surface_get_format(0)
		else:
			arrays = source_mesh.surface_get_arrays(source_surface_index)
			format = source_mesh.surface_get_format(source_surface_index)

		var new_surface_index := visible_mesh.get_surface_count()
		visible_mesh.add_surface_from_arrays(
			source_mesh.surface_get_primitive_type(source_surface_index),
			arrays,
			[],
			{},
			format
		)
		visible_mesh.surface_set_material(new_surface_index, selected_material)

	return visible_mesh


func _build_smoothed_surface(source_mesh: ArrayMesh, surface_index: int) -> ArrayMesh:
	var surface_tool := SurfaceTool.new()
	surface_tool.create_from(source_mesh, surface_index)
	surface_tool.generate_normals()
	surface_tool.generate_tangents()
	return surface_tool.commit()


func _build_loop_subdivided_surface(source_mesh: ArrayMesh, surface_index: int, levels: int) -> ArrayMesh:
	var source_arrays := source_mesh.surface_get_arrays(surface_index)
	var vertices: PackedVector3Array = source_arrays[Mesh.ARRAY_VERTEX]
	var indices: PackedInt32Array = source_arrays[Mesh.ARRAY_INDEX]
	var uvs: PackedVector2Array = source_arrays[Mesh.ARRAY_TEX_UV]
	var normals: PackedVector3Array = source_arrays[Mesh.ARRAY_NORMAL]

	if vertices.is_empty() or indices.size() < 3 or indices.size() % 3 != 0:
		push_warning("[SWWaterBody] Surface subdivision skipped: source mesh has no valid indexed triangles.")
		return null
	if uvs.size() != vertices.size():
		uvs.resize(vertices.size())
		for vertex_index in vertices.size():
			uvs[vertex_index] = Vector2(vertices[vertex_index].x, vertices[vertex_index].z) * 0.01
	if normals.size() != vertices.size():
		normals = _calculate_vertex_normals(vertices, indices)
	else:
		for vertex_index in normals.size():
			normals[vertex_index] = normals[vertex_index].normalized()

	for _level in range(levels):
		var edge_opposites: Dictionary = {}
		var neighbours: Array[Dictionary] = []
		neighbours.resize(vertices.size())
		for vertex_index in vertices.size():
			neighbours[vertex_index] = {}

		for triangle_index in range(0, indices.size(), 3):
			var a := indices[triangle_index]
			var b := indices[triangle_index + 1]
			var c := indices[triangle_index + 2]
			_add_edge(edge_opposites, neighbours, a, b, c)
			_add_edge(edge_opposites, neighbours, b, c, a)
			_add_edge(edge_opposites, neighbours, c, a, b)

		var boundary_vertices := PackedByteArray()
		boundary_vertices.resize(vertices.size())
		for edge_variant in edge_opposites.keys():
			var edge: Vector2i = edge_variant
			var opposite_vertices: PackedInt32Array = edge_opposites[edge]
			if opposite_vertices.size() != 2:
				boundary_vertices[edge.x] = 1
				boundary_vertices[edge.y] = 1

		var refined_vertices := vertices.duplicate()
		var refined_uvs := uvs.duplicate()
		var refined_normals := normals.duplicate()

		# Loop vertex rule for interior vertices. Boundary vertices stay fixed,
		# preserving the authored outline of the water surface.
		for vertex_index in vertices.size():
			if boundary_vertices[vertex_index] != 0:
				continue
			var adjacent: Array = neighbours[vertex_index].keys()
			var degree := adjacent.size()
			if degree < 3:
				continue
			var beta := 3.0 / 16.0 if degree == 3 else 3.0 / (8.0 * float(degree))
			var neighbour_sum := Vector3.ZERO
			var normal_sum := Vector3.ZERO
			for neighbour_variant in adjacent:
				var neighbour_index := int(neighbour_variant)
				neighbour_sum += vertices[neighbour_index]
				normal_sum += normals[neighbour_index]
			refined_vertices[vertex_index] = vertices[vertex_index] * (1.0 - float(degree) * beta) + neighbour_sum * beta
			var smoothed_normal := normals[vertex_index] * (1.0 - float(degree) * beta) + normal_sum * beta
			if smoothed_normal.length_squared() > 0.0000001:
				refined_normals[vertex_index] = smoothed_normal.normalized()

		var edge_indices: Dictionary = {}
		for edge_variant in edge_opposites.keys():
			var edge: Vector2i = edge_variant
			var opposite_vertices: PackedInt32Array = edge_opposites[edge]
			var midpoint: Vector3
			var midpoint_normal: Vector3
			if opposite_vertices.size() == 2:
				midpoint = (vertices[edge.x] + vertices[edge.y]) * 0.375
				midpoint += (vertices[opposite_vertices[0]] + vertices[opposite_vertices[1]]) * 0.125
				midpoint_normal = (normals[edge.x] + normals[edge.y]) * 0.375
				midpoint_normal += (normals[opposite_vertices[0]] + normals[opposite_vertices[1]]) * 0.125
			else:
				midpoint = (vertices[edge.x] + vertices[edge.y]) * 0.5
				midpoint_normal = (normals[edge.x] + normals[edge.y]) * 0.5
			var midpoint_index := refined_vertices.size()
			edge_indices[edge] = midpoint_index
			refined_vertices.append(midpoint)
			refined_uvs.append((uvs[edge.x] + uvs[edge.y]) * 0.5)
			refined_normals.append(midpoint_normal.normalized() if midpoint_normal.length_squared() > 0.0000001 else Vector3.ZERO)

		var refined_indices := PackedInt32Array()
		refined_indices.resize(indices.size() * 4)
		var output_index := 0
		for triangle_index in range(0, indices.size(), 3):
			var a := indices[triangle_index]
			var b := indices[triangle_index + 1]
			var c := indices[triangle_index + 2]
			var ab := int(edge_indices[_edge_key(a, b)])
			var bc := int(edge_indices[_edge_key(b, c)])
			var ca := int(edge_indices[_edge_key(c, a)])
			refined_indices[output_index] = a
			refined_indices[output_index + 1] = ab
			refined_indices[output_index + 2] = ca
			refined_indices[output_index + 3] = ab
			refined_indices[output_index + 4] = b
			refined_indices[output_index + 5] = bc
			refined_indices[output_index + 6] = ca
			refined_indices[output_index + 7] = bc
			refined_indices[output_index + 8] = c
			refined_indices[output_index + 9] = ab
			refined_indices[output_index + 10] = bc
			refined_indices[output_index + 11] = ca
			output_index += 12

		vertices = refined_vertices
		uvs = refined_uvs
		normals = refined_normals
		indices = refined_indices

	var geometric_normals := PackedVector3Array()
	geometric_normals.resize(vertices.size())
	for triangle_index in range(0, indices.size(), 3):
		var a := indices[triangle_index]
		var b := indices[triangle_index + 1]
		var c := indices[triangle_index + 2]
		var face_normal := (vertices[b] - vertices[a]).cross(vertices[c] - vertices[a])
		geometric_normals[a] += face_normal
		geometric_normals[b] += face_normal
		geometric_normals[c] += face_normal
	for vertex_index in geometric_normals.size():
		if geometric_normals[vertex_index].length_squared() > 0.0000001:
			geometric_normals[vertex_index] = geometric_normals[vertex_index].normalized()
		elif normals[vertex_index].length_squared() > 0.0000001:
			geometric_normals[vertex_index] = normals[vertex_index].normalized()

	var refined_arrays: Array = []
	refined_arrays.resize(Mesh.ARRAY_MAX)
	refined_arrays[Mesh.ARRAY_VERTEX] = vertices
	refined_arrays[Mesh.ARRAY_NORMAL] = geometric_normals
	refined_arrays[Mesh.ARRAY_TEX_UV] = uvs
	refined_arrays[Mesh.ARRAY_INDEX] = indices

	var refined_mesh := ArrayMesh.new()
	refined_mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, refined_arrays)
	var tangent_tool := SurfaceTool.new()
	tangent_tool.create_from(refined_mesh, 0)
	tangent_tool.generate_tangents()
	return tangent_tool.commit()


func _calculate_vertex_normals(
	vertices: PackedVector3Array,
	indices: PackedInt32Array
) -> PackedVector3Array:
	var result := PackedVector3Array()
	result.resize(vertices.size())
	for triangle_index in range(0, indices.size(), 3):
		var a := indices[triangle_index]
		var b := indices[triangle_index + 1]
		var c := indices[triangle_index + 2]
		var face_normal := (vertices[b] - vertices[a]).cross(vertices[c] - vertices[a])
		result[a] += face_normal
		result[b] += face_normal
		result[c] += face_normal
	for vertex_index in result.size():
		if result[vertex_index].length_squared() > 0.0000001:
			result[vertex_index] = result[vertex_index].normalized()
	return result


func _add_edge(
	edges: Dictionary,
	neighbours: Array[Dictionary],
	a: int,
	b: int,
	opposite: int
) -> void:
	neighbours[a][b] = true
	neighbours[b][a] = true
	var key := _edge_key(a, b)
	var opposite_vertices: PackedInt32Array = edges.get(key, PackedInt32Array())
	opposite_vertices.append(opposite)
	edges[key] = opposite_vertices


func _edge_key(a: int, b: int) -> Vector2i:
	return Vector2i(mini(a, b), maxi(a, b))


func _is_surface_material(material: Material) -> bool:
	if material == null:
		return false
	var material_name := material.resource_name.strip_edges().to_lower()
	if material_name.is_empty() and not material.resource_path.is_empty():
		material_name = material.resource_path.get_file().get_basename().to_lower()
	return material_name == SURFACE_MATERIAL_NAME


func _build_filled_area(mesh_instance: MeshInstance3D, source_mesh: ArrayMesh) -> bool:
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



func _get_render_triangle_count(mesh: ArrayMesh) -> int:
	var result := 0
	for surface_index in mesh.get_surface_count():
		var arrays := mesh.surface_get_arrays(surface_index)
		var indices: PackedInt32Array = arrays[Mesh.ARRAY_INDEX]
		if not indices.is_empty():
			result += indices.size() / 3
		else:
			var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
			result += vertices.size() / 3
	return result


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
