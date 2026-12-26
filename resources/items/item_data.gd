class_name ItemData
extends Resource

## Базовый ресурс предмета. Оружие, коллектаблы и расходники наследуют или используют его напрямую.

@export var item_id: StringName = &""
@export var display_name: String = ""
@export_multiline var description: String = ""
@export var icon: Texture2D
@export var weight: float = 0.1
@export var max_stack: int = 1

## Если > 0, подбор (или использование) даёт очки прокачки — стиль Dread Delusion.
@export var grants_skill_points: int = 0

func is_collectible() -> bool:
	return grants_skill_points > 0
