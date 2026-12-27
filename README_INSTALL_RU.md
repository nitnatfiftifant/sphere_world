# SphereWorld Water 0.2.1 — файлы для локальной замены

Этот комплект не содержит Git patch. Файлы внутри разложены по путям относительно корня проекта SphereWorld.

## Содержимое

- `level/level.gd` — полная замена текущего файла. При запуске основной сцены находит прежний GLB instance `SW Water Authoring` и заменяет его на `systems/water/water_body_runtime.tscn`, сохраняя имя, индекс в родителе и локальный Transform.
- `.gitignore` — полная замена текущего файла; добавлено игнорирование Python cache-файлов Blender.
- `doc/PROJECT_DESCRIPTION.md` — полная замена технической карты; описана фактическая схема Water 0.2.0 и runtime-интеграция.

## Установка

Скопируй содержимое архива в корень репозитория с заменой файлов по совпадающим путям. Не копируй саму папку `SphereWorld_Water_Integration_0_2_1_Files`; используй её содержимое.

Ничего не нужно применять через `git apply`. После замены открой проект в Godot 4.8 и проверь запуск основной сцены.

## Проверка в Godot

В Output ожидается сообщение вида:

`[Level] Installed WaterBody runtime for 'SW Water Authoring'.`

После инициализации Water runtime должен вывести сообщение `[SWWaterBody] Initialized ...` с количеством convex hulls. В Remote Scene Tree внутри `WaterBodyRuntime` должен появиться `WaterArea`.

Если сообщение от Level говорит, что узел `SW Water Authoring` не найден, значит имя исходного GLB instance в `level/level.tscn` отличается от ожидаемого и замену нужно адаптировать к фактическому имени узла.

Runtime-код и GLB не включены в этот пакет, так как они уже присутствуют в текущем `main` и не требуют замены для этой интеграции.
