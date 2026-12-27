# Environment migrations

Скрипты здесь не являются runtime-системами и не нужны для каждого запуска проекта.

- `migrate_legacy_multimesh_to_database.gd` — перенос текущих legacy MultiMesh placements в Placement Database. Повторно запускать только после явного изменения legacy placements и с резервной копией текущих `.tres`.
- `rebuild_tree_collision_profiles.gd` — пересоздание tree trunk profiles из геометрии моделей. Запускать только после изменения исходных tree meshes и проверки результата.

Они находятся отдельно от регулярных editor bake scripts, чтобы не путать одноразовую миграцию с поддерживаемым пайплайном сборки.
