extends ColorRect

## Temporarily disabled. Water is no longer inferred from a fixed planetary radius.
## Keep the scene node and shader resources for a future geometry-driven water system.

@export var planet: Node3D


func _ready() -> void:
	visible = false
	set_process(false)
	set_physics_process(false)
