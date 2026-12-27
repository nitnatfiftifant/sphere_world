# SphereWorld Water: исправление обнаружения воды и экранного эффекта

Архив рассчитан на текущую структуру проекта SphereWorld / Godot 4.8.

## Установка

Распаковать содержимое архива в корень проекта с заменой файлов:

- `systems/water/water_body_runtime.tscn`
- `systems/water/water_controller.gd`
- `systems/water/water_controller.tscn`
- `systems/water/materials/underwater_post_process_material.tres`
- `systems/water/shaders/underwater_post_process.gdshader`

Добавить новый файл:

- `systems/water/water_body_runtime_collision.gd`

`player/player.tscn`, `player/player.gd`, `water_body_runtime.gd`, `water_surface.gdshader` и `water_surface_material.tres` не заменяются. Исходный runtime поверхности остаётся базовым классом, а новая collision-реализация подключается через отдельный полный скрипт-наследник.

## Что изменено

1. `water_body_runtime.tscn` использует скрипт-наследник. Существующая генерация и Loop subdivision водной поверхности остаются в исходном `water_body_runtime.gd` без изменений.
2. Выпуклые формы декомпозиции теперь копируются в `Area3D` как новые `CollisionShape3D` с трансформом, пересчитанным из мирового пространства в пространство `WaterArea`. Временный `StaticBody3D` уничтожается и не остаётся отдельной физической коллизией.
3. Для декомпозиции включена нормализация меша; добавлен небольшой порог минимального объёма hull.
4. Камера больше не использует микроскопическую Area3D-сферу. Контроллер делает `intersect_point()` в фактической мировой позиции камеры и проверяет только зарегистрированные WaterBody.
   Проверка не зависит от `area_entered`/`area_exited` сигналов маленького probe-объекта.
5. Состояние погружения тела игрока вычисляется запросом `intersect_shape()` по реальной форме его CollisionShape3D. Сигнальный результат Area3D остаётся резервным вариантом.

Важно: `WaterArea` здесь является trigger-volume для обнаружения воды, а не твёрдой стеной. Текущий этап выставляет `is_in_water` / `is_camera_underwater` и включает экранный эффект; плавание, плавучесть и сопротивление движению пока не реализованы.
6. Оверлей создаётся автоматически, если его нет в сцене, размещается на CanvasLayer 127 и использует более заметную подводную цветокоррекцию.
7. В Inspector у `WaterController` есть `debug_force_underwater`. Включить его временно, чтобы проверить экранный эффект независимо от коллизии. После проверки выключить.

## Что должно появиться в Output

При старте:

`[SWWaterBody] Collision ready: N convex hulls ...`

`[SWWaterBody] Initialized ... N convex volume hull(s) ...`

`[SWWaterController] Ready. Camera=...`

`[SWWaterController] WaterBody runtime(s) detected: 1.`

При погружении камеры:

`[SWWaterController] Camera entered 'WaterArea' ...`

Если нет строки `Collision ready`, значит инициализация WaterBody не дошла до создания физических форм. Если выводит `Convex decomposition produced no StaticBody3D` или `zero usable shapes`, проблема в декомпозиции импортированного GLB. Если hulls созданы, но `Camera entered` не появляется, проверять нужно результат физического point-query и положение камеры относительно объёма.

## Проверка

1. Запустить главную сцену.
2. Убедиться, что в Output есть `Collision ready` с числом hulls больше нуля, а затем `WaterBody runtime(s) detected: 1`.
3. Временно включить `debug_force_underwater` в узле `Player/WaterController`. Экран должен сразу получить подводную цветокоррекцию. Затем выключить.
4. Пройти камерой сквозь поверхность воды. Должны появиться сообщения `Camera entered` и `Camera exited`, а экранный эффект должен включаться/выключаться без задержки сглаживания.
5. Проверить вход персонажа в объём: `CharacterController.is_in_water` должен меняться при пересечении воды капсулой персонажа.

## Ограничение проверки

Файлы сверены со структурой текущего `main` и API Godot 4.8. В этой среде нет установленного исполняемого Godot, поэтому запуск сцены, компиляция шейдеров и физическое runtime-тестирование здесь не выполнялись. Это не следует считать подтверждением работы на вашей сцене до проверки Output и поведения в редакторе.
