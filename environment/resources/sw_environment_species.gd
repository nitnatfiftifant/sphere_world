@tool
extends Resource
class_name SWEnvironmentSpecies

## Data definition for one static environment species/model.
## Names are identifiers only; behaviour is selected by these exported fields.

enum Category {
	VEGETATION,
	ROCK,
	PROP,
	STRUCTURE,
	OTHER,
}

enum VisibilityImportance {
	ORDINARY,
	LANDMARK,
	FAR_FIELD,
	EMISSIVE_FIELD,
}

enum ShadowPolicy {
	NEVER,
	NEAR_ONLY,
	ALL_LODS,
	FAR_PROXY,
}

enum CollisionProfile {
	NONE,
	TRUNK_CAPSULE,
	PRIMITIVE,
	COMPOUND,
	CONVEX,
	CUSTOM,
	CLIMBABLE,
}

@export_category("Identity")
@export var species_id: int = 0
@export var key: StringName = &""
@export var category: Category = Category.VEGETATION

@export_category("Visuals")
@export var near_mesh: Mesh
@export var mid_mesh: Mesh
@export var far_mesh: Mesh
@export var impostor_texture: Texture2D

@export_category("Visibility and shadows")
@export var visibility_importance: VisibilityImportance = VisibilityImportance.ORDINARY
@export var shadow_policy: ShadowPolicy = ShadowPolicy.NEVER
@export var far_emissive_enabled: bool = false
@export var far_emissive_color: Color = Color.WHITE

@export_category("Physics and interaction")
@export var collision_profile: CollisionProfile = CollisionProfile.NONE
@export var collision_parts: Array[SWEnvironmentCollisionPart] = []
@export var interaction_tags: PackedStringArray = PackedStringArray()


func validate_definition() -> PackedStringArray:
	var errors := PackedStringArray()
	if species_id <= 0:
		errors.append("Species '%s' has a non-positive species_id." % String(key))
	if key == &"":
		errors.append("Species with id %d has an empty key." % species_id)
	if near_mesh == null:
		errors.append("Species '%s' has no near_mesh." % String(key))
	if collision_profile == CollisionProfile.NONE and not collision_parts.is_empty():
		errors.append("Species '%s' has collision parts but profile NONE." % String(key))
	if collision_profile != CollisionProfile.NONE and collision_parts.is_empty():
		errors.append("Species '%s' has a collision profile but no collision parts." % String(key))
	for part_index in collision_parts.size():
		var part := collision_parts[part_index]
		if part == null or part.shape == null:
			errors.append("Species '%s' has an invalid collision part at index %d." % [String(key), part_index])
	return errors
