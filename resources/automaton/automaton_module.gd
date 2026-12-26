class_name AutomatonModule extends Resource

@export var module_name: String = "Новый модуль"
@export var description: String = ""
@export var icon: Texture2D

@export var weight: float = 1.0          # Влияет на stamina и max_hp
@export var armor: float = 0.0           # Добавляется к max_hp или снижает урон
@export var energy_bonus: float = 0.0    # Добавляется к max_stamina

func get_weight() -> float:
	return weight

func get_armor() -> float:
	return armor

func get_energy_bonus() -> float:
	return energy_bonus
