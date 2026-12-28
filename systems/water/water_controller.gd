extends Node

## Deprecated compatibility stub.
## Automatic camera-volume detection and underwater post-processing are disabled.
## The water ShaderMaterial is assigned directly to the authored water MeshInstance3D.

func _ready() -> void:
	set_process(false)
	set_physics_process(false)
