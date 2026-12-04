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
