class_name Player extends GravityCharacter

@export var character_sheet: CharacterSheet

func _ready() -> void:
	if character_sheet == null:
		character_sheet = get_node_or_null("CharacterSheet")
