class_name Player extends CharacterController

@export var character_sheet: CharacterSheet

func _ready() -> void:
	super()
	if character_sheet == null:
		character_sheet = get_node_or_null("CharacterSheet")
