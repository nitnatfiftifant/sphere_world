class_name WeaponData
extends Resource

## Конфигурация оружия: визуал, тайминги, стоимость и атаки.

enum WeaponCategory {
	SWORD,
	AXE,
	MACE,
	SPEAR,
	DAGGER,
	STAFF,
	SHIELD,
}

@export_group("Info")
@export var weapon_name: String = ""
@export_multiline var description: String = ""
@export var scene: PackedScene
@export var icon: Texture2D

@export_group("Gameplay")
@export var category: WeaponCategory = WeaponCategory.SWORD
@export var attack_cooldown: float = 0.3
@export var charge_speed: float = 0.5
@export var cost_attack: int = 10
@export var can_block: bool = false

@export_group("Attacks")
@export var attack1: Skill
@export var attack2: Skill
