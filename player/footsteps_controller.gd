class_name FootstepsController
extends Node3D

## Управляет частицами и звуками шагов/приземления на разных поверхностях.

const SurfaceSys := preload("res://systems/surface_system.gd")

@export var step_distance: float = 1.5
@export var sprint_step_distance: float = 1.15
@export var particle_count_step: int = 8
@export var particle_count_land: int = 14
@export var pool_size: int = 6

@export_group("Audio")
@export var surface_sounds: Dictionary = {}
@export var fallback_step_sound: AudioStream
@export var land_sound: AudioStream
@export var volume_db: float = 0.0

var _pool: Array[CPUParticles3D] = []
var _pool_idx: int = 0
var _audio: AudioStreamPlayer
var _dist_accum: float = 0.0
var _was_on_floor: bool = true


func _ready() -> void:
	_setup_particle_pool()
	_setup_audio()
	_load_default_sounds()


func _load_default_sounds() -> void:
	var defaults := {
		SurfaceSys.SurfaceType.GRASS: "res://assets/audio/footsteps/step_grass.wav",
		SurfaceSys.SurfaceType.MUD: "res://assets/audio/footsteps/step_mud.wav",
		SurfaceSys.SurfaceType.STONE: "res://assets/audio/footsteps/step_stone.wav",
		SurfaceSys.SurfaceType.SNOW: "res://assets/audio/footsteps/step_snow.wav",
		SurfaceSys.SurfaceType.SWAMP: "res://assets/audio/footsteps/step_swamp.wav",
		SurfaceSys.SurfaceType.WATER: "res://assets/audio/footsteps/step_water.wav",
		SurfaceSys.SurfaceType.WOOD: "res://assets/audio/footsteps/step_wood.wav",
	}
	for k in defaults.keys():
		if not surface_sounds.has(k) and ResourceLoader.exists(defaults[k]):
			surface_sounds[k] = load(defaults[k])
	if fallback_step_sound == null and ResourceLoader.exists("res://assets/audio/footsteps/step_grass.wav"):
		fallback_step_sound = load("res://assets/audio/footsteps/step_grass.wav")
	if land_sound == null and ResourceLoader.exists("res://assets/audio/footsteps/land.wav"):
		land_sound = load("res://assets/audio/footsteps/land.wav")


func _setup_particle_pool() -> void:
	var mesh := BoxMesh.new()
	mesh.size = Vector3(0.14, 0.14, 0.14)
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mesh.material = mat

	for i in pool_size:
		var p := CPUParticles3D.new()
		p.name = "FootstepBurst_%d" % i
		p.top_level = true
		p.emitting = false
		p.one_shot = true
		p.explosiveness = 1.0
		p.amount = particle_count_land
		p.lifetime = 0.55
		p.mesh = mesh
		p.direction = Vector3.UP
		p.spread = 65.0
		p.initial_velocity_min = 2.0
		p.initial_velocity_max = 4.2
		p.gravity = Vector3.ZERO
		p.damping_min = 4.0
		p.damping_max = 6.0
		p.scale_amount_min = 0.7
		p.scale_amount_max = 1.3
		p.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		add_child(p)
		_pool.append(p)


func _setup_audio() -> void:
	_audio = AudioStreamPlayer.new()
	_audio.name = "FootstepAudio"
	_audio.volume_db = volume_db
	add_child(_audio)


func update_footsteps(
	delta: float,
	foot_pos: Vector3,
	up: Vector3,
	horiz_speed: float,
	on_floor: bool,
	in_water: bool,
	is_sprinting: bool,
	surface: int
) -> void:
	if on_floor and not _was_on_floor:
		_emit_burst(foot_pos, up, surface, particle_count_land, 1.3)
		_play_step_sound(surface, true)
		_dist_accum = 0.0
	_was_on_floor = on_floor

	if not on_floor and not in_water:
		return

	if horiz_speed < 0.4:
		_dist_accum = 0.0
		return

	_dist_accum += horiz_speed * delta
	var threshold := sprint_step_distance if is_sprinting else step_distance
	if _dist_accum >= threshold:
		_dist_accum = 0.0
		_emit_burst(foot_pos, up, surface, particle_count_step, 1.0)
		_play_step_sound(surface, false)


func _emit_burst(foot_pos: Vector3, up: Vector3, surface: int, count: int, speed_scale: float) -> void:
	if _pool.is_empty():
		return

	var p := _pool[_pool_idx]
	_pool_idx = (_pool_idx + 1) % _pool.size()

	var fwd := Vector3.FORWARD
	if absf(up.dot(fwd)) > 0.99:
		fwd = Vector3.RIGHT
	var basis := Basis()
	basis.y = up
	basis.x = fwd.cross(up).normalized()
	basis.z = up.cross(basis.x).normalized()
	basis = basis.orthonormalized()

	p.global_transform = Transform3D(basis, foot_pos + up * 0.15)
	p.amount = count
	p.color = SurfaceSys.get_particle_color(surface)
	p.initial_velocity_min = 2.0 * speed_scale
	p.initial_velocity_max = 4.2 * speed_scale
	p.restart()
	p.emitting = true


func _play_step_sound(surface: int, is_landing: bool) -> void:
	if _audio == null:
		return

	var stream: AudioStream = null
	if is_landing and land_sound != null:
		stream = land_sound
	elif surface_sounds.has(surface):
		var entry: Variant = surface_sounds[surface]
		if entry is AudioStream:
			stream = entry
		elif entry is Array and not (entry as Array).is_empty():
			var arr := entry as Array
			stream = arr[randi() % arr.size()] as AudioStream
	elif fallback_step_sound != null:
		stream = fallback_step_sound

	if stream != null:
		_audio.stream = stream
		_audio.pitch_scale = randf_range(0.88, 1.12)
		_audio.play()
