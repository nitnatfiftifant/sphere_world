# SphereWorld — RPG-система (каркас)

> Статус: **черновик v0.1** (26.12.2026)  
> Автор: Grok  
> Цель: зафиксировать решения по статам, прогрессии, инвентарю и заложить расширяемость под автоматонов / магию оружия без реализации всего сразу.

Иерархия источников: решение разработчика > этот документ после утверждения > код.

---

## 1. Принятые решения (на сейчас)

| Тема | Решение |
|------|---------|
| Стартовая раса | **Человек** |
| Прокачка | Как в *Dread Delusion*: коллектабл даёт **очко прокачки**, XP за убийства нет |
| Магия | Отложена |
| HUD | Только **debug в консоль** (Tab) |
| Инвентарь UI | Нет. Данные + debug-вывод |
| Бой | Базовый King's Field-заряд уже есть. Углубление / «магия оружия» (Lunacid) — позже |
| Автоматоны | Архитектурно зарезервированы, в прототипе не реализуются |

---

## 2. Философия

- Медленный весёлый бой, исследование, чтение мира.
- Прокачка через находки в мире, а не гринд.
- Мало атрибутов, понятные эффекты.
- Resource-данные, runtime-состояние отдельно.
- Раса влияет на стартовые значения и *будущие* правила (тени, модули и т.д.), но не ломает общий CharacterSheet.

---

## 3. Атрибуты (5)

| ID | Имя | На что влияет (сейчас / позже) |
|----|-----|--------------------------------|
| `strength` | Сила | Урон ближнего, перенос веса |
| `agility` | Ловкость | Скорость атаки / восстановления, часть мобильности |
| `endurance` | Выносливость | Макс. HP, макс. стамина, сопротивление |
| `perception` | Восприятие | (позже) обнаружение, прицеливание, диалоги |
| `will` | Воля | (позже) магия, сопротивление магии, «душа» |

Стартовые значения для человека: все по **5**.  
Диапазон: 1–20 (потолок можно поднять позже).

Производные (упрощённо):

```text
max_hp      = 50 + endurance * 10
max_stamina = 50 + endurance * 8
carry_weight = 20 + strength * 4
```

Точные формулы можно подкрутить после плейтеста.

---

## 4. Прогрессия (Dread Delusion-стиль)

1. В мире лежат **Collectible** (осколки, реликвии, «фрагменты души» — название уточним).
2. Подбор → `skill_points += 1` (или значение из ресурса).
3. Игрок тратит очки на:
   - повышение атрибута (+1),
   - (позже) узел древа навыков.
4. Нет автоматического level-up от убийств.

Collectible — обычный `ItemData` с флагом `grants_skill_points: int`.

---

## 5. Vitals

| Поле | Описание |
|------|----------|
| `hp` / `max_hp` | Здоровье |
| `stamina` / `max_stamina` | Спринт, прыжок, атаки |
| `skill_points` | Непотраченные очки прокачки |

Реген стамины — позже (сейчас можно не трогать или простой regen в `_physics_process`).  
Смерть / respawn — позже.

---

## 6. Инвентарь

- Список стаков: `{ item_id или ItemData, quantity }`.
- Лимит по весу (`carry_weight`).
- Пока без сетки и без UI.
- Tab → print в Output:
  - HP / Stamina
  - Атрибуты
  - Skill points
  - Список предметов

Экипировка (оружие в руке) пока может оставаться как сейчас (нода на сцене). Связь «предмет в инвентаре ↔ WeaponData» — следующий шаг.

---

## 7. Структура данных (Resource)

```
resources/character/
  race_data.gd          # RaceData
  # позже: skill_node.gd и т.д.

resources/items/
  item_data.gd          # базовый ItemData
  weapon_data.gd        # уже есть, extends ItemData (рефактор)
  # позже: armor_data, consumable_data, module_data

systems/ или player/
  character_sheet.gd    # runtime: статы, vitals, инвентарь
  inventory.gd          # контейнер предметов
```

### RaceData

```gdscript
@export var race_id: StringName
@export var display_name: String
@export var base_attributes: Dictionary  # "strength": 5, ...
@export var progression_mode: ProgressionMode  # SKILL_TREE / MODULAR
```

Для человека: `SKILL_TREE`.  
Для автоматонов (позже): `MODULAR` (ядро / корпус / конечности / голова).

### ItemData

```gdscript
@export var item_id: StringName
@export var display_name: String
@export_multiline var description: String
@export var icon: Texture2D
@export var weight: float = 0.1
@export var max_stack: int = 1
@export var grants_skill_points: int = 0  # >0 → коллектабл
```

`WeaponData` наследует `ItemData` и сохраняет текущие поля (category, attacks, …).

---

## 8. Runtime: CharacterSheet

Вешается на игрока (или как дочерняя нода / автолоад-сервис на игрока).

Ответственность:
- хранит атрибуты, vitals, inventory;
- пересчитывает `max_hp` / `max_stamina` при изменении endurance;
- `add_item` / `remove_item`;
- `spend_skill_point_on_attribute(attr_name)`;
- `apply_collectible(item)`;
- `debug_dump()` → строки в консоль.

Не знает про камеру, гравитацию и анимации оружия.

---

## 9. Debug (Tab)

При нажатии Tab (или отдельного action `debug_character`):

```
=== Character ===
Race: Human
HP: 72/100  Stamina: 40/90  SP: 2
STR 5  AGI 5  END 5  PER 5  WIL 5
--- Inventory (3) weight 4.2/40 ---
  [x1] Старый меч (weapon)
  [x2] Осколок ядра (collectible, +1 SP each when used/picked)
  ...
```

Без паузы игры и без GUI.

---

## 10. Связь с текущим кодом

| Существует | Действие |
|------------|----------|
| `WeaponData` / `AttackData` / `Skill` | Оставить; `WeaponData` наследовать от `ItemData` |
| `WeaponMelee` | Позже читать `cost_attack` из стамины CharacterSheet |
| `character_controller.gd` | Не раздувать; только держать ссылку на CharacterSheet и вызывать debug |
| Папки `resources/items`, `resources/skills` | Использовать как есть |

---

## 11. Что сознательно не делаем сейчас

- UI инвентаря / HUD
- Магия и MP
- Древо навыков (только атрибуты + очки)
- Модули автоматонов
- Смерть, сохранения, квесты
- Броня и резисты
- Магия оружия (Lunacid) — отдельное обсуждение после плейтеста базового боя

---

## 12. Порядок внедрения

1. Resource-классы: `ItemData`, `RaceData`, рефактор `WeaponData`.
2. `Inventory` + `CharacterSheet`.
3. Стартовый человек + пустой/тестовый инвентарь на игроке.
4. Debug Tab → dump.
5. Тестовый collectible (подбор → +SP).
6. (Опционально) трата SP на атрибут через консольную команду / debug-клавишу.
7. Позже: стамина на атаки, экипировка из инвентаря, магия оружия.

---

## 13. Открытые вопросы

- Название коллектаблсов в лоре (осколки ядра? фрагменты души? реликвии эпох?).
- Нужен ли отдельный InputMap-action `debug_character` или достаточно Tab.
- Трата SP в прототипе: только через код/debug или сразу простой hotkey (1–5 на атрибуты).

---

*Документ обновляется вместе с кодом. Принятые изменения помечать датой.*
