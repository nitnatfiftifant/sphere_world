@tool
extends Resource
class_name SWEnvironmentSpatialRegion

## One adaptive 3D spatial region. Placement indices refer to the authoritative
## SWEnvironmentPlacementDatabase and are not copied into per-object nodes.

@export var region_id: int = -1
@export var bounds: AABB = AABB()
@export_storage var placement_indices: PackedInt32Array = PackedInt32Array()


func get_placement_count() -> int:
	return placement_indices.size()
