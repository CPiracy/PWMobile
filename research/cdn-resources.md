# Клиентские ресурсы с CDN

Срез официальных Android-сборок на 3 декабря 2026 года. Для RU и Global сохранены все 8 584 записи четырёх каталогов профилей. Для каждой копии на диске проверены размер и MD5 из `Update.info`, `SubUpdate.info` или `PufUpdate.info`. Исходные пути `ResData/` и `Map/` сохранены внутри соответствующих пакетов. В Global ASTC взяты ресурсы всех локалей, опубликованных в `Update.info`.

| Сборка и профиль | Update | Sub | Puf | Файлов | Байт |
|---|---:|---:|---:|---:|---:|
| RU 1.781.3 ASTC | 113 | 1 117 | 281 | 1 511 | 6 911 425 892 |
| RU 1.781.3 PVRETC | 113 | 1 117 | 281 | 1 511 | 6 911 425 892 |
| Global 1.799.0 ASTC | 2 292 | 1 124 | 286 | 3 702 | 8 890 421 481 |
| Global 1.799.0 PVRETC | 450 | 1 124 | 286 | 1 860 | 7 237 781 581 |

Пять каталогов PVRETC побайтно совпадают с ASTC. Global PVRETC `Update.info` содержит 450 записей из Global ASTC с теми же путями, размерами и MD5. Всего в обоих профилях 3 850 разных пар размера и MD5 на 15 014 050 399 байт. При хранении каждого опубликованного пути отдельным файлом суммарный объём составляет 29 951 054 846 байт. Файлы версий дают `3561` для RU, `3715` для Global, `Android` для Sub и `PufRes` для Puf. [RU ASTC](https://cdn-pwm.infiplay.com/1781/res_zs/res/Android/ASTC/UpdateResPackage/Update.info), [RU PVRETC](https://cdn-pwm.infiplay.com/1781/res_zs/res/Android/PVRETC/UpdateResPackage/Update.info), [Global ASTC](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/UpdateResPackage/Update.info), [Global PVRETC](https://patch.playperfectworld.com/1799/res_zs/res/Android/PVRETC/UpdateResPackage/Update.info).

`SubUpdate.info` также перечисляет ресурсы вне Unity-манифеста. В `Map/` есть 133 файла `.poles` в RU и 138 в Global. Сцены и эти файлы сохраняются вместе с остальными записями Sub.

## Покрытие Unity-манифеста

Для сопоставления путей в `assets/ResData/ResData` из APK удалены префиксы `assets/ResData/`, `ResData/` и `ResData/sub_ResData/` из соответствующих источников. Ровно те пути, которых не хватало в APK, `Update.info` и `SubUpdate.info`, содержатся в `PufUpdate.info` обеих сборок.

| Покрытие по путям | Global | RU |
|---|---:|---:|
| Все пакеты до Puf | 33 080 / 33 366 | 32 715 / 32 996 |
| Все пакеты с Puf | 33 366 / 33 366 | 32 996 / 32 996 |
| `scene/single` и `scene/block` до Puf | 973 / 1 256 | 973 / 1 251 |
| `scene/single` и `scene/block` с Puf | 1 256 / 1 256 | 1 251 / 1 251 |
| Рекурсивное замыкание `SceneResource=23` по источникам APK / Sub / Puf | 10 / 15 / 3 | 6 / 9 / 3 |

В Global `PufferUpdateController.DoStartDownload` (`0x4CB96C0`) и в RU (`0x4C59F90`) клиент строит путь с `PufResPackage`. Индекс содержит `common/puf_deps_equip.data`, `common/puf_deps_fashion.data` и `common/puf_depstexture.data` под `ResData/sub_ResData/`. Ответы `HEAD` для всех шести файлов дали HTTP 200 и подходящий размер. Для Global три записи суммарно занимают 1 480 315 963 байта. [Global Sub](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/SubResPackage/SubUpdate.info), [Global Puf](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/PufResPackage/PufUpdate.info), [RU Sub](https://cdn-pwm.infiplay.com/1781/res_zs/res/Android/ASTC/SubResPackage/SubUpdate.info), [RU Puf](https://cdn-pwm.infiplay.com/1781/res_zs/res/Android/ASTC/PufResPackage/PufUpdate.info).

Покрытие путей позволяет проверять геометрию, зависимости и таблицы локально. Для прохождения сюжета предстоит проверить серверные спавны, обработчики квестов, правила сцен и сохранение состояния персонажа. [Данные проверенной сюжетной цепочки](world-data.md).

## CN 1.818.0

В CN APK присутствуют 32 039 из 33 314 путей его Unity-манифеста. Из 1 275 отсутствующих путей 1 135 относятся к `scene/block`, 127 к `scene/single` и 13 к `common`. Официальная сборка Xiaomi совпала с Tencent по именам, размерам в ZIP и CRC32 всех 33 512 членов. SHA-256 `AndroidManifest.xml` также совпал. Полный SHA-256 Xiaomi для этого сравнения не измерялся. [Tencent MyApp](https://sj.qq.com/appdetail/com.tencent.wmsj), [Xiaomi Game Center](https://game.xiaomi.com/game/62252517).

| Загрузчик | Рабочий хост из APK | Каналы |
|---|---|---|
| Dolphin | `download.1.919937361.cs.gcloud.qq.com` | 1432, 1701 |
| Puffer | `puffer.5.919937361.cs.gcloud.qq.com` | 2178 |

Штатные селекторы `GetDolphinUpdateUrl` и `GetPufferUpdateUrl` находятся в `classes2.dex` по `0x2D925C` и `0x2D9368`. Начальное значение `assets/VersionData/ResVersion.txt` равно `0`. `libgcloud.so` описывает URL, размер и MD5 в структуре ответа Puffer. Публичный каталог кэша не подтверждён. HTTPS к обоим хостам с текущего подключения не установился. Отдельный CDN отдал служебный `ServerCloseTip.txt` размером 56 байт. Он сохранён рядом с CN APK. [Dolphin](https://intl.gcloud.tencent.com/pages/products/dolphin.html), [Puffer](https://intl.gcloud.tencent.com/pages/products/puffer.html), [Файл CDN](http://wmydsy-ws.wmupd.com/wmydserverlist/serverlist/ServerCloseTip.txt).

Совпадение Unity `AssetBundleHash` не удостоверяет содержимое файла. Из 1 275 отсутствующих путей у девяти пакетов `empty_*.data` тот же Unity-хэш в CN, RU и Global, а CDN RU и Global для каждого из этих девяти указывает разные размер и MD5. Семь CN-путей отсутствуют в обоих других изданиях, включая `scene/block/cj_3jie_yy_deps.data`.

Свежий тест Android Emulator 37.3.10 под x86_64 с отдельным ARM64 AVD завершился до запуска гостя из-за ограничения архитектуры в штатном лаунчере. Прежний прямой запуск Android 14 ARM64 трижды дошёл до SIGSEGV в `/init`. Для получения списка докачки требуется рабочий запуск CN на ARM64 Android. [Проверка архитектуры лаунчера](https://android.googlesource.com/platform/external/qemu/+/refs/heads/emu-35-3-release/android/emulator/main-emulator.cpp#1097).

## Файлы вне трёх индексов

| Издание | Отдельный каталог рядом с APK | Результат |
|---|---|---|
| RU | `Ресурсы CDN/conf/serverlist/` | Публичный `Android_XScolla.txt` |
| Global | `Ресурсы CDN/conf/serverlist/` и `Ресурсы CDN/res_zs/skilleffectpreview/` | Публичный `Android_HW.txt`, 15 MP4 на 30 328 007 байт |
| CN | `Ресурсы CDN/wmydserverlist/serverlist/` и `Ресурсы CDN/preview/` | Публичный `ServerCloseTip.txt`, 15 MP4 на 46 640 081 байт |

Для видео подтверждены полный размер файла, структура контейнера и SHA-256. Рядом с видео сохранены контрольные суммы. Имена получены из штатной ветки `UIPreview` и таблиц `Preview` и `ProfessionConfigMix`. [Код загрузки и границы покрытия](dynamic-resources.md#другие-каналы).

## Проверка копии

В локальном каталоге профиля рядом с APK находятся `UpdateResPackage`, `SubResPackage` и `PufResPackage`. Офлайн-проверка на Python 3.11+ читает все три каталога и сверяет каждый файл по размеру и MD5. Код завершения `0` означает, что все записи подтверждены.

```sh
python experiments/verify_cdn_cache.py '/path/to/Ресурсы CDN ASTC'
```
