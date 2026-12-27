@tool
extends Resource
class_name SWEnvironmentCollisionPart

## One reusable collision shape and its local transform inside a species.
## The placement transform is applied later by the collision manager.

@export var shape: Shape3D
@export var local_transform: Transform3D = Transform3D.IDENTITY
## When true, the future collision builder applies the placement scale to this part.
## When false, it uses only the placement orientation and position.
@export var inherits_instance_scale: bool = true
