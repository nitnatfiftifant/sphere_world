extends Node3D


const WATER_BODY_RUNTIME_SCENE: PackedScene = preload("res://systems/water/water_body_runtime.tscn")
const LEGACY_WATER_NODE_NAME: StringName = &"SW Water Authoring"


func _ready() -> void:
	_install_water_runtime()


func _install_water_runtime() -> void:
	var legacy_water := get_node_or_null(NodePath(String(LEGACY_WATER_NODE_NAME))) as Node3D
	if legacy_water == null:
		push_warning("[Level] Water GLB instance '%s' was not found. Water runtime was not installed." % LEGACY_WATER_NODE_NAME)
		return

	var parent := legacy_water.get_parent()
	if parent == null:
		push_error("[Level] Water GLB instance has no parent. Cannot install WaterBody runtime.")
		return

	var runtime_instance := WATER_BODY_RUNTIME_SCENE.instantiate() as Node3D
	if runtime_instance == null:
		push_error("[Level] Could not instantiate systems/water/water_body_runtime.tscn.")
		return

	var previous_name := legacy_water.name
	var previous_index := legacy_water.get_index()
	var previous_transform := legacy_water.transform

	parent.remove_child(legacy_water)
	parent.add_child(runtime_instance)
	parent.move_child(runtime_instance, previous_index)
	runtime_instance.name = previous_name
	runtime_instance.transform = previous_transform
	legacy_water.queue_free()

	print("[Level] Installed WaterBody runtime for '%s'." % previous_name)
