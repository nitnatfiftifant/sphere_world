class_name SurfaceSystem
extends Node

## Reads the primary global Surface ID from terrain UV2.
## Surface IDs may be mapped to gameplay categories below. Unmapped IDs retain
## the previous UV-mask footstep classification as a temporary compatibility path.
## Water is never inferred from radial distance; water meshes must opt in explicitly.

enum SurfaceType {
	GRASS,
	MUD,
	STONE,
	SNOW,
	SWAMP,
	WATER,
	WOOD,
}

const SURFACE_TYPE_COUNT := 7

@export var planet: Node3D
@export var terrain_mesh_instance: MeshInstance3D
@export var terrain_body: StaticBody3D
## Optional map: array index = Surface ID, value = SurfaceType enum value.
## Unmapped IDs use the legacy UV masks below until assigned here.
@export var surface_type_by_id: PackedInt32Array = PackedInt32Array()

@export var mask_01_tex: Texture2D = preload("res://assets/sphere_terrain/grass_mud_road_mask.png")
@export var mask_02_tex: Texture2D = preload("res://assets/sphere_terrain/snow_ground_snow_swamp_mask.png")

var _mask_01_img: Image
var _mask_02_img: Image
var _face_surface_ids: PackedInt32Array = PackedInt32Array()
var _face_uvs: PackedVector2Array = PackedVector2Array()
var _surface_data_ready: bool = false
var _task_id: int = -1


func _ready() -> void:
	if planet == null and get_tree().current_scene != null:
		planet = get_tree().current_scene

	if terrain_mesh_instance == null and planet != null:
		terrain_mesh_instance = planet.get_node_or_null("Level/sphere_world-col/SphereWorld") as MeshInstance3D
	if terrain_body == null and terrain_mesh_instance != null:
		terrain_body = terrain_mesh_instance.get_node_or_null("StaticBody3D") as StaticBody3D

	if mask_01_tex != null:
		_mask_01_img = mask_01_tex.get_image()
		if _mask_01_img != null and _mask_01_img.is_compressed():
			_mask_01_img.decompress()
	if mask_02_tex != null:
		_mask_02_img = mask_02_tex.get_image()
		if _mask_02_img != null and _mask_02_img.is_compressed():
			_mask_02_img.decompress()

	if terrain_mesh_instance != null and terrain_mesh_instance.mesh != null:
		_task_id = WorkerThreadPool.add_task(_build_face_surface_data_worker.bind(terrain_mesh_instance.mesh))


func _exit_tree() -> void:
	if _task_id != -1:
		WorkerThreadPool.wait_for_task_completion(_task_id)
		_task_id = -1


func _build_face_surface_data_worker(mesh: Mesh) -> void:
	var surface_ids := PackedInt32Array()
	var face_uvs := PackedVector2Array()

	for surface_index in mesh.get_surface_count():
		var mdt := MeshDataTool.new()
		if mdt.create_from_surface(mesh, surface_index) != OK:
			continue
		for face_index in mdt.get_face_count():
			var v0 := mdt.get_face_vertex(face_index, 0)
			var v1 := mdt.get_face_vertex(face_index, 1)
			var v2 := mdt.get_face_vertex(face_index, 2)

			var uv2_a := mdt.get_vertex_uv2(v0)
			var uv2_b := mdt.get_vertex_uv2(v1)
			var uv2_c := mdt.get_vertex_uv2(v2)
			var encoded_id := (uv2_a.x + uv2_b.x + uv2_c.x) / 3.0
			surface_ids.append(clampi(int(floor(clampf(encoded_id, 0.0, 0.999999) * 64.0)), 0, 63))

			var uv_a := mdt.get_vertex_uv(v0)
			var uv_b := mdt.get_vertex_uv(v1)
			var uv_c := mdt.get_vertex_uv(v2)
			face_uvs.append((uv_a + uv_b + uv_c) / 3.0)

	call_deferred("_on_surface_data_ready", surface_ids, face_uvs)


func _on_surface_data_ready(surface_ids: PackedInt32Array, face_uvs: PackedVector2Array) -> void:
	_face_surface_ids = surface_ids
	_face_uvs = face_uvs
	_surface_data_ready = true


