# Удаление коллизий у кустов SphereWorld

1. Скопируйте папку `environment` из архива в проект, объединив её с существующей.
2. В Godot запустите `environment/editor/remove_bush_collision_profiles.gd` через **File → Run**.
3. В Output проверьте сообщение `Bush collision removal completed` и проверку `Bush01-Bush08`.
4. Затем запустите `environment/editor/create_collision_preview.gd`, чтобы пересоздать тестовую сцену с обновлённой SpeciesLibrary.
5. Откройте `environment/tests/environment_collision_preview.tscn` и запустите F6.

Скрипт меняет только `environment/data/species_library.tres`: для `Bush01`–`Bush08` устанавливает `CollisionProfile.NONE` и очищает `collision_parts`. Перед изменением создаётся резервная копия `species_library_before_bush_collision_removal.tres`. Если такая копия уже существует, скрипт отказывается её перезаписывать.

Профили `Tree01`–`Tree36`, PlacementDatabase, SpatialIndex, рендерные ресурсы и `level/level.tscn` не изменяются.
