@tool
extends Node3D

const WATER_CONTROLLER_SCENE: PackedScene = preload("res://systems/water/water_controller.tscn")
const TREE_COLLISION_MANAGER_SCRIPT: Script = preload("res://environment/runtime/sw_tree_collision_manager.gd")

var _unshaded_material_cache: Dictionary = {}
var _unshaded_mesh_cache: Dictionary = {}


func _enter_tree() -> void:
	# Disable the legacy fixed-size / worker-thread collision pool before
	# MeshesTrees._ready() runs. The replacement reads the current MMI buffers.
	if Engine.is_editor_hint():
		return
	var scatter := get_node_or_null("Level/Bioms/MeshesTrees")
	if scatter != null and _has_property(scatter, "enable_tree_collisions"):
		scatter.set("enable_tree_collisions", false)


func _ready() -> void:
	_apply_unshaded_tree_materials()
	_print_scatter_configuration()
	if Engine.is_editor_hint():
		return
	_install_water_controller()
	_install_tree_collision_manager()


func _apply_unshaded_tree_materials() -> void:
	var generated := get_node_or_null("Level/Bioms/MeshesTrees/Generated") as Node3D
	if generated == null:
		return

	_unshaded_material_cache.clear()
	_unshaded_mesh_cache.clear()
	var changed_surfaces := 0
	var changed_multimeshes := 0

	for child in generated.get_children():
		if not (child is MultiMeshInstance3D):
			continue
		var mmi := child as MultiMeshInstance3D
		var source_multimesh := mmi.multimesh
		if source_multimesh == null or source_multimesh.mesh == null:
			continue

		var source_mesh := source_multimesh.mesh
		# All current tree and bush sources are ArrayMesh resources. Restrict this
		# path to ArrayMesh so surface_set_material() is statically available and
		# does not accidentally call a MeshInstance3D-only API on the MMI.
		if not (source_mesh is ArrayMesh):
			push_warning("[SW Tree Visuals] Mesh '%s' is not an ArrayMesh; material conversion skipped." % source_mesh.resource_name)
			continue
		var array_mesh := source_mesh as ArrayMesh
		var mesh_key := array_mesh.get_instance_id()
		var unshaded_mesh := _unshaded_mesh_cache.get(mesh_key) as ArrayMesh

		if unshaded_mesh == null:
			var duplicated_mesh := array_mesh.duplicate(true) as ArrayMesh
			if duplicated_mesh == null:
				push_warning("[SW Tree Visuals] Could not duplicate mesh '%s'; leaving its materials unchanged." % source_mesh.resource_name)
				continue

			var mesh_was_changed := false
			for surface_index in source_mesh.get_surface_count():
				var source := source_mesh.surface_get_material(surface_index)
				if not (source is BaseMaterial3D):
					continue

				var source_material := source as BaseMaterial3D
				if source_material.shading_mode == BaseMaterial3D.SHADING_MODE_UNSHADED \
					and source_material.cull_mode == BaseMaterial3D.CULL_DISABLED:
					continue

				var material_key := source_material.get_instance_id()
				var unshaded: StandardMaterial3D
				if _unshaded_material_cache.has(material_key):
					unshaded = _unshaded_material_cache[material_key] as StandardMaterial3D
				else:
					unshaded = _make_unshaded_copy(source_material)
					_unshaded_material_cache[material_key] = unshaded

				duplicated_mesh.surface_set_material(surface_index, unshaded)
				changed_surfaces += 1
				mesh_was_changed = true

			if not mesh_was_changed:
				_unshaded_mesh_cache[mesh_key] = array_mesh
				unshaded_mesh = array_mesh
			else:
				_unshaded_mesh_cache[mesh_key] = duplicated_mesh
				unshaded_mesh = duplicated_mesh

		if unshaded_mesh != source_mesh:
			# MultiMeshInstance3D is a GeometryInstance3D, not a MeshInstance3D.
			# It has no per-surface override API. Give this instance a private
			# MultiMesh resource whose Mesh has the modified surface materials.
			var duplicated_multimesh := source_multimesh.duplicate() as MultiMesh
			if duplicated_multimesh == null:
				push_warning("[SW Tree Visuals] Could not duplicate MultiMesh '%s'." % mmi.name)
				continue
			duplicated_multimesh.mesh = unshaded_mesh
			mmi.multimesh = duplicated_multimesh
			changed_multimeshes += 1

	if changed_surfaces > 0:
		print("[SW Tree Visuals] Applied unshaded, double-sided materials to %d surface(s) across %d MultiMesh instance(s). Source meshes/materials were left unchanged." % [changed_surfaces, changed_multimeshes])


