# SphereWorld Environment Objects — Stage 4.4

## Что исправлено

Предыдущий менеджер уже читал фактический масштаб экземпляров из placement database, но сами профили стволов были заданы вручную как `radius = 0.18 m`, `height = 4 m`. У моделей деревьев эти размеры не соответствуют геометрии ствола.

Новый EditorScript пересобирает профили для всех species с `TRUNK_CAPSULE` по центральным вершинам `shadow_mesh` каждой модели. У текущих 36 деревьев центральная группа отделена от широких геометрических карточек кроны. Поэтому радиус и высота вычисляются индивидуально, а не назначаются одним значением всем моделям.

Радиус получает небольшой запас 3%. Полная высота капсулы увеличивается на два радиуса, чтобы она сохраняла полное сечение на обоих концах ствола. Положение центра капсулы берётся из фактического диапазона Y центральных вершин. Масштаб экземпляра остаётся включённым и затем применяется Runtime Collision Manager.

## Установка

1. Объединить `environment` из архива с папкой `environment` проекта. `environment/data` из архива отсутствует, поэтому пользовательские данные не заменяются.
2. В Godot открыть любой проектный файл/сцену и запустить `environment/editor/rebuild_tree_collision_profiles.gd` через **File → Run**.
3. Проверить Output: должен быть список обновлённых `Tree01`…`Tree36` с индивидуальными радиусами и высотами. Скрипт создаёт резервную копию `environment/data/species_library_before_tree_collision_rebuild.tres` перед первой записью.
4. Если скрипт сообщает об ошибках анализа, он не сохраняет библиотеку. В таком случае прислать Output, не запускать preview.
5. Генератор preview принудительно перечитывает `species_library.tres` и назначает свежую библиотеку в `placement_database` в памяти, не сохраняя и не меняя базу размещений.
6. После успешного пересчёта запустить `environment/editor/create_collision_preview.gd` через **File → Run**.
7. Открыть `environment/tests/environment_collision_preview.tscn`, запустить F6 и включить **Debug → Visible Collision Shapes**.

## Что изменяется

- `environment/data/species_library.tres` — индивидуальные профили капсул деревьев.
- Создаётся backup исходной species library.
- Пересоздаётся отдельная `environment/tests/environment_collision_preview.tscn`.

## Что не изменяется

- `level/level.tscn`.
- `environment/data/placement_database.tres`.
- `environment/data/spatial_index.tres`.
- `environment/data/region_mesh_library.res` и данные рендера.
- Исходные меши и текстуры.

Это исправление профилей, основанное на геометрии ресурсов. Оно ещё требует проверки в Godot runtime; архив не содержит утверждения, что физическое поведение уже проверено.
