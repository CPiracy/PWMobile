# Отрисовка земли в Global 17990

Круглые площадки, мосты и полы залов используют самостоятельные меши и материалы. Открытый грунт в исследованных сценах проходит через отдельные материалы `FxF Terrain PBR` или `FxF_Diffuse`. У всех 25 исходных точек с чёрной поверхностью связь подтверждена от `SceneRenderData` до шейдера материала. В Celestial Vale (93) видимый помост и чёрный грунт попадают в один кадр. [Результаты по классам](map-evidence.md)

У Dreamweaver Port (280) точка `173.55 / 319.78 / 316.1559` лежит на единственной базовой поверхности ячейки POLE `(347, 632)`. Дополнительных интервалов нет. `SceneBlockArea[46]` связывает эту область с `yw_xunmenggang_Block_13_B`, где компонент `SceneRenderData[506]` назначает `yw_xunmenggang_terrain_FxF` плитке `terrain_14`. В сохранённом снимке после загрузки на SwiftShader видна площадка и чёрная область за ней. При другом входе ранний кадр показал фиолетовый фон без пола. [Оба кадра](map-evidence.md#повтор-30-спорных-точек-на-swiftshader)

## Контроль формата

У Phoenix Vale (43) из проверенного контейнера `common/deps_fashion.data` извлечён первый слой `fb_fengminggu_terrain_AlbedoArray` (PathID `4945899617077418302`). Декодирование верхнего mip ASTC 8×8 sRGB дало 262 144 пикселя 512×512 и ноль чёрных RGB. MD5 контейнера `0aa9b04f70f2c2c75d736f1828ea0595` совпал с `SubUpdate.info`.

Диагностика Android загружает два слоя с однотонными красным и зелёным в `Texture2DArray`, рисует их одним шейдером и считывает два итоговых пикселя. Используются явный буфер вершин, собственный framebuffer и несжатый RGBA8 в качестве контроля. Тест использует синтетические данные.

| GLES на Android Emulator 37.3.10 | RGBA8 | ASTC 8×8 sRGB | Ошибки GLES |
|---|---|---|---|
| Android Emulator OpenGL ES Translator, Google SwiftShader | Красный и зелёный | Два пикселя `0/0/0/0` | `0x0` при загрузке и отрисовке |
| Android Emulator OpenGL ES Translator, Mesa llvmpipe | Красный и зелёный | Красный и зелёный | `0x0` при загрузке и отрисовке |

Оба режима объявляют `GL_KHR_texture_compression_astc_ldr`. Контроль подтверждает разницу при чтении массива даже после успешного вызова загрузки. Выбор режима эмулятора проверяется по имени рендерера, возвращённому GLES. [Режимы графики Android Emulator](https://developer.android.com/studio/run/emulator-acceleration)

Код теста можно собрать `javac --release 8` и `d8 --min-api 23`. Перенести полученный DEX на конкретный тестовый Android и запустить `CLASSPATH=/data/local/tmp/pwm-gpu-astc-array.dex app_process /system/bin GpuAstcArrayControl`. Код выхода 0 означает правильные два цвета в обоих форматах. Код 1 означает расхождение в ASTC при успешном RGBA8. Код 2 означает сбой RGBA8, при котором сравнение ASTC открыто. [Код диагностики](../experiments/graphics/GpuAstcArrayControl.java)

## Сравнение в живом APK

Оба AVD запускали одну лабораторную сборку Global 1.799.0 с ASTC 3715 и использовали ту же SQLite локального сервера. MD5 пакетов Phoenix Vale, Crypt, блока Dreamweaver Port и массива текстур `deps_fashion.data` совпали на обоих устройствах. В обеих сессиях выбран один и тот же LabPath.

| Назначение | Игровой XYZ | SwiftShader | Mesa llvmpipe |
|---|---|---|---|
| Phoenix Vale (43) | 39.09 / 300.01 / 30.66 | [Чёрный грунт](screenshots/map-acceptance/renderer/43-swiftshader.png) | [Видны трава и дорога](screenshots/map-acceptance/renderer/43-llvmpipe.png). Сохранены 15 позиций, все на ожидаемой поверхности |
| Crypt (5) | 17.52 / 80.68 / 21.10 | [Виден каменный пол](screenshots/map-acceptance/entry/5.png) | [Виден каменный пол](screenshots/map-acceptance/renderer/5-llvmpipe.png). Сохранены 15 позиций |
| Celestial Vale (93) | 74.00 / 300.04 / 60.00 | [Чёрный грунт вокруг помоста](screenshots/map-acceptance/swiftshader-repeat/93.png) | [Вокруг помоста видны грунт и дорожка](screenshots/map-acceptance/renderer/93-llvmpipe.png). Сохранены 12 позиций |
| Dreamweaver Port (280) | 173.55 / 319.78 / 316.1559 | [Фиолетовый ранний кадр](screenshots/map-acceptance/swiftshader-repeat/280.png) и [поздний чёрный грунт](screenshots/map-acceptance/entry/280.png) | [У площадки видны трава, камень и дорожка](screenshots/map-acceptance/renderer/280-llvmpipe.png). Сохранены 15 позиций |

В кадрах 960×540 до ввода с джойстика область Phoenix Vale `x=320…639, y=330…419` содержит 26 638 чёрных RGB-пикселей из 28 800 на SwiftShader и ноль на llvmpipe. В этой среде запуск AVD с `-gpu host` дал работающий Mesa llvmpipe, подтверждённый GLES. При низкой скорости рендеринга APK может предложить открыть настройки. [Графические режимы](https://developer.android.com/studio/run/emulator-acceleration)

## Etherblade у Guide

5 декабря 2026 года LabCycle подтвердил класс 11 и экземпляр 1 в двух сессиях локального сервера с копиями одного профиля. Абсолютный XYZ `121.65559 / 299.48001 / 72.69311` совпал. В ячейке оригинального POLE `243 / 145` одна поверхность на `Y=299.48`. Штатная проверка положения приняла эту точку и отклонила контрольные высоты на 20 м ниже и выше. SHA-256 `base.apk`, трёх индексов кэша ASTC 3715 и файла `Zc_jianxiancheng.poles` совпали на обоих устройствах.

| Карта и точка | С дефектом | Рабочая отрисовка |
|---|---|---|
| Etherblade (11), дорожка у Guide | ![Чёрный грунт вокруг Guide на Windows SwiftShader](screenshots/map-acceptance/renderer/guide/windows-guide.png) | ![Трава, каменная дорожка и ограда вокруг Guide на Mesa](screenshots/map-acceptance/renderer/guide/mesa-guide-check.png) |

Оба кадра сняты в камере 2.5D после загрузки. В одном и том же участке кадра 960×540 справа внизу (`x=690…810, y=407…476`) 7 889 из 8 470 пикселей имеют RGB `0/0/0` на Windows. На Mesa таких пикселей 0. Дом, персонажи и фонари видны на обоих кадрах. После снимка в APK на Mesa роль прошла около 8 м. Сервер сохранил 10 разных положений на `Y=299.48001`. Все отрезки прошли штатную проверку поверхности POLE. [Кадр после прохода](screenshots/map-acceptance/renderer/guide/mesa-guide-walk.png) · [Координаты, хэши и результаты GLES](screenshots/map-acceptance/renderer/guide/evidence.json)

| Режим тестового эмулятора | Фактический GLES | Синтетический ASTC 8×8 sRGB |
|---|---|---|
| Windows `-gpu lavapipe` | Google SwiftShader | Чёрный, альфа 0 |
| Windows `-gpu swangle` | Google SwiftShader | Чёрный, альфа 0 |
| Windows `-gpu host` | Intel Arc 140V | Чёрный, альфа 255 |
| WSL `-gpu host` | Mesa llvmpipe | Красный и зелёный, альфа 255 |

Во всех четырёх случаях RGBA8 вернул ожидаемые красный и зелёный. GLES сообщил об отсутствии ошибок загрузки и отрисовки. Оба режима Windows `swangle` и `host` проверены синтетическим тестом. Кадр APK для этого сравнения снят в режиме Windows `lavapipe`. Приёмка грунта ведётся на Mesa с успешным контролем ASTC. Для нативного Windows остаётся подобрать пригодный рендерер и сверить траву, воду и постройки. [Приёмка переходов #15](https://github.com/CPiracy/PWMobile/issues/15) · [Рендерер Windows #40](https://github.com/CPiracy/PWMobile/issues/40)

### Грунт после подтверждения входа

Архивный кадр совпадает визуально с кадром LabCycle на фиолетовом фоне. Его сняли в Etherblade (11), экземпляр 1, у Guide на `121.65559 / 299.48001 / 72.69311`. Между `CG_ENTER_SCENE_OK` и снимком прошло 38,8 секунды. В кадре видны персонажи и часть интерфейса. Грунт и постройки ещё отсутствуют. [Архивный кадр](screenshots/map-acceptance/renderer/guide/loading/windows-reported.png)

Повторный вход в Etherblade на Mesa llvmpipe снят с сохранённой точки в 7,5 м от архивной. В серии с камерой 2.5D сервер назначил `114.97878 / 299.48001 / 69.28434` и подтвердил вход в экземпляр 1. В журнале 0 перемещений и 0 смен сцены. POLE даёт одну поверхность на `Y=299.48` в обеих точках. Контроль RGBA8 и ASTC на Mesa прошёл.

| Карта и точка | Ранний кадр после входа | Грунт и окружение после загрузки |
|---|---|---|
| Etherblade (11), у Guide, Mesa | ![Персонажи на фиолетовом фоне через 14,6 секунды](screenshots/map-acceptance/renderer/guide/loading/scene-30.png) | ![Дом, ограды, дорожка и трава через 25,2 секунды](screenshots/map-acceptance/renderer/guide/loading/scene-40.png) |
| Etherblade (11), LabChain у Guide, Mesa | ![Водная поверхность через 13,5 секунды](screenshots/map-acceptance/renderer/guide/loading/labchain-early-water.png) | ![Земля, дорожка и дом к 96,8 секунды](screenshots/inventory/labchain-table-pill-hud-before.png) |

Через 20,0 секунды после подтверждения видны вода, растения и ограды. Через 25,2 секунды появилась каменная дорожка, грунт и дом. Через 65,1 секунды они оставались видны. В контрольном участке кадра на фиолетовой стадии 20 236 из 24 633 пикселей соответствовали цвету фона. После появления грунта таких пикселей было 0. [Промежуточный кадр](screenshots/map-acceptance/renderer/guide/loading/scene-35.png) · [Кадр после стабилизации](screenshots/map-acceptance/renderer/guide/loading/scene-80.png) · [Время, координаты и измерения](screenshots/map-acceptance/renderer/guide/loading/evidence.json)

Unity записала ошибки чтения `deps_scene_block.data` и `deps_scene_single.data` за 45 секунд до назначения сцены. Причина этих сообщений и их влияние на время прорисовки остаются открытыми. Сравнение подтверждает постепенное появление геометрии, а для приёмки нужен кадр с видимым грунтом и окружением. Ранний кадр и кадр после стабилизации сохраняются отдельно. [Приёмка переходов #15](https://github.com/CPiracy/PWMobile/issues/15)

В серии LabChain сервер подтвердил тот же класс 11 и экземпляр 1 на
`121.96912 / 299.48001 / 73.05802`. В ячейке POLE `243 / 146` одна
поверхность на `Y=299.48`, точка попадает на неё. Присланный пользователем
снимок совпал с ранним кадром по всем 518 400 RGB-пикселям. Между
подтверждением сцены и поздним кадром в журнале нет перемещений, смен сцены
или изменений стадии задания. Земля в этой серии появилась между двумя
отметками. [Условия прогона LabChain](inventory.md#проверка-эффекта-в-global-17990)

## Водная поверхность в Divine Realm и классе 3553

В проверенных ресурсах у обеих точек есть водный меш с коллизией и шейдером `ZX/Water`. Луч вниз в точном X/Z пересекает его на высоте POLE с отклонением меньше сантиметра. Обычный и низкий варианты сцены дают одинаковое пересечение. Границы мешей `terrain_*` эти X/Z не покрывают.

| Класс | X / Z | Y из POLE | Y на MeshCollider | Объекты сцены | Кадр |
|---|---|---:|---:|---|---|
| 735 | 202.26 / 216.96 | 265.78 | 265.782268 | `fb_zhongmiaozhimen_Single`, GameObject 603, MeshCollider 2003, Mesh 26, треугольник 102 (63, 68, 49) | [Вода в Divine Realm](screenshots/map-acceptance/mesa/735.png) |
| 3553 | 52.98 / 349.58 | 291.46 | 291.464560 | `fb_anyingkuangchao_Single`, GameObject 866, MeshCollider 4084, Mesh 27, треугольник 57 (34, 33, 42) | [Вид 2.5D](screenshots/map-acceptance/mesa/3553.png), [вид 3D](screenshots/map-acceptance/mesa/3553-camera.png) |

В UnityFS выбрать отдельно сериализованные сцены `BuildPlayer-<имя>_Single` и `BuildPlayer-<имя>_Single_low`. Прочитать `m_Mesh` связанного MeshFilter или MeshCollider. Эти меши хранятся в `*_Single_low.sharedAssets`. Декодировать позиции и индексы треугольников через `UnityPy` и `MeshHandler`. Для каждой вершины применить масштаб, поворот и смещение по цепочке `Transform.m_Father` от меша к корню. Затем найти треугольник, содержащий X/Z точки, и интерполировать Y теми же барицентрическими весами.

На классе 735 точка попадает внутрь `BoxCollider[2013]` триггера `CopySceneCullTrigger[2448]`, который показывает верхний сектор `shangceng`. Вода находится в отдельной ветке `Scene/Water`. Класс 3553 носит имя Water Zone и входит в набор семи зон `CopyScene[709]`.

SHA-256 пакета `fb_zhongmiaozhimen_single.data` равен `1af0e21aab69a12fd522c0af3159c790ede9a33e7e83c66bb8dba02e045cb8dc`, POLE равен `9a9b14a1155ecbfc3c19d6fa7fd47a539885e44bd58f44140328df11c0880b43`. Для `fb_anyingkuangchao_single.data` и его POLE это `3f0c9412a55b959a67d6c61e4832f04bbd39406810e32737d749c9cb2a30946c` и `281e31dcb0558cc5bdb7ddacbbdb6db31b3e4da52e851081cff7bfac3d4d2337`. Игровые фазы, допуск и активация событий остаются в приёмке экземпляров. [Точки и кадры](map-evidence.md#все-30-спорных-точек-на-mesa-llvmpipe)

## Окружение Water Zone

Таблица `DarkShadowCopyscene_JD[3]` указывает `m_SceneClassID=3553` и `m_EnviromentId=232`. Строка `[6]` связывает 235 с Chaos Zone (3556). В общем `fb_anyingkuangchao_Single` объект `WeatherSystem_HUNDUN` активен и задаёт `SceneEnvironment[5294].defaultDataId=235`. `WeatherSystem_SHUI` изначально выключен и задаёт `SceneEnvironment[5337].defaultDataId=232`. В `assets/ResData/common/environment.data` профиль 232 определяет бирюзовый туман `#92E9DB` на 25–65 м, а 235 — серый `#C1C5C8` на 15–35 м.

В Global 17990 `GC_ENTER_COPY_SCENE_ENVIROMENT` (12908) передаёт `enviromentDataId` в varint-поле 1 (`Serialize` RVA `0x45E9AF4`). Обработчик по `0x58CF1BC` применяет ресурс с приоритетом 5. Сервер берёт значение из `environment_id` профиля сцены и отправляет пакет после первого успешного `CG_ENTER_SCENE_OK`. `GC_EXIT_COPY_SCENE_ENVIROMENT` (10167) без полей снимает приоритет 5 перед следующим `GC_ENTER_SCENE`. Профиль без `environment_id` продолжает использовать окружение сцены по умолчанию. [Реализация](../experiments/global_game.py), [регрессия](../experiments/test_global_game.py)

Global AppGallery 1.799.0 (17990), ASTC 3715, SwiftShader, камера 2.5D, один персонаж и экземпляр 1 во всех четырёх случаях. Сервер подтвердил `CG_ENTER_SCENE_OK` в каждом случае. Кадры сняты с одинаковым ожиданием около 15 секунд после подтверждения. X/Z всех назначений `52.98 / 349.58`.

| Назначение | Y от сервера | Профиль от сервера | Y первого движения из APK | Кадр и наблюдение |
|---|---:|---|---:|---|
| Профиль сцены по умолчанию | 291.46 | — | 291.45999 | [Серый фон и бледная поверхность](screenshots/map-acceptance/height-controls/3553/default.png) |
| Штатная точка с окружением Water | 291.46 | 232 | 291.45999 | [Бирюзовый туман, различимы рябь и силуэты](screenshots/map-acceptance/height-controls/3553/normal.png) |
| Контрольный вход на 20 м ниже | 271.46 | 232 | 291.45999 | [После коррекции APK](screenshots/map-acceptance/height-controls/3553/below.png) |
| Контрольный вход на 20 м выше | 311.46 | 232 | 291.45999 | [После коррекции APK](screenshots/map-acceptance/height-controls/3553/above.png) |

Оба контрольных входа на копии базы дали ту же высоту движения, что и штатный. Ранний кадр без модели встречается и у входа на `Y=291.46`. Для вывода о ракурсе с намеренно неправильной высоты требуется подтвердить, что клиент удерживал этот Y в момент снимка. Обычный профиль сцены с исходным POLE отвергает `271.46` и `311.46` при назначении точки, восстановлении координат и движении. Визуальный эффект окружения 232 подтверждён парой кадров на одном XYZ. Штатный вход и игровые фазы Water Zone остаются в приёмке.

### Контроль с удержанием высоты

После загрузки 3553 на отдельной копии стенда включён полёт одной тестовой роли через `GC_FLY_DATA` (10721), с `AircraftBase_JD[11]`. Затем `GC_FORCE_SETPOS` (12856) трижды назначил те же X/Z. В Global 17990 обработчик `0x58D7A1C` для пешего режима вычисляет `GetTerrainPosition`. В режиме полёта он передаёт полученный XYZ в `set_Position`. Во всех трёх кадрах использованы окружение 232 и камера 2.5D. Снимки сделаны через шесть секунд после назначения.

| Положение | Назначенный Y | Y в сообщении от APK | Кадр |
|---|---:|---:|---|
| У поверхности | 291.46 | 293.45999 после подъёма на 2 м при включении полёта | [Вода и отражения у роли](screenshots/map-acceptance/height-controls/3553/flight-normal.png) |
| Под поверхностью | 271.46 | 271.45999 при установке | [Однотонная область и нижние силуэты скал](screenshots/map-acceptance/height-controls/3553/flight-below.png) |
| Над поверхностью | 311.46 | 311.45999 при установке и после кадра при движении | [Виден контур водного меша сверху](screenshots/map-acceptance/height-controls/3553/flight-above.png) |

Сохранение позиций в эксперименте использовало штатную проверку POLE. Она отклонила обе контрольные высоты и подъём на 2 м при включении полёта. Команда удержания высоты действовала только в отдельном испытательном сервере. После кадров стенд вернул роль на штатную высоту и завершил полёт. При выходе Unity выгрузил `232_anyingkuangchao_shui`.

На основном локальном стенде проверен тот же вход на Mesa llvmpipe. APK подтвердил класс 3553. Число разных позиций при движении — 10. При заданных X/Z видны рябь воды, силуэты скал и модель роли. [Кадр из рабочего окна](screenshots/map-acceptance/height-controls/3553/mesa.png)
