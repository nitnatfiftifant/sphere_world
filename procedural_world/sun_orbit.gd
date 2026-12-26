extends Node3D

## Движет солнце по компактной орбите внутри полой сферы,
## чтобы свет падал под углом и создавал длинные тени.

@export var orbit_speed: float = 0.045
@export var tilt_speed: float = 0.012


func _process(delta: float) -> void:
	rotate_y(delta * orbit_speed)
	rotate_z(delta * tilt_speed)
