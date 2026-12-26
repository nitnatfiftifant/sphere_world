class_name SurfaceSystem
extends Node

## Определяет тип поверхности под ногами игрока по воде, метаданным коллайдера
## и маскам биомов SphereWorld (через face_index в фоновом потоке).

enum SurfaceType {
	GRASS,
	MUD,
	STONE,
	SNOW,
	SWAMP,
	WATER,
	WOOD,
}

@export var planet: Node3D
@export var terrain_mesh_instance: MeshInstance3D
@export var terrain_body: StaticBody3D
@export var water_radius: float = 502.5

@export var mask_01_tex: Texture2D = preload("res://assets/sphere_terrain/grass_mud_road_mask.png")
@export var mask_02_tex: Texture2D = preload("res://assets/sphere_terrain/snow_ground_snow_swamp_mask.png")

var _mask_01_img: Image
var _mask_02_img: Image
var _face_uvs: PackedVector2Array = PackedVector2Array()
var _uvs_ready: bool = false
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
		_task_id = WorkerThreadPool.add_task(_build_face_uvs_worker.bind(terrain_mesh_instance.mesh))


func _exit_tree() -> void:
	if _task_id != -1:
		WorkerThreadPool.wait_for_task_completion(_task_id)
		_task_id = -1


func _build_face_uvs_worker(mesh: Mesh) -> void:
	if mesh.get_surface_count() == 0:
		return
	var mdt := MeshDataTool.new()
	if mdt.create_from_surface(mesh, 0) != OK:
		return

	var face_count := mdt.get_face_count()
	var uvs := PackedVector2Array()
	uvs.resize(face_count)

	for i in face_count:
		var uv0 := mdt.get_vertex_uv(mdt.get_face_vertex(i, 0))
		var uv1 := mdt.get_vertex_uv(mdt.get_face_vertex(i, 1))
		var uv2 := mdt.get_vertex_uv(mdt.get_face_vertex(i, 2))
		uvs[i] = (uv0 + uv1 + uv2) / 3.0

	call_deferred("_on_uvs_ready", uvs)


func _on_uvs_ready(uvs: PackedVector2Array) -> void:
	_face_uvs = uvs
	_uvs_ready = true


func detect_surface(foot_pos: Vector3, collider: Object, face_index: int) -> SurfaceType:
	if planet != null:
		var dist := foot_pos.distance_to(planet.global_position)
		if dist >= water_radius - 0.15:
			return SurfaceType.WATER

	if collider != null:
		if collider is Node:
			var node := collider as Node
			if node.has_meta("surface_type"):
				return int(node.get_meta("surface_type")) as SurfaceType
			if node.is_in_group("surface_wood"):
				return SurfaceType.WOOD
			if node.is_in_group("surface_stone"):
				return SurfaceType.STONE

		if collider == terrain_body and _uvs_ready and face_index >= 0 and face_index < _face_uvs.size():
			return _sample_biome_at_uv(_face_uvs[face_index])

	return SurfaceType.STONE


func _sample_biome_at_uv(uv: Vector2) -> SurfaceType:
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