func get_surface_id_for_face(face_index: int) -> int:
	if not _surface_data_ready or face_index < 0 or face_index >= _face_surface_ids.size():
		return 0
	return _face_surface_ids[face_index]


func get_surface_type_for_id(surface_id: int) -> SurfaceType:
	if surface_id >= 0 and surface_id < surface_type_by_id.size():
		return clampi(surface_type_by_id[surface_id], 0, SURFACE_TYPE_COUNT - 1) as SurfaceType
	return SurfaceType.STONE


func detect_surface(_foot_pos: Vector3, collider: Object, face_index: int) -> SurfaceType:
	if collider is Node:
		var node := collider as Node
		if node.has_meta("surface_type"):
			return clampi(int(node.get_meta("surface_type")), 0, SURFACE_TYPE_COUNT - 1) as SurfaceType
		if node.is_in_group("surface_water"):
			return SurfaceType.WATER
		if node.is_in_group("surface_wood"):
			return SurfaceType.WOOD
		if node.is_in_group("surface_stone"):
			return SurfaceType.STONE
		if node.has_meta("surface_id"):
			return get_surface_type_for_id(int(node.get_meta("surface_id")))

	if collider == terrain_body and _surface_data_ready:
		var surface_id := get_surface_id_for_face(face_index)
		if surface_id >= 0 and surface_id < surface_type_by_id.size():
			return get_surface_type_for_id(surface_id)
		if face_index >= 0 and face_index < _face_uvs.size():
			return _sample_legacy_surface_at_uv(_face_uvs[face_index])

	return SurfaceType.STONE


func _sample_legacy_surface_at_uv(uv: Vector2) -> SurfaceType:
	var u := fposmod(uv.x, 1.0)
	var v := fposmod(uv.y, 1.0)

	if _mask_02_img != null:
		var x2 := clampi(int(u * _mask_02_img.get_width()), 0, _mask_02_img.get_width() - 1)
		var y2 := clampi(int(v * _mask_02_img.get_height()), 0, _mask_02_img.get_height() - 1)
		var m2 := _mask_02_img.get_pixel(x2, y2)
		if m2.a > 0.2:
			if m2.b > 0.35:
				return SurfaceType.SWAMP
			if m2.g > 0.35 or m2.r > 0.35:
				return SurfaceType.SNOW

	if _mask_01_img != null:
		var x1 := clampi(int(u * _mask_01_img.get_width()), 0, _mask_01_img.get_width() - 1)
		var y1 := clampi(int(v * _mask_01_img.get_height()), 0, _mask_01_img.get_height() - 1)
		var m1 := _mask_01_img.get_pixel(x1, y1)
		if m1.b > 0.35:
			return SurfaceType.STONE
		if m1.g > 0.35 or m1.r > 0.5:
			return SurfaceType.MUD

	return SurfaceType.GRASS


static func get_speed_multiplier(surface: SurfaceType) -> float:
	match surface:
		SurfaceType.SWAMP:
			return 0.65
		SurfaceType.MUD:
			return 0.85
		SurfaceType.SNOW:
			return 0.9
		SurfaceType.WATER:
			return 0.55
		SurfaceType.STONE:
			return 1.05
		_:
			return 1.0


static func get_particle_color(surface: SurfaceType) -> Color:
	match surface:
		SurfaceType.GRASS:
			return Color(0.35, 0.55, 0.22, 1.0)
		SurfaceType.MUD:
			return Color(0.32, 0.22, 0.14, 1.0)
		SurfaceType.STONE:
			return Color(0.58, 0.58, 0.56, 1.0)
		SurfaceType.SNOW:
			return Color(0.90, 0.95, 1.0, 1.0)
		SurfaceType.SWAMP:
			return Color(0.24, 0.34, 0.20, 1.0)
		SurfaceType.WATER:
			return Color(0.55, 0.82, 0.92, 1.0)
		SurfaceType.WOOD:
			return Color(0.45, 0.30, 0.18, 1.0)
	return Color(0.6, 0.6, 0.6, 1.0)
