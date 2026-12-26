class_name CharacterSheet
extends Node

## Runtime-состояние персонажа: раса, атрибуты, vitals, инвентарь.
## Не управляет камерой, гравитацией и анимациями оружия.

signal vitals_changed
signal attributes_changed
signal skill_points_changed

const ATTR_KEYS: Array[String] = [
	"strength", "agility", "endurance", "perception", "will"
]

@export var race: RaceData
@export var debug_action: StringName = &"debug_character"

# --- Модульная система (для Автоматонов и Големов) ---
@export_group("Модули (Automaton/Golem)")
@export var core_module: Resource       # Ссылка на AutomatonCore (наследует ItemData или отдельный Resource)
@export var chassis_module: Resource    # Корпус (влияет на вес, броню, слоты)
@export var right_arm: Resource         # Правая рука (оружие/навык)
@export var left_arm: Resource          # Левая рука (щит/второе оружие/инструмент)
@export var legs_module: Resource       # Ноги (мобильность)
@export var head_module: Resource       # Сенсоры/Голова (восприятие, диалоги)

var attributes: Dictionary = {}
var hp: float = 100.0
var max_hp: float = 100.0
var stamina: float = 90.0
var max_stamina: float = 90.0
var skill_points: int = 0

var inventory: Inventory = Inventory.new()


func _ready() -> void:
	if race == null:
		race = _make_default_human()
	_init_from_race()
	if not InputMap.has_action(debug_action):
		# Tab по умолчанию, если action ещё не заведён в Project Settings
		InputMap.add_action(debug_action)
		var ev := InputEventKey.new()
		ev.physical_keycode = KEY_TAB
		InputMap.action_add_event(debug_action, ev)


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed(debug_action):
		debug_dump()
		get_viewport().set_input_as_handled()


func _make_default_human() -> RaceData:
	var r := RaceData.new()
	r.race_id = &"human"
	r.display_name = "Человек"
	r.progression_mode = RaceData.ProgressionMode.SKILL_TREE
	r.base_attributes = {
		"strength": 5,
		"agility": 5,
		"endurance": 5,
		"perception": 5,
		"will": 5,
	}
	return r


func _init_from_race() -> void:
	attributes.clear()
	for key in ATTR_KEYS:
		attributes[key] = int(race.base_attributes.get(key, 5))
	_recalc_vitals(true)
	inventory.max_weight = _carry_weight()


func _recalc_vitals(fill: bool = false) -> void:
	var endu: int = int(attributes.get("endurance", 5))
	var str: int = int(attributes.get("strength", 5))
	
	# 1. Базовые значения от атрибутов (ваша оригинальная логика)
	max_hp = 50.0 + endu * 10.0
	max_stamina = 50.0 + endu * 8.0
	
	# 2. Модификаторы от модулей (если раса Автоматон/Голем)
	if race.progression_mode == RaceData.ProgressionMode.MODULAR:
		var total_weight = 0.0
		var armor_bonus = 0.0
		var energy_bonus = 0.0
		
		var modules = [core_module, chassis_module, right_arm, left_arm, legs_module, head_module]
		for module in modules:
			if module != null and module.has_method("get_weight"):
				total_weight += module.get_weight()
			if module != null and module.has_method("get_armor"):
				armor_bonus += module.get_armor()
			if module != null and module.has_method("get_energy_bonus"):
				energy_bonus += module.get_energy_bonus()
		
		# Тяжелые модули снижают выносливость, но могут давать броню или энергию
		max_hp += (total_weight * 5.0) + armor_bonus
		max_stamina = maxf(10.0, max_stamina - (total_weight * 3.0)) + energy_bonus

	# 3. Применяем ограничения и восстанавливаем пропорции
	if fill:
		hp = max_hp
		stamina = max_stamina
	else:
		hp = minf(hp, max_hp)
		stamina = minf(stamina, max_stamina)
	
	# Обновляем грузоподъемность (ваша оригинальная логика)
	inventory.max_weight = _carry_weight()
	vitals_changed.emit()


func _carry_weight() -> float:
	return 20.0 + float(attributes.get("strength", 5)) * 4.0


func get_attribute(attr_name: String) -> int:
	return int(attributes.get(attr_name, 0))


func set_attribute(attr_name: String, value: int) -> void:
	if attr_name not in ATTR_KEYS:
		return
	attributes[attr_name] = clampi(value, 1, 20)
	if attr_name == "endurance" or attr_name == "strength":
		_recalc_vitals(false)
	attributes_changed.emit()


## Тратит 1 SP на +1 к атрибуту. Возвращает true при успехе.
func spend_skill_point_on_attribute(attr_name: String) -> bool:
	if skill_points <= 0:
		return false
	if attr_name not in ATTR_KEYS:
		return false
	if get_attribute(attr_name) >= 20:
		return false
	skill_points -= 1
	set_attribute(attr_name, get_attribute(attr_name) + 1)
	skill_points_changed.emit()
	return true


func add_skill_points(amount: int) -> void:
	if amount == 0:
		return
	skill_points = maxi(0, skill_points + amount)
	skill_points_changed.emit()


## Подбор коллектабла: кладёт в инвентарь и сразу даёт SP (можно сменить на «использовать»).
func apply_collectible(item: ItemData, quantity: int = 1) -> bool:
	if item == null or not item.is_collectible():
		return inventory.add_item(item, quantity)
	if not inventory.add_item(item, quantity):
		return false
	add_skill_points(item.grants_skill_points * quantity)
	return true


func take_damage(amount: float) -> void:
	hp = clampf(hp - amount, 0.0, max_hp)
	vitals_changed.emit()


func heal(amount: float) -> void:
	hp = clampf(hp + amount, 0.0, max_hp)
	vitals_changed.emit()


func spend_stamina(amount: float) -> bool:
	if stamina < amount:
		return false
	stamina = maxf(0.0, stamina - amount)
	vitals_changed.emit()
	return true


func restore_stamina(amount: float) -> void:
	stamina = minf(max_stamina, stamina + amount)
	vitals_changed.emit()


func debug_dump() -> void:
	var race_name := race.display_name if race != null else "?"
	print("=== Character ===")
	print("Race: %s" % race_name)
	print("HP: %.0f/%.0f  Stamina: %.0f/%.0f  SP: %d" % [
		hp, max_hp, stamina, max_stamina, skill_points
	])
	print("STR %d  AGI %d  END %d  PER %d  WIL %d" % [
		get_attribute("strength"),
		get_attribute("agility"),
		get_attribute("endurance"),
		get_attribute("perception"),
		get_attribute("will"),
	])
	for line in inventory.debug_lines():
		print(line)
	print("=================")
