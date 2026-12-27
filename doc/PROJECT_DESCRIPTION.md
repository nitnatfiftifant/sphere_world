# SphereWorld — техническая карта проекта

Этот документ описывает действующую архитектуру, роли данных и фактические границы систем. Это основной технический документ проекта. Лор и устройство мира описаны отдельно в `doc/Дизайн мира.md`, RPG-механики — в `doc/RPG_SYSTEM.md`.

## 1. Мир и базовые ограничения

SphereWorld — RPG от первого лица на внутренней поверхности вручную создаваемой полой планеты. Центр мира находится в `(0, 0, 0)`. Гравитация направлена от центра наружу, локальный игровой «верх» — к центру.

Геометрия мира не обязана быть одной замкнутой сферической оболочкой. Допустимы арки, мосты, пещеры, отверстия, тоннели, нависающие структуры, пересечения и близко расположенные поверхности. Поэтому системы мира не должны выводить положение воды, тип геометрии, доступность коллизий или семантику объектов только из радиуса планеты.

Мир создаётся вручную. Процедурный генератор планеты не является целью проекта.

## 2. Текущий runtime

- Engine: Godot 4.8.
- Renderer: Forward+; Windows backend — D3D12.
- Physics: Jolt.
- Main scene: `level/level.tscn`.
- Player scene: `player/player.tscn`.

Основная сцена пока использует старую систему растительности `Level/Bioms/MeshesTrees`: `Palette` содержит исходные модели, `Generated` — сериализованные `MultiMeshInstance3D`. Скрипт `level/meshes_trees.gd` отвечает за Scatter, старую runtime-видимость и прежний пул коллизий деревьев.

Новая система Environment пока не является production-заменой. Она загружается в `environment/tests/environment_far_field_preview.tscn`, где legacy `Generated` скрывается, а старые tree collisions выключаются, чтобы CollisionManager новой системы работал отдельно.

## 3. Blender: Surface ID и Scatter

Основной Blender Add-on: `assets/addon_for_blender/sphereworld_addon.py` (версия 1.3.2). Отдельный Scatter Add-on больше не используется.

### Surface ID

Исходные Mesh Attributes:

- `SW_SurfaceID`: FACE / INT — основной Surface ID.
- `SW_SurfaceTargetID`: FACE / INT — целевой ID для перехода.
- `SW_SurfaceBlend`: CORNER / FLOAT_COLOR — вес смешивания.
- `SW_SurfaceTint`: CORNER / FLOAT_COLOR — дополнительный tint, если он задан.

Глобальная библиотека содержит 64 Surface ID. Переходы рассчитываются по топологии соседних граней и геодезическому расстоянию вдоль рёбер.

Экспортный контракт:

- UV0 — авторская UV, сохраняется.
- UV1 — source/target Surface ID.
- COLOR0 — Surface Blend.

Текущий Godot material хранится в `assets/sphere_terrain/sphere_terrain.tres`, shader source — `assets/sphere_terrain/sphere_terrain.gdshader`, Texture2DArray — `assets/sphere_terrain/biome_surface_array.res`. Исходные 64 текстуры лежат в `assets/biome_textures/00..07/00..07.png`. Их имена исторически содержат `biome`, но фактически это глобальные Surface ID layers. Не удалять и не переименовывать их по одному только имени.

### Scatter tags

Scatter независим от Surface ID.

- `SW_ScatterMask0..3`: FACE / INT, четыре 16-битных слова для 64 тегов.
- UV2/UV3 — производные экспортные Scatter channels.
- Основной Add-on отвечает за назначение тегов и подготовку экспорта.

Исходные Mesh Attributes в `.blend` являются авторскими данными. Экспортные UV можно пересоздать из них. Подготовка экспорта не должна удалять исходные атрибуты.

## 4. SurfaceSystem в Godot

`systems/surface_system.gd` читает Surface ID из UV2 террейна и переводит его в игровой `SurfaceType` через `surface_type_by_id`.

Таблица не заполнена в текущем состоянии проекта. Неизвестный или неразмеченный ID возвращает `STONE`. Это временное нейтральное поведение, а не утверждение, что вся геометрия действительно каменная.

Объекты могут задавать тип отдельно через metadata `surface_type`, `surface_id` или группы `surface_water`, `surface_wood`, `surface_stone`.

Старые UV mask fallback больше нет. Composite mask images удалены и не должны возвращаться в `SurfaceSystem`.

## 5. Environment pipeline

Данные текущей растительности мигрировали из старых MultiMesh placements в самостоятельную базу:

- `environment/data/placement_database.tres` — placements и transforms.
- `environment/data/species_library.tres` — типизированные species definitions, визуальные LOD-слоты, видимость, тени и collision profiles.
- `environment/data/spatial_index.tres` — near spatial regions.
- `environment/data/region_mesh_library.res` — запечённые near meshes.
- `environment/data/vegetation_texture_array_data.res` — shared texture array data.
- `environment/data/far_field_index.tres` — объединение near regions в far clusters.
- `environment/data/far_field_mesh_library.res` — запечённая дальняя геометрия.

