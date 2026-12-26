class_name BrokenMoon
extends Node3D

## Разбитая луна и пояс осколков на разных непересекающихся орбитах
## с разными наклонами, направлениями и скоростями вращения.

@export var moon_seed: int = 777
@export var moon_orbit_radius: float = 228.0
@export var moon_orbit_speed: float = 0.015
@export var shard_count: int = 24
@export var core_chunks: int = 7

var _moon_pivot: Node3D
var _shard_nodes: Array[Node3D] = []
var _shard_speeds: Array[float] = []


func _ready() -> void:
	_build_broken_moon()


func _build_broken_moon() -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = moon_seed

	_moon_pivot = Node3D.new()
	_moon_pivot.name = "MoonPivot"
	_moon_pivot.rotation = Vector3(0.18, 0.0, -0.12)
	add_child(_moon_pivot)

	var mat := StandardMaterial3D.new()
	mat.albedo_color = Color(0.68, 0.70, 0.73, 1.0)
	mat.roughness = 0.90
	mat.metallic = 0.05

	var base_pos := Vector3(moon_orbit_radius, 0.0, 0.0)

	# Крупные расколотые фрагменты ядра луны в своей орбитальной зоне (214..242м)
	for i in core_chunks:
		var chunk_mesh := _make_jagged_rock(rng, rng.randf_range(14.0, 24.0), 2)
		var mi := MeshInstance3D.new()
		mi.name = "MoonCore_%d" % i
		mi.mesh = chunk_mesh
		mi.material_override = mat
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON

		var offset := Vector3(
			rng.randf_range(-10.0, 10.0),
			rng.randf_range(-16.0, 16.0),
			rng.randf_range(-20.0, 20.0)
		)
		mi.position = base_pos + offset
		mi.rotation = Vector3(rng.randf_range(0, TAU), rng.randf_range(0, TAU), rng.randf_range(0, TAU))
		_moon_pivot.add_child(mi)

	# Непересекающиеся концентрические орбитальные оболочки для осколков (исключая зону ядра 204..252м)
	var available_radii: Array[float] = []
	var r_cur := 155.0
	while r_cur <= 295.0:
		if r_cur < 204.0 or r_cur > 252.0:
			available_radii.append(r_cur)
		r_cur += 5.0

	for i in mini(shard_count, available_radii.size()):
		var pivot := Node3D.new()
		pivot.name = "ShardOrbit_%d" % i
		# Разные наклоны орбит и случайная начальная фаза
		pivot.rotation = Vector3(
			rng.randf_range(-1.1, 1.1),
			rng.randf_range(0.0, TAU),
			rng.randf_range(-1.1, 1.1)
		)
		add_child(pivot)

		var shard_r := rng.randf_range(3.5, 8.5)
		var shard_mesh := _make_jagged_rock(rng, shard_r, 1)
		var mi := MeshInstance3D.new()
		mi.mesh = shard_mesh
		mi.material_override = mat
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
		mi.position = Vector3(available_radii[i], 0.0, 0.0)
		mi.rotation = Vector3(rng.randf_range(0, TAU), rng.randf_range(0, TAU), rng.randf_range(0, TAU))
		pivot.add_child(mi)

		_shard_nodes.append(pivot)
		var dir_sign := 1.0 if (i % 2 == 0) else -1.0
		_shard_speeds.append(dir_sign * rng.randf_range(0.010, 0.036))


func _make_jagged_rock(rng: RandomNumberGenerator, radius: float, subdiv: int) -> ArrayMesh:
	var sphere := SphereMesh.new()
	sphere.radius = radius
	sphere.height = radius * 2.0
	sphere.radial_segments = 8 if subdiv <= 1 else 12
	sphere.rings = 5 if subdiv <= 1 else 8

	var arrays := sphere.get_mesh_arrays()
	var verts: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
	var stretch := Vector3(
		rng.randf_range(0.7, 1.35),
		rng.randf_range(0.55, 1.2),
		rng.randf_range(0.7, 1.35)
	)
	for i in verts.size():
		var v := verts[i] * stretch
		var jitter := 1.0 + rng.randf_range(-0.22, 0.22)
		verts[i] = v * jitter

	arrays[Mesh.ARRAY_VERTEX] = verts
	var st := SurfaceTool.new()
	st.create_from_arrays(arrays, Mesh.PRIMITIVE_TRIANGLES)
	st.generate_normals()
	return st.commit()


func _process(delta: float) -> void:
	if _moon_pivot != null:
		_moon_pivot.rotate_y(delta * moon_orbit_speed)
	for i in _shard_nodes.size():
		_shard_nodes[i].rotate_y(delta * _shard_speeds[i])
