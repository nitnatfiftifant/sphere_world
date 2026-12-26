# SphereWorld — Описание проекта

**SphereWorld** — 3D-игра от первого лица на движке **Godot 4.8** (Forward+), действие которой разворачивается внутри **полой сферической планеты** с инвертированной гравитацией (игрок ходит по внутренней поверхности сферы, а небосвод образует противоположная сторона мира с солнцем и разбитой луной в центре).

---

## 1. Концепция и атмосфера
- **Визуальный стиль**: стилизованная ретро-фотография / раннее 3D без грубой пикселизации — тонкое плёночное зерно, мягкий контраст, виньетка и локальная цветокоррекция по регионам мира ([vintage_photo_post.gdshader](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/assets/shaders/vintage_photo_post.gdshader), [local_grading_controller.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/local_grading_controller.gd)).
- **Настроение**: одинокий, меланхоличный мир в духе «полуденного ужаса», постсоветской запустелости и раннего Minecraft — заросшие травой холмы, тихие озёра, одинокие вышки, линии ЛЭП и бетонные постройки без густого тумана и воздушной дымки.
- **Небесная механика**:
  - Солнце ([sun_orbit.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/sun_orbit.gd)) движется по компактной орбите вокруг центра сферы, создавая косой свет и длинные тени от рельефа (`OmniLight3D` в режиме Cubemap-теней).
  - Разбитая светло-серая луна и пояс осколков ([broken_moon.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/broken_moon.gd)) вращаются на непересекающихся орбитах с разными наклонами, направлениями и скоростями, отбрасывая медленно ползущие тени затмений на поверхность мира.

---

## 2. Ключевые сцены проекта
- **Процедурный мир (основная сцена)**: [procedural_world.tscn](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/procedural_world.tscn) (указана в `run/main_scene` в [project.godot](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/project.godot)).
- **Оригинальный вручную собранный уровень**: [level.tscn](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/level/level.tscn) (сохранён без изменений).
- **Игрок**: [player.tscn](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/player/player.tscn) с контроллером сферической гравитации ([gravity_character.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/gravity/gravity_character.gd), [character_controller.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/code/character_controller.gd)) и системой шагов/поверхностей ([footsteps_controller.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/player/footsteps_controller.gd), [surface_system.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/systems/surface_system.gd)).

---

## 3. Архитектура процедурного мира (`procedural_world/`)

### 3.1 Генератор планеты ([procedural_planet.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/procedural_planet.gd))
- **Топология**: полая кубосфера (`base_radius = 500.0`, `water_radius = 502.5`), разбитая на `6 × 6 × 6 = 216` чанков (`34 × 34` вершины на чанк).
- **Производительность**:
  - Генерация геометрии и нормалей распараллелена через `WorkerThreadPool.add_group_task`.
  - Нормали считаются бесшовно по расширенной сетке `(res + 2) × (res + 2)` за один сэмпл высоты на вершину.
  - Чанки добавляются в сцену порциями (по `18` за кадр), а коллизии `ConcavePolygonShape3D` строятся лениво только в радиусе `collision_active_radius = 125.0` вокруг игрока.
- **Рельеф и география**:
  - 4 крупных макро-региона планеты: травянистые холмы в стартовом полушарии, рыжая северная тундра и болота, суровые высокогорья со снежными наносами и сухая пыльная степь.
  - **Логичная гидрология**: реки трассируются от горных истоков вниз по градиенту высоты до озёр и морей (`_trace_hydrology_and_roads()`).
  - **Направленные дороги**: узкие тропы соединяют 9 опорных точек ориентиров, огибая воду и крутые подъёмы.

### 3.2 Шейдеры ландшафта, травы и воды
- **Ландшафт** ([procedural_terrain_psx.gdshader](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/assets/shaders/procedural_terrain_psx.gdshader), [procedural_terrain.tres](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/procedural_terrain.tres)): трипланарное наложение 7 текстур (луг, лесная подстилка, степь, песчано-галечный пляж, грязь, рыжая тундра/болото, скалы, дороги, снег) с `filter_linear_mipmap`, стохастическим анти-тайлингом и подавлением ряби вдалеке.
- **Объёмная трава и снег** ([terrain_shells.gdshader](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/assets/shaders/terrain_shells.gdshader)): 6 слоёв `next_pass` (shell texturing) в радиусе `55 м` от камеры — густая покачивающаяся на ветру трава и пушистый слоистый снег.
- **Вода и подводный режим**: [water_psx.gdshader](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/assets/shaders/water_psx.gdshader), [underwater_psx.gdshader](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/assets/shaders/underwater_psx.gdshader), [underwater_controller.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/level/underwater_controller.gd).

### 3.3 Растительность и постройки
- **Лес** ([procedural_trees.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/procedural_trees.gd)): `MultiMesh`-генерация деревьев и кустов с автоматической классификацией текстур по биомам (зелёные, тёплые/осенние, тёмные/хвойные), ориентацией к центру сферы, заглублением стволов и динамическим пулом капсульных коллайдеров под размеры каждого меша.
- **Постройки и ориентиры** ([procedural_structures.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/procedural_structures.gd)): одинокие наблюдательные вышки с глубокими цоколями, бетонные КПП/бункеры, монументальные бетонные арки и линии ЛЭП с проводами вдоль дорог, адаптированные под вогнутую кривизну сферы.

### 3.4 Загрузка ([procedural_loading.gd](file:///c:/Users/nit/Documents/Demos/Jams/sphere_world/procedural_world/procedural_loading.gd))
- Полноэкранный `LoadingOverlay` с прогресс-баром перекрывает сцену с первого кадра и разблокирует игрока только после полной генерации ландшафта, коллизий и леса.

---

## 4. Текущий статус и дальнейшие шаги
- **Готово**: базовая полая сфера, макро-биомы, логичные реки и дороги, плёночная стилизация и локальный грейдинг, орбитальное солнце и тени от разбитой луны/осколков, шейдерная объёмная трава и снег, вышки/ЛЭП/постройки, экран загрузки.
- **В планах**: замена временных мешей деревьев на более суровые и реалистичные под стиль старых фото; переработка звукового дизайна (шаги по материалам биомов, ветер, эмбиент долин и построек, акустика через `AudioBus`).
