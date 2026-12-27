# SphereWorld Water 0.2.3 — определение погружения камеры

## Назначение

Предыдущий этап успешно определил пересечение капсулы Player с WaterBody через `Area3D.body_entered/body_exited`.

Эта версия добавляет отдельное состояние `is_camera_underwater`. Оно становится `true`, только когда точка камеры находится внутри одной из WaterArea.

Плавание, плавучесть, drag, изменение гравитации и экранный underwater-эффект не включаются.

## Файлы для замены

Скопировать с сохранением путей:

- `code/character_controller.gd` → `res://code/character_controller.gd`
- `systems/water/water_body_runtime.gd` → `res://systems/water/water_body_runtime.gd`

В runtime WaterArea теперь использует отдельный Collision Layer 20. Его Collision Mask остаётся равным `1`, чтобы продолжать отслеживать Player на первом слое. `monitorable` включён для запросов к Area3D.

Player использует `PhysicsDirectSpaceState3D.intersect_point()` с `collide_with_areas = true`, `collide_with_bodies = false` и маской 20. Запрос создаётся один раз и переиспользуется.

## Проверка

1. Запустить `level/level.tscn`.
2. Подойти к воде так, чтобы капсула Player уже пересекала объём, но камера оставалась снаружи.
3. Проверить, что есть `[Player] Entered water.`, но нет `[Player] Camera entered water.`
4. Опустить камеру внутрь объёма. Должно появиться `[Player] Camera entered water.`
5. Поднять камеру над водой, оставаясь частично внутри объёма. Должно появиться `[Player] Camera exited water.`
6. Полностью выйти из объёма. Должно появиться `[Player] Exited water.`

Если вода слишком мелкая и камера не может оказаться внутри независимо от капсулы, тестировать на увеличенном/временно перемещённом тестовом объёме.

## Ограничения

- Детектируется точка камеры, а не процент погружения тела.
- Запрос выполняется на физическом тике; состояние имеет обычную точность физического шага.
- WaterArea Collision Layer 20 должен оставаться согласованным между runtime и контроллером.
- Godot 4.8 runtime в среде сборки недоступен. Требуется проверка в проекте.