Подтверждённое состояние данных:

- 44 вида и 10 091 placement.
- 1 354 near regions.
- 1 354 regional surfaces, 919 947 вершин и 458 780 треугольников базовой near-геометрии.
- 288 far clusters.
- Последняя far bake: 129 532 треугольника, примерно на 71,77% меньше базовой геометрии.

Эти числа описывают размер запечённых данных, а не обещание определённого прироста FPS.

### Runtime roles

- `SWEnvironmentRenderer` создаёт региональные MeshInstance3D и использует общую Texture2DArray/ShaderMaterial.
- `SWEnvironmentFarFieldRenderer` переключает near/far representation по экранному размеру и текущей камере; переход использует complementary dither fade. F7 переключает AUTO / FORCE_NEAR / FORCE_FAR.
- `SWEnvironmentCollisionManager` активирует коллизии из Placement Database и Spatial Index вокруг активных anchors. Он не зависит от камеры и видимости.

Collision profiles задаются в SpeciesLibrary. `Bush01–Bush08` имеют `CollisionProfile.NONE`; деревья используют профили стволов. Не добавлять коллизии кустам.

### Поддерживаемые editor build scripts

Это повторяемые этапы построения данных, их следует оставлять в `environment/editor/`:

- `build_environment_texture_array.gd`
- `build_spatial_index.gd`
- `bake_region_meshes.gd`
- `generate_region_mesh_lods.gd`
- `build_far_field_index.gd`
- `bake_far_field_cluster_meshes.gd`

Скрипты одноразовой миграции и разового ремонта после завершения этапов удалены. Для уже созданных ресурсов они не нужны в обычном цикле работы.

## 6. Вода

Вода — отдельная геометрическая и runtime-система. Она не выводится из радиуса планеты и не смешивается с Surface ID почвы.

### Blender authoring

Отдельный Blender Add-on: `assets/addon_for_blender/SphereWorld_Water_Addon_Stage1/sphereworld_water_addon.py`.

В версии 0.2.0 один WaterBody экспортируется как один замкнутый Mesh Object. На гранях используются два материала:

- `SW_Water_Surface` — грани, которые отображаются как поверхность воды.
- `SW_Water_Volume` — остальная геометрия замкнутого объёма; в Godot она скрывается, но используется при построении collision volume.

Не нужно создавать отдельные авторские WaterSurface и WaterVolume объекты. Меш должен быть замкнутым, чтобы задавать конечный объём.

### Godot runtime

- `systems/water/water_body_runtime.tscn` — runtime-обёртка, которая инстанцирует экспортированный GLB.
- `systems/water/water_body_runtime.gd` — выделяет визуальные поверхности по материалу `SW_Water_Surface`, скрывает служебную геометрию и строит `Area3D` с convex decomposition исходного меша.
- `level/level.gd` подменяет прямой GLB instance `SW Water Authoring` на runtime-обёртку при запуске основной сцены.

`WaterArea` отслеживает вход и выход физических тел и предоставляет сигналы. Collision mask по умолчанию равен 1. Это только обнаружение нахождения в воде: плавание, buoyancy, drag, изменение гравитации и underwater camera/audio effects пока не включены.

У текущей реализации есть требования к экспортируемому мешу: один MeshInstance3D, не менее двух glTF surfaces/material slots и закрытая объёмная геометрия. Convex decomposition является приближением и должна проверяться на реальной форме водоёма.

### Границы системы

`SurfaceSystem` и Water runtime остаются независимыми. Наличие `SurfaceType.WATER` не создаёт водоём, а WaterArea не назначает Surface ID террейну. Воздействие воды на контроллер игрока остаётся выключенным до отдельной реализации взаимодействия.

## 7. Модели и исходные ассеты

`assets/trees/meshes/*.tres`, `assets/trees/models/*.fbx`, `assets/trees/textures/*.png` и `assets/trees/scatter_palette.tscn` пока нужны старой production-сцене и/или текущему Environment data pipeline. Не удалять их до полноценной замены `MeshesTrees` в основной сцене и проверки того, что SpeciesLibrary и bake resources больше не зависят от этих источников.

## 8. Принципы дальнейшей работы

1. Production scene и preview — разные уровни готовности. Не считать preview-интеграцию завершённым production-переходом.
2. Render visibility не управляет физикой. Активные NPC и другие simulation anchors должны получать коллизии независимо от камеры.
3. Surface ID, Scatter tags, collision geometry и water volumes — независимые данные/системы.
4. Удалять одноразовые скрипты после подтверждённого завершения их этапа. Не хранить их под видом поддерживаемого пайплайна.
5. Не хранить сгенерированные отчёты в `environment/data/`: их можно создавать при проверке и не коммитить.
6. После изменения сцены или resource graph проверять проект в Godot 4.8. Статический анализ не заменяет runtime-проверку.