func _make_unshaded_copy(source: BaseMaterial3D) -> StandardMaterial3D:
	var result := StandardMaterial3D.new()
	result.albedo_color = source.albedo_color
	result.albedo_texture = source.albedo_texture
	result.albedo_texture_force_srgb = source.albedo_texture_force_srgb
	result.albedo_texture_msdf = source.albedo_texture_msdf
	result.transparency = source.transparency
	result.alpha_scissor_threshold = source.alpha_scissor_threshold
	result.alpha_antialiasing_mode = source.alpha_antialiasing_mode
	result.alpha_antialiasing_edge = source.alpha_antialiasing_edge
	result.alpha_hash_scale = source.alpha_hash_scale
	result.vertex_color_use_as_albedo = source.vertex_color_use_as_albedo
	result.vertex_color_is_srgb = source.vertex_color_is_srgb
	result.texture_filter = source.texture_filter
	result.uv1_scale = source.uv1_scale
	result.uv1_offset = source.uv1_offset
	result.uv2_scale = source.uv2_scale
	result.uv2_offset = source.uv2_offset
	result.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	result.cull_mode = BaseMaterial3D.CULL_DISABLED
	return result


func _print_scatter_configuration() -> void:
	var scatter := get_node_or_null("Level/Bioms/MeshesTrees")
	var generated := get_node_or_null("Level/Bioms/MeshesTrees/Generated") as Node3D
	if scatter == null or generated == null:
		return
	var allowed_tags: Variant = scatter.get("allowed_scatter_tags")
	var per_mesh_rules: Variant = scatter.get("scatter_tags_by_mesh")
	var total_instances := 0
	var tree_instances := 0
	var bush_instances := 0
	for child in generated.get_children():
		if not (child is MultiMeshInstance3D):
			continue
		var mmi := child as MultiMeshInstance3D
		if mmi.multimesh == null:
			continue
		var count := mmi.multimesh.instance_count
		total_instances += count
		var model_name := _get_mmi_model_name(mmi).to_lower()
		if model_name.begins_with("bush"):
			bush_instances += count
		else:
			tree_instances += count
	print("[SW Scatter Audit] Current Generated MultiMeshes: %d total | %d trees | %d bushes." % [total_instances, tree_instances, bush_instances])
	print("[SW Scatter Audit] Global allowed tags: %s." % str(allowed_tags))
	if per_mesh_rules is Dictionary:
		var rules_dictionary: Dictionary = per_mesh_rules
		if rules_dictionary.is_empty():
			print("[SW Scatter Audit] Per-mesh rules are empty: all 44 species inherit the same global tag list.")

	var database := load("res://environment/data/placement_database.tres")
	if database != null and database.has_method("get_instance_count"):
		var database_count := int(database.call("get_instance_count"))
		if database_count != total_instances:
			push_warning("[SW Scatter Audit] placement_database.tres is stale: %d placements vs %d in current Generated MultiMeshes. Runtime tree colliders will use the current MMI data, not this database." % [database_count, total_instances])


func _get_mmi_model_name(mmi: MultiMeshInstance3D) -> String:
	var model_name := String(mmi.get_meta("scatter_mesh_name", ""))
	if model_name.is_empty() and mmi.multimesh != null and mmi.multimesh.mesh != null:
		model_name = mmi.multimesh.mesh.resource_name
	if model_name.is_empty() and mmi.multimesh != null and mmi.multimesh.mesh != null:
		model_name = mmi.multimesh.mesh.resource_path.get_file().get_basename()
	if model_name.is_empty():
		var pieces := String(mmi.name).split("_")
		model_name = pieces[pieces.size() - 1] if not pieces.is_empty() else String(mmi.name)
	return model_name


func _install_water_controller() -> void:
	if get_node_or_null("WaterController") != null:
		return
	var controller := WATER_CONTROLLER_SCENE.instantiate()
	if controller == null:
		push_error("[Level] Could not instantiate WaterController.")
		return
	controller.name = "WaterController"
	controller.set("water_body_path", NodePath("../SW Water Authoring"))
	controller.set("player_path", NodePath("../Player"))
	controller.set("camera_path", NodePath("../Player/Head/Camera3D"))
	add_child(controller)
	var player := get_node_or_null("Player")
	if player != null:
		player.set("water_controller", controller)


func _install_tree_collision_manager() -> void:
	var scatter := get_node_or_null("Level/Bioms/MeshesTrees") as Node3D
	if scatter == null or scatter.get_node_or_null("TreeCollisionManager") != null:
		return
	var manager := Node3D.new()
	manager.name = "TreeCollisionManager"
	manager.set_script(TREE_COLLISION_MANAGER_SCRIPT)
	scatter.add_child(manager)


func _has_property(object: Object, property_name: String) -> bool:
	for property_info in object.get_property_list():
		if String(property_info.get("name", "")) == property_name:
			return true
	return false
