# Как вставить каркас в проект

## Файлы → пути

| Артефакт | Куда положить |
|----------|----------------|
| `RPG_SYSTEM.md` | `doc/RPG_SYSTEM.md` |
| `item_data.gd` | `resources/items/item_data.gd` |
| `weapon_data.gd` | `resources/items/weapon_data.gd` (**заменяет** текущий) |
| `race_data.gd` | `resources/character/race_data.gd` (создать папку) |
| `inventory.gd` | `systems/inventory.gd` или `player/inventory.gd` |
| `character_sheet.gd` | `player/character_sheet.gd` или `systems/character_sheet.gd` |

`Skill` / `AttackData` не трогаем.

## Важно про WeaponData

Старый `WeaponData` extends Resource и имеет поля `weapon_name`, `description`, `scene`, `icon`.  
Новый extends `ItemData` и использует `display_name` / `description` / `icon` от родителя + `scene` в группе Weapon.

Если уже есть `.tres` оружия — после замены скрипта открыть их в инспекторе и проставить `item_id` / `display_name` (или временно оставить оба поля через `@export var weapon_name` alias, если нужно).

Минимальный alias при необходимости:

```gdscript
# в weapon_data.gd, временно
@export var weapon_name: String:
	get: return display_name
	set(v): display_name = v
```

## Подключение к игроку

В `player.tscn` добавить дочернюю ноду:

```
Player (CharacterBody3D)
└── CharacterSheet (Node)  ← script: character_sheet.gd
```

В `character_controller.gd` (опционально):

```gdscript
@export var character_sheet: CharacterSheet

func _ready() -> void:
	# ... существующий код ...
	if character_sheet == null:
		character_sheet = get_node_or_null("CharacterSheet")
```

Tab уже обрабатывается внутри `CharacterSheet` (action `debug_character`, fallback KEY_TAB).

## Тест в рантайме

В любом месте после готовности sheet:

```gdscript
var shard := ItemData.new()
shard.item_id = &"core_shard"
shard.display_name = "Осколок ядра"
shard.weight = 0.05
shard.max_stack = 20
shard.grants_skill_points = 1

character_sheet.apply_collectible(shard, 2)
character_sheet.spend_skill_point_on_attribute("endurance")
# Tab → смотреть Output
```

## Debug-клавиши (предложение, не в коде)

Позже можно повесить:
- `1`…`5` — трата SP в STR/AGI/END/PER/WIL при зажатом debug-моде
- Пока достаточно `spend_skill_point_on_attribute` из кода / консоли редактора

## Коммит (предложение)

```
feat: каркас RPG — CharacterSheet, Inventory, ItemData, RaceData
docs: добавить RPG_SYSTEM.md
```
