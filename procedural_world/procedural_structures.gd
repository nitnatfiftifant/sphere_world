class_name ProceduralStructures
extends Node3D

## Генерирует одинокие вышки, линии ЛЭП с проводами, бетонные постройки/руины
## и монументальные арки вдоль дорог и опорных точек сферы с учётом вогнутой кривизны.

const PlanetScript := preload("res://procedural_world/procedural_planet.gd")

@export var planet: Node3D

var _mat_concrete: StandardMaterial3D
var _mat_rust: StandardMaterial3D
var _mat_wood: StandardMaterial3D
var _mat_cable: StandardMaterial3D


func _ready() -> void:
	if planet == null and get_parent() != null:
		planet = get_parent().get_node_or_null("ProceduralPlanet") as Node3D

	_init_materials()
	if planet != null and planet.has_signal("world_generated"):
		planet.connect("world_generated", _on_world_generated)


func _init_materials() -> void:
	_mat_concrete = StandardMaterial3D.new()
	_mat_concrete.albedo_color = Color(0.44, 0.45, 0.43, 1.0)
	_mat_concrete.roughness = 0.92

	_mat_rust = StandardMaterial3D.new()
	_mat_rust.albedo_color = Color(0.30, 0.21, 0.17, 1.0)
	_mat_rust.roughness = 0.85
	_mat_rust.metallic = 0.35

	_mat_wood = StandardMaterial3D.new()
	_mat_wood.albedo_color = Color(0.24, 0.19, 0.14, 1.0)
	_mat_wood.roughness = 0.90

	_mat_cable = StandardMaterial3D.new()
	_mat_cable.albedo_color = Color(0.08, 0.08, 0.09, 1.0)
	_mat_cable.roughness = 0.7


func _on_world_generated() -> void:
	for c in get_children():
		remove_child(c)
		c.queue_free()

	var p := planet as PlanetScript
	if p == null:
		return

	var anchors: Array[Vector3] = p.get_landmark_anchors()
	var rng := RandomNumberGenerator.new()
	rng.seed = p.world_seed + 5555

	# 1. Размещаем ориентиры на опорных точках (кроме самой стартовой точки игрока)
	for i in range(1, anchors.size()):
		var dir := anchors[i]
		var r := p._sample_radius(dir)
		if r >= p.water_radius - 1.5:
			continue
		var pos := dir * r
		var basis := _basis_for_dir(dir, rng.randf_range(0.0, TAU))

		if i % 3 == 1:
			_spawn_watchtower(pos, basis, rng.randf_range(22.0, 32.0))
		elif i % 3 == 2:
			_spawn_concrete_outpost(pos, basis)
		else:
			_spawn_monument_arch(pos, basis, rng.randf_range(20.0, 28.0))

	# 2. Линия ЛЭП вдоль первых нескольких маршрутов дорог
	_spawn_power_lines(p)


func _basis_for_dir(dir: Vector3, yaw: float) -> Basis:
	var up := -dir
	var fwd := Vector3.FORWARD if absf(up.dot(Vector3.FORWARD)) < 0.9 else Vector3.RIGHT
	var b := Basis()
	b.y = up
	b.x = fwd.cross(up).normalized()
	b.z = up.cross(b.x).normalized()
	return b.orthonormalized().rotated(up, yaw)


func _add_box_part(parent: Node3D, pos: Vector3, size: Vector3, mat: Material, with_col: bool = true) -> void:
	var mesh := BoxMesh.new()
	mesh.size = size
	var mi := MeshInstance3D.new()
	mi.mesh = mesh
	mi.material_override = mat
	mi.position = pos
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
	parent.add_child(mi)

	if with_col:
		var body := StaticBody3D.new()
		body.collision_layer = 1
		body.collision_mask = 0
		var shape := CollisionShape3D.new()
		var box := BoxShape3D.new()
		box.size = size
		shape.shape = box
		body.position = pos
		body.add_child(shape)
		parent.add_child(body)


func _spawn_watchtower(pos: Vector3, basis: Basis, height: float) -> void:
	var root := Node3D.new()
	root.name = "Watchtower"
	root.transform = Transform3D(basis, pos)
	add_child(root)

	# Глубокий бетонный цоколь, уходящий на 4м в грунт (компенсирует кривизну сферы)
	_add_box_part(root, Vector3(0.0, -2.0, 0.0), Vector3(5.6, 4.6, 5.6), _mat_concrete)

	# 4 стальные опоры вышки
	var half := 1.7
	for sx in [-half, half]:
		for sz in [-half, half]:
			_add_box_part(root, Vector3(sx, height * 0.5, sz), Vector3(0.45, height, 0.45), _mat_rust)

	# Промежуточные площадки/перекладины
	var levels := int(height / 7.0)
	for l_i in range(1, levels):
		var y := float(l_i) * 7.0
		_add_box_part(root, Vector3(0.0, y, half), Vector3(half * 2.1, 0.28, 0.25), _mat_rust, false)
		_add_box_part(root, Vector3(0.0, y, -half), Vector3(half * 2.1, 0.28, 0.25), _mat_rust, false)
		_add_box_part(root, Vector3(half, y, 0.0), Vector3(0.25, 0.28, half * 2.1), _mat_rust, false)
		_add_box_part(root, Vector3(-half, y, 0.0), Vector3(0.25, 0.28, half * 2.1), _mat_rust, false)

	# Верхняя будка / площадка наблюдения
	_add_box_part(root, Vector3(0.0, height, 0.0), Vector3(4.8, 0.5, 4.8), _mat_concrete)
	_add_box_part(root, Vector3(0.0, height + 2.8, 0.0), Vector3(4.6, 0.4, 4.6), _mat_rust)
	for sx in [-2.0, 2.0]:
		for sz in [-2.0, 2.0]:
			_add_box_part(root, Vector3(sx, height + 1.4, sz), Vector3(0.3, 2.6, 0.3), _mat_rust)
	# Антенна
	_add_box_part(root, Vector3(0.0, height + 6.5, 0.0), Vector3(0.18, 7.0, 0.18), _mat_rust, false)


