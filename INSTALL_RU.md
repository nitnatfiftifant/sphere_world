# SphereWorld Water — исправление подводного эффекта и контроллера

Этот пакет дополняет уже установленный `SphereWorld Water Rework`. Он **не заменяет** рабочую поверхность воды и не содержит повторно `water_body_runtime.gd` или `water_surface.gdshader`.

## Установка

Распаковать содержимое архива в корень Godot-проекта с сохранением путей. Заменяются:

- `systems/water/shaders/underwater_post_process.gdshader`
- `systems/water/materials/underwater_post_process_material.tres`
- `systems/water/water_controller.gd`
- `systems/water/water_controller.tscn`
- `player/player.tscn`

`player/player.tscn` — полный файл из актуального `main` SphereWorld с инстансом `WaterController`. Если локальная сцена Player содержит ещё не отправленные в GitHub изменения, не перезаписывайте её целиком: сохраните свою сцену и перенесите в неё два элемента из файла пакета:

1. External resource `res://systems/water/water_controller.tscn` с уникальным ID ресурса.
2. Дочерний узел `WaterController`, инстанцирующий этот PackedScene.

## Что исправлено

- Подводная цветокоррекция теперь соответствует тёмной бирюзово-зелёной воде: меньше синего/цианового налёта, меньше общей дымки и виньетки.
- Искажение экрана стало мягче и менее заметным.
- Лучи оставлены как слабый стилизованный эффект, без псевдо-привязки к позиции `DirectionalLight3D`.
- В комплект включены `WaterController` script и сцена полноэкранного overlay.
- `Player` явно инстанцирует контроллер.
- Контроллер пишет сообщение `[SWWaterController] Ready...` при успешной инициализации и события входа/выхода камеры из воды.
- Переключение overlay остаётся мгновенным, без fade.

## Проверка в Godot

Запустить `level/level.tscn` и проверить Output:

1. Должно появиться `[SWWaterController] Ready. Camera probe attached...`.
2. При входе камерой в WaterBody должно появиться `[SWWaterController] Camera entered...` и включиться полноэкранный эффект.
3. При выходе должно появиться `[SWWaterController] Camera exited water...` и эффект должен отключиться.

В Remote Scene Tree ожидается:

`Player / WaterController / UnderwaterOverlay / ColorRect`

Камера должна содержать созданный рантаймом узел `CameraWaterProbe`.

Этот контроллер отвечает за обнаружение воды камерой и экранный underwater-эффект. Плавание, плавучесть, сопротивление и движение по воде здесь намеренно не реализованы.

Проверены структура архива, пути ресурсов и соответствие путей текущему `main`. Godot 4.8 runtime в среде подготовки недоступен, поэтому компиляция шейдера и фактическое поведение проверяются после импорта в проект.
