# SphereWorld Environment Objects — Stage 3

## Что исправлено

В Stage 2 геометрия была разбита на 128 регионов, но материалы оставались раздельными для каждого вида. Поэтому получилось около 4700 поверхностей при всего двух MultiMesh batches. Для рендера это неудачная группировка: регион был пространственным, но не материал-батчем.

В Stage 3 используется общий `Texture2DArray`:

- все уникальные albedo-текстуры помещаются в слои одного массива;
- оригинальные UV перенаправляются в область соответствующего слоя;
- `UV2.x` хранит вес вертикального градиента;
- `UV2.y` хранит номер слоя текстуры;
- `COLOR.a` хранит Alpha Scissor Threshold конкретного исходного материала;
- все виды одного региона объединяются в одну `ArrayMesh` surface и используют один общий `ShaderMaterial`.

Итоговая цель для текущей сцены: 128 регионов → 128 MeshInstance3D → 128 поверхностей вместо примерно 4700. MultiMesh batches на этом этапе не используются, потому что почти все видовые группы в одном регионе слишком малы. Геометрия всех экземпляров запекается в региональные меши.

Готовые региональные меши сохраняются в одном `region_mesh_library.res`, а не в 128 отдельных файлах. Тяжёлое преобразование выполняется в редакторе, не при запуске игры.

## Установка

1. Распакуй архив в корень проекта, объединив папку `environment` с существующей. Согласись на замену файлов, если редактор спросит. Архив **не содержит** `environment/data`, поэтому база размещений и `spatial_index.tres` останутся нетронутыми.
2. Дождись, пока Godot закончит сканирование файлов и обновление global script classes.
3. Открой `environment/editor/build_environment_texture_array.gd` и выбери **File → Run**.
4. Убедись, что создан `environment/data/vegetation_texture_array_data.res`.
5. Открой `environment/editor/bake_region_meshes.gd` и выбери **File → Run**.
6. Убедись, что создан `environment/data/region_mesh_library.res` и отчёт `environment/data/region_mesh_bake_report.txt`.
7. Открой `environment/editor/create_renderer_preview.gd` и выбери **File → Run**.
8. Открой `environment/tests/environment_renderer_preview.tscn` и нажми **F6**.

`level/level.tscn`, его старый `Generated` и исходные mesh/texture assets не изменяются. В preview старый `Generated` скрывается только на время теста; при выходе его исходная видимость восстанавливается.

## Ожидаемые результаты

Для текущей базы:

- Placements: `10091`.
- Regions: `128`.
- Regional meshes: `128`.
- Mesh surfaces: `128`.
- Texture array layers: обычно `45` — 44 исходные текстуры и один белый fallback-слой.
- Vertices: примерно того же порядка, что и Stage 2 (`~0.9–1.0 млн`), возможно немного больше, так как теперь запекаются абсолютно все экземпляры, включая прежние два MultiMesh batches.

В Output runtime ожидается примерно такой блок:

```text
[SW Environment Renderer] Loaded baked regional geometry.
[SW Environment Renderer] Placements: 10091 | Regions: 128.
[SW Environment Renderer] Regional MeshInstances: 128 | Mesh surfaces: 128
[SW Environment Renderer] Vertices: ... | Texture-array layers: 45.
[SW Environment Renderer] One shared material and one surface per region; no player-distance cutoff.
```

Количество поверхностей — главный контрольный показатель этого этапа. Если снова будет около 4700, тестировать производительность пока рано: сборка не перешла на общий материал.

## Ограничения Stage 3

- Встроенный LOD исходных ArrayMesh не копируется в запечённую геометрию. Ближайшая геометрия пока одна для всех дистанций. LOD / impostor будет отдельным этапом.
- Меши запекаются в мировых координатах. Runtime renderer становится top-level в мировом нуле, поэтому не перемещай его вместе с родителем и не меняй трансформ самого мира без повторного запекания.
- Текущий упаковщик поддерживает `BaseMaterial3D` с opaque или Alpha Scissor transparency. Alpha blend, Alpha Hash и произвольные ShaderMaterial намеренно отклоняются, а не теряются молча.
- Текстуры сохраняют исходное соотношение сторон и пиксельную плотность. Максимальная сторона слоя ограничена 512 px; более крупные изображения уменьшаются nearest-neighbor. Разные размеры дополняются прозрачным полем, а UV remap хранится в ресурсе массива.
- Тени остаются отключёнными. Коллизии этим этапом не меняются и продолжают работать по старому механизму.
- Пока используется frustum culling региональных MeshInstance3D, без жёсткого player-distance cutoff. Дальняя семантическая видимость, billboard/impostor и emissive field aggregation остаются следующими задачами.

## Что прислать после проверки

Пришли `region_mesh_bake_report.txt`, блок Output от запуска preview и один скриншот сцены. По ним проверим количество поверхностей, отсутствие потери текстур и совпадение визуального результата. Godot 4.8 runtime в среде подготовки архива не запускался, поэтому результат нужно подтвердить в самом проекте.
