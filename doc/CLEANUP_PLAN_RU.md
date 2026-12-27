# SphereWorld — порядок синхронизации и очистки

**Основа:** `main` на commit `f2549ef94bfbf3c393933a1c6bab152234b5665a`, проверен 2026-12-27.  
**Правило:** сначала обновляем реальную production-сцену и документацию, затем удаляем старые реализации. Не удаляем ассеты по одному только признаку возраста.

## Этап 0. Зафиксировать актуальное состояние

- [x] Обновить обзор проекта и указать фактическое состояние main/preview.
- [x] Записать текущие метрики Stage 1–10.
- [x] Зафиксировать отключённое состояние воды и старый Surface fallback.
- [x] Зафиксировать границу: новая environment pipeline ещё не в `level/level.tscn`.

## Этап 1. Синхронизация production environment

Сейчас это главная архитектурная несогласованность.

1. Перенести в `level/level.tscn` новый `SWEnvironmentRenderer`.
2. Добавить `SWEnvironmentFarFieldRenderer` и ссылку на текущий far mesh library.
3. Добавить `SWEnvironmentCollisionManager`.
4. Отключить старый collision pool в `level/meshes_trees.gd`, чтобы не было двух независимых систем коллизий.
5. На время проверки сохранить старый `Generated` как выключенный fallback. Не удалять его в той же правке.
6. Проверить main scene через F6/F5: вся растительность отображается, near/far switching работает, коллизии активируются корректно, нет дублирования геометрии и тел.
7. Только после runtime-подтверждения сделать новую систему единственной production-системой.

### После успешной интеграции можно удалить

- старую реализацию runtime visibility/collision pool из `level/meshes_trees.gd`;
- `MeshesTrees/Generated` и старые inline MultiMesh subresources из основной сцены;
- старые настройки Scatter-генерации, больше не участвующие в runtime.

Сам `Palette` и исходные модели удалять отдельно: пока нужно сверить зависимости species library и экспортного pipeline.

## Этап 2. Уборка растительных legacy assets

Кандидаты, которые требуют полной проверки ссылок до удаления:

- `assets/trees/generated/mmi_*.res`;
- `assets/trees/scenes/*.tscn`;
- `assets/trees/trees.meshlib`;
- `assets/trees/trees.tres`;
- `assets/addon_for_blender/sphereworld_scatter_addon.py` версии 0.1.5;
- тестовые preview-сцены предыдущих этапов, если после production-интеграции останется одна актуальная тестовая сцена.

Предварительное решение:

- отдельный Scatter Add-on дублирует функциональность основного `sphereworld_addon.py` 1.3.2; после проверки workflow `.blend` его следует убрать из активной папки или перенести в архив;
- `backup_scatter_settings.py` — одноразовый миграционный инструмент. Не удалять, пока не подтверждено, что настройки старого Add-on сохранены в `.blend`;
- исходные FBX, текстуры и `assets/trees/meshes/*.tres` не трогать до проверки их роли в SpeciesLibrary, palette и Texture2DArray.

## Этап 3. Surface System

1. Проверить Surface ID в экспортированном terrain GLB и соответствие UV-каналов Godot.
2. Составить явную таблицу `Surface ID -> gameplay SurfaceType` для реально используемых ID.
3. Проверить шаги, частицы, скорость передвижения и остальные потребители SurfaceType.
4. Удалить legacy UV-mask fallback только после подтверждения полного покрытия всех нужных ID.
5. Затем проверить, какие старые mask textures, biome texture arrays и старые terrain shaders больше не имеют runtime/editor references.

До завершения этапа не удалять:

- `grass_mud_road_mask.png`;
- `snow_ground_snow_swamp_mask.png`;
- старые Surface data resources, если их ещё использует terrain material/import pipeline.

## Этап 4. Water legacy cleanup и новая основа

После актуализации основной сцены:

1. Убрать из production-сцены скрытый сферический `Water` placeholder и старые subresources, которые нужны только ему.
2. Не удалять water/underwater shaders без проверки: их можно сохранить как визуальные прототипы или заменить позже.
3. Описать независимые `WaterBody` (поверхность) и `WaterVolume` (объём/погружение) для произвольной геометрии.
4. Подготовить тестовую сцену на локальном водоёме/произвольном меше.
5. Сначала визуализация и обнаружение объёма; воздействие на игрока не включать.

Не возвращать радиусную проверку и не включать воду в Surface ID blending или Scatter.

## Этап 5. Удаление временных ресурсов и документационная консолидация

Кандидаты:

- `environment/data/species_library_before_bush_collision_removal.tres`;
- `environment/data/species_library_before_tree_collision_rebuild.tres`;
- дублирующие preview сцены;
- устаревшие stage README в корне;
- устаревшие заметки в `doc/CHATGPT.md` и несовпадающие инструкции в README/changelogs.

Резервные `.tres` не удалять, пока не подтверждено, что production-сцена загружает актуальную SpeciesLibrary и backup больше не нужен. При необходимости переместить их в `environment/archive/`.

## Правила удаления

Файл можно удалить из активной структуры, только если:

1. нет ссылок из `.tscn`, `.tres`, `.gd`, `.gdshader`, `.py`, `.import`, `project.godot` и Blender workflow;
2. нет необходимости в авторских данных или повторяемом migration pipeline;
3. замена проверена в основной сцене, а не только в preview;
4. rollback-путь понятен и не требует ручного восстановления неизвестного ресурса.

Не делать чистку и добавление новой функциональности в одной большой правке. Каждая миграция должна иметь отдельный тест и локальный набор файлов.