func _spawn_concrete_outpost(pos: Vector3, basis: Basis) -> void:
	var root := Node3D.new()
	root.name = "ConcreteOutpost"
	root.transform = Transform3D(basis, pos)
	add_child(root)

	# Глубокий фундамент (-4.5м) под кривизну сферы
	_add_box_part(root, Vector3(0.0, -2.25, 0.0), Vector3(9.2, 5.0, 9.2), _mat_concrete)
	# Стены (с проёмом спереди)
	_add_box_part(root, Vector3(-4.0, 2.0, 0.0), Vector3(0.6, 3.8, 8.2), _mat_concrete)
	_add_box_part(root, Vector3(4.0, 2.0, 0.0), Vector3(0.6, 3.8, 8.2), _mat_concrete)
	_add_box_part(root, Vector3(0.0, 2.0, -4.0), Vector3(8.2, 3.8, 0.6), _mat_concrete)
	_add_box_part(root, Vector3(-2.6, 2.0, 4.0), Vector3(3.0, 3.8, 0.6), _mat_concrete)
	_add_box_part(root, Vector3(2.6, 2.0, 4.0), Vector3(3.0, 3.8, 0.6), _mat_concrete)
	# Перекрытие крыши
	_add_box_part(root, Vector3(0.0, 4.1, 0.0), Vector3(9.0, 0.5, 9.0), _mat_concrete)


func _spawn_monument_arch(pos: Vector3, basis: Basis, arch_radius: float) -> void:
	var root := Node3D.new()
	root.name = "MonumentArch"
	root.transform = Transform3D(basis, pos)
	add_child(root)

	var segs := 18
	var thickness := 3.6
	var chord := (TAU * arch_radius) / float(segs) * 1.12
	for i in segs:
		var ang := float(i) / float(segs) * TAU
		var local_p := Vector3(cos(ang) * arch_radius, sin(ang) * arch_radius + arch_radius * 0.45, 0.0)
		var mesh := BoxMesh.new()
		mesh.size = Vector3(thickness, chord, thickness * 1.4)
		var mi := MeshInstance3D.new()
		mi.mesh = mesh
		mi.material_override = _mat_concrete
		mi.position = local_p
		mi.rotation = Vector3(0.0, 0.0, ang)
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
		root.add_child(mi)


func _spawn_power_lines(p: PlanetScript) -> void:
	var segs: Array[Array] = p._road_segments
	if segs.is_empty():
		return

	var prev_top_l := Vector3.ZERO
	var prev_top_r := Vector3.ZERO
	var has_prev := false
	var step_accum := 0.0
	var pole_spacing := 0.095 # ~47м на сфере R=500

	for i in mini(segs.size(), 180):
		var a: Vector3 = segs[i][0]
		var b: Vector3 = segs[i][1]
		var seg_len := a.distance_to(b)
		if seg_len > 0.12:
			has_prev = false
			continue
		step_accum += seg_len
		if step_accum < pole_spacing:
			continue
		step_accum = 0.0

		var dir := b
		var r := p._sample_radius(dir)
		if r >= p.water_radius - 1.2:
			has_prev = false
			continue

		var pos := dir * r
		var fwd := (b - a).normalized()
		var up := -dir
		var right := fwd.cross(up).normalized()
		var basis := Basis(right, up, right.cross(up).normalized()).orthonormalized()

		# Сдвигаем опору чуть на обочину дороги (4.5м)
		var pole_pos := pos + right * 4.5
		var pole_dir := pole_pos.normalized()
		var pole_r := p._sample_radius(pole_dir)
		if pole_r >= p.water_radius - 1.0:
			has_prev = false
			continue
		pole_pos = pole_dir * pole_r

		var pole := Node3D.new()
		pole.transform = Transform3D(basis, pole_pos)
		add_child(pole)

		var pole_h := 11.5
		_add_box_part(pole, Vector3(0.0, pole_h * 0.5 - 1.5, 0.0), Vector3(0.32, pole_h + 3.0, 0.32), _mat_wood)
		_add_box_part(pole, Vector3(0.0, pole_h - 0.8, 0.0), Vector3(3.0, 0.22, 0.22), _mat_wood, false)

		var top_l := pole_pos + up * (pole_h - 0.7) - right * 1.3
		var top_r := pole_pos + up * (pole_h - 0.7) + right * 1.3

		if has_prev and prev_top_l.distance_to(top_l) < 85.0:
			_add_cable_span(prev_top_l, top_l, -pole_dir)
			_add_cable_span(prev_top_r, top_r, -pole_dir)

		prev_top_l = top_l
		prev_top_r = top_r
		has_prev = true


func _add_cable_span(p0: Vector3, p1: Vector3, up_dir: Vector3) -> void:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_LINES)
	var subs := 6
	for s in subs:
		var t0 := float(s) / float(subs)
		var t1 := float(s + 1) / float(subs)
		var sag0 := sin(t0 * PI) * 1.4
		var sag1 := sin(t1 * PI) * 1.4
		st.add_vertex(p0.lerp(p1, t0) - up_dir * sag0)
		st.add_vertex(p0.lerp(p1, t1) - up_dir * sag1)
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	mi.material_override = _mat_cable
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(mi)
