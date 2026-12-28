SphereWorld: Water / Trees / Panini update

Содержимое
----------
level/level.gd
  Исправляет применение unshaded-материалов на MultiMeshInstance3D.
  Вместо несуществующего set_surface_override_material() создаёт копии
  ArrayMesh и MultiMesh, не мутируя импортированные исходные ресурсы.
  Сохраняет существующие water controller и tree collision manager hooks.

level/meshes_trees.gd
  Полная замена Scatter-скрипта. Декодирует 16-битные маски как битовые поля:
  для трёх вершин треугольника берётся AND соответствующих слов. Это не даёт
  интерполяции/усреднению создавать несуществующие биты. Добавляет логи
  фактического покрытия тегов и числа допустимых треугольников по каждой модели.

assets/panini/panini_projection.gdshader
assets/panini/panini_projection_controller.gd
  Настоящее обратное преобразование базовой Panini projection и синхронизация
  исходного FOV Camera3D. Screen texture читается через textureLod(..., 0.0),
  без автоматического выбора размытого mip-уровня.

Установка
---------
1. Сделайте резервную копию текущих level.gd и meshes_trees.gd.
2. Замените их файлами из архива по тем же путям:
     res://level/level.gd
     res://level/meshes_trees.gd
3. Замените:
     res://assets/panini/panini_projection.gdshader
4. Добавьте новый файл:
     res://assets/panini/panini_projection_controller.gd
5. В level.tscn выберите CanvasLayer PaniniPostProcess и назначьте ему Script:
     res://assets/panini/panini_projection_controller.gd
   NodePath по умолчанию уже совпадают с текущей сценой:
     ../Player/Head/Camera3D
     PaniniScreen
6. Не меняйте значения Panini в материале: panini_amount=0.331 и
   zoom_compensation=1.5 сохраняются. Контроллер считает исходный Camera3D FOV
   (сейчас 100 градусов) целевым FOV и временно расширяет фактический FOV.
   При скрытии PaniniPostProcess исходный FOV восстанавливается.
7. Сначала проверьте Panini с текущими настройками: шейдер больше не читает
   размытые mip-уровни экранной текстуры. Если после этого всё ещё не хватает
   чёткости, можно отдельно попробовать Project Settings > Rendering > Scaling
   3D: Mode = Bilinear, Scale = 1.25. Это supersampling 3D-буфера примерно в
   1.56 раза по числу пикселей и заметно дороже; это дополнительная настройка,
   а не обязательная часть исправления Panini.
8. Перезапустите сцену. В редакторе и при запуске level.gd применит unshaded
   копии материалов к деревьям и кустам. Исходные .tres не изменяются.

Scatter: обязательная последовательность обновления
---------------------------------------------------
Изменение маски в Blender само по себе НЕ перемещает уже сохранённые MMI.
Нужно пересобрать размещения:

1. В Blender после перекраски Scatter запустите SphereWorld > Prepare for
   Godot Export (swp.prepare_export) на актуальном World Root.
2. Перезапишите экспортируемый GLB по пути:
     res://assets/sphere_terrain/Untitled.glb
3. В Godot дождитесь завершения импорта Untitled.glb.
4. Откройте level.tscn, выберите Level/Bioms/MeshesTrees и включите действие
   _generate в Inspector. Дождитесь сообщения [Scatter] Placed ...
5. Сохраните level.tscn. Только после этого Generated содержит новые позиции.

Важно о правилах тегов:
- allowed_scatter_tags = [0, 1, 2] означает OR: достаточно любого одного тега.
- scatter_tags_by_mesh сейчас пустой, поэтому все 44 вида наследуют общий список.
- Чтобы исключить деревья из воды, на водных гранях должны отсутствовать ВСЕ
  теги, входящие в разрешённый список конкретной модели.
- Если генератор сообщает No triangles match, старые Generated размещения
  намеренно сохраняются, чтобы не удалять рабочий результат при ошибке.

Проверяйте логи:
  [Scatter] Imported GLB mask coverage: ...
  [Scatter] Eligible source triangles per model: ...
  [Scatter] Placed ...

Проверка и ограничения
---------------------
Пакет не содержит level.tscn и не меняет параметры камеры, Scatter density,
scale, sprint/jump и материалы планеты. Все имеющиеся значения сцены остаются.
Проверены математические граничные случаи обратной Panini-проекции, включая
тождественный случай panini_amount=0 и zoom_compensation=1.
Godot 4.8 в рабочей среде недоступен: запуск сцен, компиляция GDScript и
проверка рендеринга в самой игре не выполнялись.
