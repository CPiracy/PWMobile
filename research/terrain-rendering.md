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

## Водная поверхность в Divine Realm и классе 3553

В проверенных ресурсах у обеих точек есть водный меш с коллизией и шейдером `ZX/Water`. Луч вниз в точном X/Z пересекает его на высоте POLE с отклонением меньше сантиметра. Обычный и низкий варианты сцены дают одинаковое пересечение. Границы мешей `terrain_*` эти X/Z не покрывают.

| Класс | X / Z | Y из POLE | Y на MeshCollider | Объекты сцены | Кадр |
|---|---|---:|---:|---|---|
| 735 | 202.26 / 216.96 | 265.78 | 265.782268 | `fb_zhongmiaozhimen_Single`, GameObject 603, MeshCollider 2003, Mesh 26, треугольник 102 (63, 68, 49) | [Вода в Divine Realm](screenshots/map-acceptance/mesa/735.png) |
| 3553 | 52.98 / 349.58 | 291.46 | 291.464560 | `fb_anyingkuangchao_Single`, GameObject 866, MeshCollider 4084, Mesh 27, треугольник 57 (34, 33, 42) | [Вид 2.5D](screenshots/map-acceptance/mesa/3553.png), [вид 3D](screenshots/map-acceptance/mesa/3553-camera.png) |

В UnityFS выбрать отдельно сериализованные сцены `BuildPlayer-<имя>_Single` и `BuildPlayer-<имя>_Single_low`. Прочитать `m_Mesh` связанного MeshFilter или MeshCollider. Эти меши хранятся в `*_Single_low.sharedAssets`. Декодировать позиции и индексы треугольников через `UnityPy` и `MeshHandler`. Для каждой вершины применить масштаб, поворот и смещение по цепочке `Transform.m_Father` от меша к корню. Затем найти треугольник, содержащий X/Z точки, и интерполировать Y теми же барицентрическими весами.

На классе 735 точка попадает внутрь `BoxCollider[2013]` триггера `CopySceneCullTrigger[2448]`, который показывает верхний сектор `shangceng`. Вода находится в отдельной ветке `Scene/Water`. Класс 3553 носит имя Water Zone и входит в набор семи зон `CopyScene[709]`.

SHA-256 пакета `fb_zhongmiaozhimen_single.data` равен `1af0e21aab69a12fd522c0af3159c790ede9a33e7e83c66bb8dba02e045cb8dc`, POLE равен `9a9b14a1155ecbfc3c19d6fa7fd47a539885e44bd58f44140328df11c0880b43`. Для `fb_anyingkuangchao_single.data` и его POLE это `3f0c9412a55b959a67d6c61e4832f04bbd39406810e32737d749c9cb2a30946c` и `281e31dcb0558cc5bdb7ddacbbdb6db31b3e4da52e851081cff7bfac3d4d2337`. Игровые фазы, допуск и активация событий остаются в приёмке экземпляров. [Точки и кадры](map-evidence.md#все-30-спорных-точек-на-mesa-llvmpipe)
