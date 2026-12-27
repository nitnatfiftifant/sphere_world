# SphereWorld Environment Objects — Stage 4.2

Исправление масштаба коллизий в Stage 4.1.

## Почему масштаб не совпадал

В текущей `species_library.tres` деревья используют `TRUNK_CAPSULE`, но миграция Stage 1 установила для их `SWEnvironmentCollisionPart.inherits_instance_scale = false`. При этом видимые экземпляры MultiMesh хранят масштаб около 3x. В результате физическая капсула оставалась 4 м высотой и радиусом 0.18 м, тогда как модель визуально масштабировалась примерно втрое.

Кусты имели обратную проблему: их BoxShape масштабировались правильно, но затем Stage 4.1 уменьшал их до `max_shape_extent = 8m`. Это искажало пропорции коллизии относительно модели.

## Установка

Скопируй папку `environment` из архива в проект с объединением папок. Не заменяй `environment/data`.

### 1. Исправить данные видов (один раз)

Открой `environment/editor/fix_collision_instance_scale.gd` и нажми **File → Run**.

Скрипт изменяет только `environment/data/species_library.tres`: для частей профиля `TRUNK_CAPSULE` включает `inherits_instance_scale`. Это исправляет сохранённые ресурсы видов, а не только поведение менеджера во время запуска. Определения кустов не изменяются.

Ожидаемая строка:

`[SW Environment] Collision instance-scale repair completed.`

### 2. Пересоздать preview

Открой `environment/editor/create_collision_preview.gd` и снова нажми **File → Run**. Затем открой `environment/tests/environment_collision_preview.tscn` и запусти F6.

## Что изменено в менеджере

- Масштаб placement basis извлекается длиной каждой оси basis и применяется к Shape3D, а не к StaticBody3D.
- Деревянные капсулы наследуют визуальный масштаб через обновлённые данные species library.
- Убрано автоматическое уменьшение больших кустов.
- Защитный предел увеличен до 64 м. Формы больше этого размера отклоняются, но не деформируются молча.
- В логе активации печатается instance scale для проверки.

## Проверка

Включи **Debug → Visible Collision Shapes**. Деревья должны иметь капсулу с втрое большими размерами относительно старой версии. Капсула намеренно описывает ствол, а не кроны/ветви. Кустовые BoxShape должны больше не ужиматься до 8 м.

`level/level.tscn`, `placement_database.tres`, `spatial_index.tres` и ресурсы Stage 3 не меняются.

Runtime-проверка должна быть выполнена в Godot; пакет сам по себе её не заменяет.
