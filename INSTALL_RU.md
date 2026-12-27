# SphereWorld Water: исправление физического обнаружения и экранного эффекта

Архив основан на актуальной структуре `main` на 27.12.2026. Существующий шейдер поверхности и subdivision не меняются.

## Установка

Распаковать содержимое архива в корень проекта с заменой:

- `systems/water/water_body_runtime.tscn`
- `systems/water/water_body_runtime_collision.gd`
- `systems/water/water_controller.gd`
- `systems/water/water_controller.tscn`
- `systems/water/shaders/underwater_post_process.gdshader`
- `systems/water/materials/underwater_post_process_material.tres`

`player/player.tscn` менять не требуется: в актуальном `main` WaterController уже подключён к Player. `level/level.gd` также оставлен без изменений: он уже заменяет узел `SW Water Authoring` сценой `water_body_runtime.tscn`.

## Результат аудита актуального main

Проверена связка `project.godot -> level/level.tscn -> level/level.gd -> water_body_runtime.tscn -> WaterBody_Icosphere.glb`, а также подключение `Player/WaterController` в `player/player.tscn`. В текущем main основные ссылки и пути согласованы: главная сцена указывает на `level/level.tscn`, в ней есть узел `SW Water Authoring`, `level.gd` заменяет его runtime-сценой, а Player уже содержит WaterController с камерой по пути `../Head/Camera3D`.

Подтверждённая ошибка находится в предыдущей реализации `water_body_runtime_collision.gd`: `WaterArea.monitoring` выставлялся в `false`. Документация Godot 4.8 прямо указывает, что `body_entered`, `body_exited` и обнаружение других Area требуют `monitoring = true`; `monitorable = true` нужен, чтобы другие Area могли видеть WaterArea. Поэтому предыдущая реализация выключала штатный механизм сигналов, на который рассчитывает `CharacterController`.

Также в уровне уже есть два CanvasItem screen-reading эффекта: Panini и PSX. Вода добавляла ещё один `hint_screen_texture`, но не выполняла отдельное обновление back buffer после предыдущих CanvasLayer. В новой сцене `BackBufferCopy` стоит непосредственно перед ColorRect на верхнем слое, чтобы подводный шейдер читал актуальный кадр.

## Что было неверно в предыдущей версии

1. `water_body_runtime_collision.gd` создавал WaterArea с `monitoring = false`. При этом `CharacterController` обновляет `is_in_water` через сигналы `body_entered/body_exited`, которые требуют работающего мониторинга области. Это была реальная ошибка.
2. Камера определяла погружение через `intersect_point()` вместо стандартного Area3D overlap. Заменено на небольшую Area3D-пробу, которая пересекается с WaterArea через Jolt.
3. Экранный шейдер добавлялся поверх двух уже существующих screen-reading CanvasLayer-эффектов, но не обновлял back buffer. Теперь на слое воды сначала выполняется `BackBufferCopy` в режиме всего viewport, затем рисуется ColorRect.
4. Унаследованный скрипт теперь ссылается на базовый runtime по явному пути, а не через глобальное имя класса.

## Быстрая проверка

1. Запустить главную сцену. В Output должны появиться:
   - `[Level] Installed WaterBody runtime ...`
   - `[SWWaterBody] Building collision ...`
   - `[SWWaterBody] Collision ready: N convex hulls ...`
   - `[SWWaterBody] Initialized ...`
   - `[SWWaterController] Ready ...`
   - `[SWWaterController] WaterBody runtime(s) detected: 1.`
2. Нажать `F9`: экранный эффект должен включиться принудительно, даже если игрок не касается воды. Повторное нажатие выключает принудительный режим. Это изолированная проверка от физической коллизии.
3. Пройти камерой сквозь объём. Должны появиться `Camera entered WaterArea` и `Camera exited WaterArea`.
4. Пройти персонажем через объём. Должны появиться `Body entered WaterArea` / `Body exited WaterArea` и штатные `[Player] Entered water.` / `[Player] Exited water.`

## Как читать результат

- Нет `[Level] Installed ...`: выполняется не эта `level.gd` или в сцене нет узла с точным именем `SW Water Authoring`.
- Есть `[Level] Installed ...`, но нет `[SWWaterBody] Building collision ...`: не стартовала runtime-сцена или её скрипт.
- Есть `Building collision`, но нет `Collision ready`: VHACD не создал hulls из импортированного меша.
- Есть `Collision ready`, но нет body enter/exit: проверять геометрию hulls, расположение и физические слои.
- F9 ничего не меняет: проблема находится отдельно от WaterArea, в подключении CanvasLayer/шейдера или компиляции экранного шейдера.
- F9 работает, но камера не обнаруживает воду: проблема только в физическом overlap / расположении камеры относительно WaterArea.

## Ограничение

Я проверил актуальные файлы проекта, связи сцен и API Godot 4.8 по документации. В этой среде нет исполняемого Godot 4.8 и Jolt runtime, поэтому нельзя честно заявить, что физика и шейдер уже проверены в запущенной игре. В архиве добавлены диагностические сообщения, позволяющие однозначно определить этап, на котором цепочка обрывается.
