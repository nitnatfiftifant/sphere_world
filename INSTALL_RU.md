# SphereWorld Water Rework — первая интеграция

Основа: Renka, Stylized Forest Water Shader for Godot 4, MIT License.
Исходный архив взят из `assets/renka-stylized-forest-water-godot4.zip` репозитория SphereWorld.

## Установка

Скопировать содержимое архива в корень проекта с заменой файлов:

- `systems/water/water_body_runtime.gd`
- `systems/water/shaders/water_surface.gdshader`
- `systems/water/materials/water_surface_material.tres`

Другие файлы не заменять. Текущие `water_controller.gd`, `water_controller.tscn`, `underwater_post_process.gdshader`, `water_body_runtime.tscn` и `level/level.gd` остаются подключёнными как в актуальном main.

## Что изменено

- Шейдер больше не использует глобальную ось Y или плоскость XZ. Глубина считается относительно локальной нормали поверхности, а каустика проецируется в локальный касательный базис.
- Удалена геометрическая волна через `VERTEX.y`. Рельеф воды не должен отрываться от кривой формы планеты; движение создаётся слоями normal map.
- Сохранены depth-aware refraction, Beer-Lambert absorption, две анимированные normal layers, контактная пена по opaque depth и процедурные Voronoi caustics.
- Шейдер использует `hint_screen_texture` и `hint_depth_texture`, поэтому Godot относит его к прозрачному проходу. SSR для таких материалов не работает; автоматическое включение SSR было удалено. Блики сейчас формируются PBR specular и Fresnel. Для отражения окружения позже можно отдельно добавить ReflectionProbe с исключением самой воды из capture.
- Видимая поверхность получает Loop subdivision по умолчанию в 2 уровня (994 исходных треугольника превращаются примерно в 15 904). Исходный закрытый mesh остаётся нетронутым и используется для convex decomposition.
- В качестве текстурных источников normal/foam используются процедурные NoiseTexture2D. Внешние текстуры и демо-модели из Renka-пакета не нужны.

## Ограничения первой интеграции

- Контактная пена измеряет глубину вдоль локальной нормали воды, а масштаб шумового рисунка задаётся в мировых единицах. Преломление использует screen/depth copy непрозрачной геометрии. Прозрачные объекты в depth texture и screen texture не попадают. В Godot 3D копия экрана делается после opaque pass и до transparent pass.
- Каустика видна через поверхность воды как screen-space композиция; это не отдельный реальный световой проход по материалам грунта.
- Подводные лучи остаются стилизованной screen-space аппроксимацией из существующего `underwater_post_process.gdshader`, а не полноценным volumetric scattering.
- Loop subdivision уточняет и сглаживает уже заданную поверхность, но не восстанавливает детали, отсутствующие в исходной форме. Уровень можно изменить в Inspector у WaterBodyRuntime: `render_subdivision_levels` (0–3).
- Если на исходной поверхности есть резкие разрывы топологии или неверно ориентированные нормали, их нужно исправлять в Blender. Runtime не меняет исходный closed mesh.

## Проверка

В текущей среде Godot 4.8 executable отсутствует, поэтому runtime-компиляция шейдера/GDScript здесь не выполнялась. После импорта проверь Output: ожидается сообщение с числом render triangles и convex hulls. Сообщения об активации SSR быть не должно. Затем проверь:

1. Видимую поверхность на разных участках сферической планеты.
2. Преломление у берега и за камнями.
3. Пену у контакта с непрозрачным грунтом/объектами.
4. Каустики под водой и выключение/включение подводного overlay при пересечении WaterArea.

MIT-лицензию Renka см. в `RENKA_LICENSE_MIT.txt`.

## Известные ограничения Godot screen-reading

`hint_screen_texture` и `hint_depth_texture` не захватывают прозрачную геометрию. Кроме того, Godot считает 3D-материалы с `hint_screen_texture` прозрачными; для них SSR не поддерживается. Это ограничение рендер-пайплайна, а не настройка этого WaterBody. Источник: документация Godot 4.8, Screen-reading shaders и Environment.
