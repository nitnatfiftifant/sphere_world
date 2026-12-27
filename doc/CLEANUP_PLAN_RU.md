# SphereWorld: порядок дальнейшей работы

## 1. Проверка очистки

- [ ] Открыть проект в Godot 4.8 и дождаться импорта.
- [ ] Проверить запуск `level/level.tscn` через F5.
- [ ] Проверить `environment/tests/environment_far_field_preview.tscn` через F6.
- [ ] Убедиться, что старые `MeshesTrees` collisions отключены только в preview, а новый CollisionManager работает независимо от камеры.
- [ ] Убедиться, что нет missing resource / invalid property / parse errors.

Пакет выполняет только статические правки. Runtime-проверку должен подтвердить запуск Godot.

## 2. Production Environment integration

Новая система пока остаётся в preview. Следующий отдельный этап:

1. Добавить `SWEnvironmentRenderer`, `SWEnvironmentFarFieldRenderer` и `SWEnvironmentCollisionManager` в production-сцену.
2. Отключить старый runtime collision pool из `MeshesTrees`, чтобы не было двух источников коллизий.
3. Сравнить расположение, масштаб и визуальный результат с прежней сценой.
4. Проверить Near/Far, подзорную трубу, F7, столкновения и активные NPC anchors.
5. Только после runtime-проверки удалить старый `Generated`, Scatter runtime и `MeshesTrees`.
6. После удаления старой системы можно удалить `tree_psx.gdshader` и `scatter_palette.tscn`, если Blender/Godot authoring pipeline больше на них не ссылается.

## 3. Surface ID gameplay map

1. Составить таблицу `Surface ID -> SurfaceType` на основании фактической Blender-разметки.
2. Заполнить `surface_type_by_id` в `SurfaceSystem`.
3. Проверить шаги, частицы и speed multiplier на каждом используемом типе.
4. Не восстанавливать старые UV-маски и не смешивать gameplay SurfaceType с текстурным Surface ID.

До заполнения таблицы неизвестные ID используют `STONE`.

## 4. Water

Создать отдельные системы:

- `WaterBody`: поверхность/геометрия водоёма.
- `WaterVolume`: объём обнаружения нахождения внутри воды.
- `WaterRenderer`: визуальные эффекты и material state.
- `WaterInteraction`: плавание, сопротивление движению и прочее воздействие на игрока.

Не предполагать постоянный радиус или сферическую оболочку. Вода не является Surface ID и не должна кодироваться через Scatter. Сначала проверить геометрию и volume detection, затем отдельно включать gameplay-взаимодействие.

## 5. Blender Scatter migration

Старый standalone Scatter Add-on уже удалён. `backup_scatter_settings.py` пока оставлен как миграционный инструмент. Удалять его можно только после подтверждения, что старые настройки всех нужных `.blend` сохранены в основном SphereWorld Add-on 1.3.2.
