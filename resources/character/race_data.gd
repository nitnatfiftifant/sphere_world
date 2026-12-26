class_name RaceData
extends Resource

## Описание расы: стартовые атрибуты и режим прогрессии.

enum ProgressionMode {
	SKILL_TREE, ## Люди, гномы, орки, дети ночи, зверолюди, феи
	MODULAR,    ## Автоматоны (и частично големы) — ядро/корпус/конечности/голова
}

@export var race_id: StringName = &"human"
@export var display_name: String = "Человек"
@export var progression_mode: ProgressionMode = ProgressionMode.SKILL_TREE

## Ключи: strength, agility, endurance, perception, will
@export var base_attributes: Dictionary = {
	"strength": 5,
	"agility": 5,
	"endurance": 5,
	"perception": 5,
	"will": 5,
}
