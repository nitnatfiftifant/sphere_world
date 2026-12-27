# SphereWorld Water 0.3.2 — подключение материалов, contact foam и Camera Water Controller

Этот пакет исправляет не только шейдеры, но и их фактическое подключение к игровой сцене.

## Файлы для замены

Скопировать содержимое архива в корень проекта с сохранением путей:

- `systems/water/water_body_runtime.gd`
- `systems/water/water_controller.gd`
- `systems/water/water_controller.tscn`
- `systems/water/shaders/water_surface.gdshader`
- `systems/water/shaders/underwater_post_process.gdshader`
- `systems/water/materials/water_surface_material.tres`
- `systems/water/materials/underwater_post_process_material.tres`
- `player/player.tscn`
- `code/character_controller.gd`

`systems/water/water_body_runtime.tscn` не меняется.

## Важные исправления

1. `water_body_runtime.gd` теперь явно назначает `water_surface_material.tres` видимому мешу. Раньше материал существовал как файл, но runtime его не использовал.
2. Создана отсутствовавшая сцена `water_controller.tscn` с полноэкранным overlay.
3. `WaterController` теперь действительно инстанцируется внутри `Player` через `player/player.tscn`.
4. Старый point-query из `character_controller.gd` убран, чтобы не было двух конкурирующих датчиков камеры.
5. Камерный датчик — небольшой `Area3D`, дочерний к реальному `Camera3D`. Он проверяет `WaterArea` на Collision Layer 20 и переключает overlay без fade. Обновление ограничено физическим шагом, поэтому максимальная задержка — один physics tick плюс узкий радиус датчика.
6. Для видимой поверхности runtime по умолчанию пересчитывает нормали через `SurfaceTool.generate_normals()`.

## Поверхностный shader

- Реализован процедурный multi-scale noise для нормалей, без простых цветных синусоидальных полос.
- Screen-space refraction использует `hint_screen_texture`.
- `hint_depth_texture` используется для определения разницы глубины между поверхностью воды и непрозрачной геометрией за ней.
- Contact foam формируется по этой разнице глубины. Он должен появляться у берега и в местах пересечения поверхности с видимыми непрозрачными объектами. Это экранная depth-based маска, не физический callback столкновения.
- Fresnel влияет на отражающий оттенок, но не используется как источник foam.
- Шейдер рассчитан на Forward+.

Ограничения contact foam:
- прозрачные объекты не входят в экранную копию/opaque depth buffer;
- эффект зависит от того, что объект виден в depth pass;
- маска экранная и зависит от камеры.

## Underwater shader

- Overlay включается/выключается дискретно через `ColorRect.visible`, без плавного blend.
- Добавлены поглощение красного канала, haze, слабое шумовое искажение и необязательные экранные light shafts.
- Light shafts — стилизованная screen-space аппроксимация по положению самого энергоёмкого видимого `Light3D`. Это не полноценное объёмное освещение и пока не учитывает затенение лучей геометрией.

## Проверка

1. Запусти `level/level.tscn`.
2. В Output должна появиться запись `[SWWaterBody] ... runtime surface material assigned.`
3. В Remote Scene Tree внутри Player должен находиться `WaterController/UnderwaterOverlay/ColorRect`.
4. Войди камерой в воду. Ожидается `[SWWaterController] Camera entered ...`, и overlay должен включиться в тот же physics tick.
5. Выйди обратно — overlay должен выключиться.
6. Посмотри на границу воды с непрозрачным берегом и объектами: у контактов должна появляться светлая foam-маска.

## Что ещё не реализовано

- полноценные planar/SSR reflections и отражение неба;
- настоящие volumetric light shafts;
- физические splash/foam events от прозрачных объектов;
- плавучесть, сопротивление, плавание и течение;
- Terrain Pool Generator.

Godot 4.8 runtime в среде подготовки недоступен. Архив прошёл структурную проверку, но GDScript и spatial shaders нужно импортировать и проверить в твоём Godot. Изменения в GitHub не вносились.
