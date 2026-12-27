@tool
extends Resource
class_name SWEnvironmentFarFieldCluster

## One coarse spatial cluster used by future far-field representations.
## A cluster contains complete near-render regions; it never splits one.

@export var cluster_id: int = -1
## Union of source near-region visual bounds.
@export var bounds: AABB = AABB()
## Bounds of placement origins only. Used to constrain cluster extent.
@export var origin_bounds: AABB = AABB()
@export_storage var source_region_ids: PackedInt32Array = PackedInt32Array()
@export_storage var placement_indices: PackedInt32Array = PackedInt32Array()


func get_placement_count() -> int:
	return placement_indices.size()


func get_source_region_count() -> int:
	return source_region_ids.size()
