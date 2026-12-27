class_name SurfaceSystem
extends Node

## Определяет игровой тип поверхности по глобальному Surface ID.
## Surface ID отвечает за визуальный материал, а эта таблица отдельно задаёт
## игровую классификацию: шаги, скорость и частицы.
## Вода определяется только явно размеченными объектами, не радиусом планеты.

enum SurfaceType {
	GRASS,
	MUD,
	STONE,
	SNOW,
	SWAMP,
	WATER,
	WOOD,
}

const SURFACE_TYPE_COUNT: int = 7
const SURFACE_ID_COUNT: int = 64

@export var planet: Node3D
@export var terrain_mesh_instance: MeshInstance3D
@export var terrain_body: StaticBody3D
## Индекс массива = Surface ID, значение = SurfaceType.
## Незаданные ID явно переходят в STONE, без старых UV-масок.
@export var surface_type_by_id: PackedInt32Array = PackedInt32Array()

var _face_surface_ids: PackedInt32Array = PackedInt32Array()
var _surface_data_ready: bool = false
var _task_id: int = -1


func _ready() -> void:
	if planet == null and get_tree().current_scene != null:
		planet = get_tree().current_scene

	if terrain_mesh_instance == null and planet != null:
		terrain_mesh_instance = planet.get_node_or_null("Level/sphere_world-col/SphereWorld") as MeshInstance3D
	if terrain_body == null and terrain_mesh_instance != null:
		terrain_body = terrain_mesh_instance.get_node_or_null("StaticBody3D") as StaticBody3D

	if surface_type_by_id.is_empty():
		push_warning("[SurfaceSystem] surface_type_by_id is empty. Terrain footsteps currently use STONE until the Surface ID gameplay map is assigned.")
	elif surface_type_by_id.size() > SURFACE_ID_COUNT:
		push_warning("[SurfaceSystem] surface_type_by_id has %d entries; only the first %d Surface IDs are valid." % [surface_type_by_id.size(), SURFACE_ID_COUNT])

	if terrain_mesh_instance != null and terrain_mesh_instance.mesh != null:
		_task_id = WorkerThreadPool.add_task(_build_face_surface_data_worker.bind(terrain_mesh_instance.mesh))
	else:
		push_warning("[SurfaceSystem] Terrain mesh was not found. Terrain surface lookup will use STONE.")


func _exit_tree() -> void:
	if _task_id != -1:
		WorkerThreadPool.wait_for_task_completion(_task_id)
		_task_id = -1


func _build_face_surface_data_worker(mesh: Mesh) -> void:
	var surface_ids := PackedInt32Array()

	for surface_index in mesh.get_surface_count():
		var mesh_data := MeshDataTool.new()
		if mesh_data.create_from_surface(mesh, surface_index) != OK:
			continue

		for face_index in mesh_data.get_face_count():
			var vertex_a: int = mesh_data.get_face_vertex(face_index, 0)
			var vertex_b: int = mesh_data.get_face_vertex(face_index, 1)
			var vertex_c: int = mesh_data.get_face_vertex(face_index, 2)

			var uv2_a: Vector2 = mesh_data.get_vertex_uv2(vertex_a)
			var uv2_b: Vector2 = mesh_data.get_vertex_uv2(vertex_b)
			var uv2_c: Vector2 = mesh_data.get_vertex_uv2(vertex_c)
			var encoded_id: float = (uv2_a.x + uv2_b.x + uv2_c.x) / 3.0
			var surface_id: int = clampi(int(floor(clampf(encoded_id, 0.0, 0.999999) * float(SURFACE_ID_COUNT))), 0, SURFACE_ID_COUNT - 1)
			surface_ids.append(surface_id)

	call_deferred("_on_surface_data_ready", surface_ids)


func _on_surface_data_ready(surface_ids: PackedInt32Array) -> void:
	_face_surface_ids = surface_ids
	_surface_data_ready = true
	print("[SurfaceSystem] Loaded Surface IDs for %d terrain faces." % _face_surface_ids.size())


func get_surface_id_for_face(face_index: int) -> int:
	if not _surface_data_ready or face_index < 0 or face_index >= _face_surface_ids.size():
		return -1
	return _face_surface_ids[face_index]


func get_surface_type_for_id(surface_id: int) -> SurfaceType:
	if surface_id < 0 or surface_id >= SURFACE_ID_COUNT:
		return SurfaceType.STONE
	if surface_id >= surface_type_by_id.size():
		return SurfaceType.STONE

	var mapped_type: int = surface_type_by_id[surface_id]
	if mapped_type < 0 or mapped_type >= SURFACE_TYPE_COUNT:
		return SurfaceType.STONE
	return mapped_type as SurfaceType


func detect_surface(_foot_pos: Vector3, collider: Object, face_index: int) -> SurfaceType:
	if collider is Node:
		var node := collider as Node
		if node.has_meta("surface_type"):
			var metadata_type: int = int(node.get_meta("surface_type"))
			if metadata_type >= 0 and metadata_type < SURFACE_TYPE_COUNT:
				return metadata_type as SurfaceType
			return SurfaceType.STONE
		if node.is_in_group("surface_water"):
			return SurfaceType.WATER
		if node.is_in_group("surface_wood"):
			return SurfaceType.WOOD
		if node.is_in_group("surface_stone"):
			return SurfaceType.STONE
		if node.has_meta("surface_id"):
			return get_surface_type_for_id(int(node.get_meta("surface_id")))

	if collider == terrain_body and _surface_data_ready:
		return get_surface_type_for_id(get_surface_id_for_face(face_index))

	return SurfaceType.STONE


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
