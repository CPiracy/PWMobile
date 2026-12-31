# Клиентские ресурсы с CDN

[Единый реестр маршрутов APK и параметров CDN](apk-endpoints.md).

Срез официальных Android-сборок на 3 декабря 2026 года. Для RU и Global сохранены все 8 584 записи четырёх каталогов профилей, для CN все 2 034 записи трёх индексов. Для каждой сохранённой записи проверены размер и MD5 из соответствующего индекса. В Global ASTC взяты ресурсы всех локалей, опубликованных в `Update.info`.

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

Штатные селекторы `GetDolphinUpdateUrl` и `GetPufferUpdateUrl` находятся в `classes2.dex` по `0x2D925C` и `0x2D9368`. Начальное значение `assets/VersionData/ResVersion.txt` равно `0`. `libgcloud.so` описывает URL, размер и MD5 в структуре ответа Puffer. Отдельный CDN отдал служебный `ServerCloseTip.txt` размером 56 байт. [Dolphin](https://intl.gcloud.tencent.com/pages/products/dolphin.html), [Puffer](https://intl.gcloud.tencent.com/pages/products/puffer.html), [Файл CDN](http://wmydsy-ws.wmupd.com/wmydserverlist/serverlist/ServerCloseTip.txt).

Штатный запуск на ARM64 Android 16 получил обновление Dolphin `1.818.0.75` по каналу ASTC `1432` до входа. Снимок лежит рядом с APK в `Ресурсы CDN/Android ASTC 1.818.0.75`. Для 246 файлов выгрузки подтверждено совпадение SHA-256 между телефоном и ПК. Размер и MD5 всех 239 записей `Update.info` подтверждены. [Прогон на телефоне](cn-startup.md#запуск-на-физическом-телефоне).

| Объект `filelist.json` | Размер | MD5 |
|---|---:|---|
| `919937361_1432_1.818.0.75_20261202172040_1390412874_cures.ifs` | 59 814 463 | `029c700bd5fa409173375c2ee8d7b39b` |
| `919937361_1432_1.818.0.75_20261202172040_1390412874_cures.ifs.cures` | 172 185 | `963098452b515c4702377defdaac219f` |

Оба объекта загружены по HTTPS-адресам `bkurl` и `bkcurl` на `down.qq.com` и сверены по размеру и MD5. Оригиналы сохранены в `Dolphin-CDN`. До входа Puffer создал служебный `puffer_res.eifs` с пустой картой загрузки.

После входа через WeChat Dolphin загрузил канал `1701`, ревизию `1.818.0.1`, и положил `SubUpdate.info` и `PufUpdate.info` во внешние файлы приложения. Puffer начал загрузку на экране создания персонажа. [Порядок штатной докачки](cn-startup.md#после-входа-через-wechat).

В релизной CN-сборке оба селектора текстур используют Dolphin `1432` и Sub `1701`. Методы по `0x4305c8c` и `0x4302d44` проверяют поддержку ASTC, значения ASTC и PVRETC из `resources.arsc` совпадают. Puffer выбирает канал `2178` и основной канал `1432` в `PufferUpdateController.GetConfig`. Физический прогон выполнен с ASTC.

| Индекс CN | Источник | Файлов | Байтов ресурсов |
|---|---|---:|---:|
| `Update.info` | Dolphin 1432, `1.818.0.75` | 239 | 70 727 246 |
| `SubUpdate.info` | Dolphin 1701, `1.818.0.1` | 1 413 | 4 337 416 762 |
| `PufUpdate.info` | Puffer 2178 | 382 | 4 375 443 895 |
| Всего | ASTC, Android | 2 034 | 8 783 587 903 |

Dolphin 1701 выгружен через ADB в `SubResPackage`. Все 1 413 файлов сверены по размеру и MD5 из `SubUpdate.info`. В `Dolphin-CDN/1701` дополнительно сохранены исходный `filelist.json`, основной CDN-объект IFS размером 3 827 583 391 байт (MD5 `cf523b620e185c975be94bbe3be507c6`), его оболочка `.cures` размером 8 034 658 байт (MD5 `e163670e847fd4f8d2029128dfa8a787`) и служебный `.res` с телефона.

Все 382 файла из `PufUpdate.info` выгружены в `PufResPackage` и сверены по размеру и MD5. Там же сохранено конечное состояние `puffer_res.eifs`. Для восьми крупных файлов Sub и двух крупных файлов Puffer полные MD5 дополнительно сверены между телефоном и ПК.

Вместе с APK три индекса покрывают все 33 314 Unity-имён и все цели из 66 715 ссылок на зависимости. `SubUpdate.info` закрывает 986 из 1 275 путей, отсутствующих в APK, `PufUpdate.info` закрывает остальные 289. Все 382 пути из обеих таблиц `PufferFilesSetting` перечислены в индексе Puffer.

Совпадение Unity `AssetBundleHash` не удостоверяет содержимое файла. Из 1 275 отсутствующих путей у девяти пакетов `empty_*.data` тот же Unity-хэш в CN, RU и Global, а CDN RU и Global для каждого из этих девяти указывает разные размер и MD5. Семь CN-путей отсутствуют в обоих других изданиях, включая `scene/block/cj_3jie_yy_deps.data`.

Свежий тест Android Emulator 37.3.10 под x86_64 с отдельным ARM64 AVD завершился до запуска гостя из-за ограничения архитектуры в штатном лаунчере. Прежний прямой запуск Android 14 ARM64 трижды дошёл до SIGSEGV в `/init`. Для получения списка докачки требуется рабочий запуск CN на ARM64 Android. [Проверка архитектуры лаунчера](https://android.googlesource.com/platform/external/qemu/+/refs/heads/emu-35-3-release/android/emulator/main-emulator.cpp#1097).

## Файлы вне трёх индексов

| Издание | Отдельный каталог рядом с APK | Результат |
|---|---|---|
| RU | `Ресурсы CDN/conf/serverlist/` | Публичный `Android_XScolla.txt` |
| Global | `Ресурсы CDN/conf/serverlist/` и `Ресурсы CDN/res_zs/skilleffectpreview/` | Публичный `Android_HW.txt`, 15 MP4 на 30 328 007 байт |
| CN | `Ресурсы CDN/wmydserverlist/serverlist/` и `Ресурсы CDN/preview/` | Публичный `ServerCloseTip.txt`, 15 MP4 на 46 640 081 байт |

Для видео подтверждены полный размер файла, структура контейнера и SHA-256. Рядом с видео сохранены контрольные суммы. Имена получены из штатной ветки `UIPreview` и таблиц `Preview` и `ProfessionConfigMix`. [Код загрузки и границы покрытия](dynamic-resources.md#другие-каналы).

## Сверка отдельного канала Google Play

4 декабря официальный Global из Google Play (`com.pwrd.pwm`, 1.799.0, `versionCode=252`) сохранён рядом с другими изданиями. `adb shell pm path com.pwrd.pwm` вернул один APK. Два OBB прочитаны из `Android/obb/com.pwrd.pwm`. Размеры и SHA-256 повторно проверены в папке назначения. [Карточка Global](https://play.google.com/store/apps/details?id=com.pwrd.pwm), [файлы и хэши](clients.md#скачанные-официальные-android-клиенты).

| Наблюдение | Google Play 1.799.0 (252) |
|---|---|
| Встроенный кэш | OBB содержит 976 файлов `ResData`, совпавших по размеру и MD5 с обоими индексами Sub AppGallery |
| Штатная докачка | Физический ARM64 Android получил обновление с `patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/`, сохранил ревизию 3715 и запросил `SubUpdate.info` по тому же префиксу |
| Список миров | Google Play получает `conf/serverlist/Android_ZS.txt`. AppGallery использует `Android_HW.txt`. Новый список `NewServerList_ZS.txt` общий |
| HMS Core | На телефоне без `com.huawei.hwid` не появлялся во время первого обновления, гостевого входа и перехода к экрану персонажей. Экран попросил докачать `2002282 KB` до создания роли. Вход в мир этой сборкой ещё не проверялся |
| Сверка ресурса | По путям, размерам и MD5 совпали все 5 562 записи шести индексов Update, Sub и Puffer для ASTC и PVRETC. Ревизия Update в обоих профилях 3715 |

Размер `2002282 KB` равен округлённой вверх сумме индекса Sub за вычетом 975 совпавших тел из `main.obb`: расчёт оставляет `texture.data` в требуемой докачке. Проверка полного входа должна показать, как клиент применяет эту запись. [Update ASTC](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/UpdateResPackage/Update.info), [Sub ASTC](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/SubResPackage/SubUpdate.info), [список миров Google Play](https://patch.playperfectworld.com/1799/conf/serverlist/Android_ZS.txt).

Отдельный снимок Google Play получен напрямую с официального CDN. Среди записей обоих профилей 3 356 различных тел. Совпадающие тела продублированы внутри снимка по путям обоих индексов. Итоговая независимая проверка по размеру и MD5 завершилась без ошибок.

| Каталог Google Play | Update | Sub | Puffer | Проверено файлов | Байт по путям |
|---|---:|---:|---:|---:|---:|
| `Ресурсы CDN ASTC` | 2 292 | 1 124 | 286 | 3 702 | 8 890 421 481 |
| `Ресурсы CDN PVRETC` | 450 | 1 124 | 286 | 1 860 | 7 237 781 581 |

В `Ресурсы CDN` сохранены `Android_ZS.txt`, `NewServerList_ZS.txt`, объявления на семи языках, обе выдачи `config.txt` и 15 проверенных MP4. [Уведомление EN](https://patch.playperfectworld.com/1799/res_zs/notice_EN/Android_Notice/Android_Notice.txt), [пример видео](https://patch.playperfectworld.com/1799/res_zs/skilleffectpreview/Preview_YYJL_wuxia.mp4).

### Холодный запуск Google Play без OBB

В отдельном Windows Android 14 проверен Global 1.799.0 (252) из Google Play. В тестовом APK изменён только адрес CDN в `resources.arsc` и обновлена подпись. Перед запуском подтверждены отсутствие пользовательского кэша, OBB и Play Store. Google Play Services оставались установленными. Тестовый HTTP CDN был доступен внутри стенда.

Android установил APK без OBB. Unity остановилась на `Load Assetbundle Fail!!! No Table Assetbundle` до первого обращения к CDN. После добавления только оригинального `patch.252.com.pwrd.pwm.obb` клиент получил с локального CDN `ResVersion.txt` и `Update.info`, предложил обновление на 76 003 КиБ и после подтверждения получил 65 файлов обновления с HTTP 200. Android записал ревизию 3715. В журнале PlayCore отметил отсутствие Play Store. Прогон завершён после начального обновления, проверка входа в мир впереди.

`main.obb` содержит 976 файлов `ResData`, совпавших с Sub по размеру и MD5. У `patch.obb` совпали 32 881 из 32 882 файлов по пути, размеру и CRC с APK AppGallery. Различается служебный `unity_obb_guid`. В APK Google Play совпадений по тем же критериям нет. Для варианта поставки одним APK требуется проверить, какие стартовые файлы игра может читать прямо из APK и какой минимум нужен до подключения к CDN. [Состав исходных архивов](clients.md#скачанные-официальные-android-клиенты) · [Механизм OBB Google Play](https://developer.android.com/google/play/expansion-files)

### APK Google Play со встроенным `patch.obb`

Для опыта использованы `base.apk` и `patch.252.com.pwrd.pwm.obb` из Global 1.799.0 (252). AppGallery 1.799.0 служил образцом расположения ресурсов. [Исходные файлы и хэши](clients.md#скачанные-официальные-android-клиенты).

| Источник | Наблюдение |
|---|---|
| `base.apk` из Google Play | 1 387 записей полезной нагрузки, включая 20 файлов в `assets/bin/Data`. Каталог `assets/ResData` отсутствует |
| `patch.obb` из Google Play | 32 881 файл в `assets/`, включая стартовый `assets/ResData/common/table.data`. Все эти файлы совпали с APK AppGallery по пути, размеру и CRC. SHA-256 стартовой таблицы в обоих архивах `4d12c20d6b4e756674bac47fd61ec74c1bd617a1f857adb51cf5cdee80774c7b` |
| `main.obb` из Google Play | 976 файлов `ResData` присутствуют в Sub CDN по размеру и MD5. Остальные две записи содержат служебный `unity_obb_guid` |

1. Из `base.apk` взять полезную нагрузку. Из `patch.obb` добавить все записи под `assets/` с исходными путями и методами сжатия. Пересечений путей между ними нет. Корневой маркер Unity остаётся за пределами APK.
2. Записать ZIP32, выровнять через `zipalign -P 16 -f 4` и подписать лабораторным ключом. `apksigner verify --verbose` подтвердил схемы v1, v2 и v3. Для заявленного `minSdk=23` требуется v1.
3. Сверить оглавление итогового APK с обоими исходниками. На выходе подтверждены все 34 268 записей полезной нагрузки по пути, размеру и CRC, побайтовое совпадение `AndroidManifest.xml` и `resources.arsc` с исходным APK и SHA-256 встроенной таблицы. APK сохранил оригинальный адрес и путь к Global CDN. [Адреса из APK](apk-endpoints.md#реестр-маршрутов).

Опытный APK занял 1 930 178 674 байта. SHA-256 `7fc29ef158447f488c60098fc4deecd43e30afdfc5ce431efda4ece8887e290f`.

7 декабря отдельный Windows-эмулятор Android 14 установил APK одним файлом. Перед холодным запуском удалены данные тестового приложения, оба внешних OBB отсутствовали, Play Store был отключён, Play Services были включены. После заставки клиент получил `Update.info` по HTTPS с официального Global CDN. SHA-256 промежуточного индекса совпал с ответом CDN. Клиент предложил стартовую загрузку на 76 003 КиБ и после подтверждения сохранил 65 файлов общим размером 77 826 811 байт. Все 65 сверены по размеру и MD5 с применённым индексом. Клиент записал ревизию 3715 и показал экран входа. Проверка охватывает холодный запуск и начальное обновление. Авторизация и дальнейшая докачка Sub и Puffer остаются отдельными проверками. [Индекс ASTC](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/UpdateResPackage/Update.info).

Стартовая таблица уже содержит базовые игровые тексты. Языковые оверлеи `ResData/<код>/Table/*_JD.txt` приходят при обновлении с CDN. Локали Android из `resources.arsc` относятся к оболочке и SDK. [Игровые локали Global](global-locales.md).

#### SDK магазинов в региональных APK

Сверены определения классов во всех DEX-файлах. Для архивов APKCube читались внутренние APK напрямую, без извлечения OBB.

| Издание | Google Sign-In / Billing | Play Services / Play Core / Firebase | Huawei Account Kit / IAP | Другие найденные SDK |
|---|---|---|---|---|
| Global 1.799.0 · Google Play | Да / да | Да / да / да | Нет / нет | WeChat |
| Global 1.799.0 · AppGallery | Да / да | Да / да / да | Да / да | WeChat |
| RU 1.781.3 · Google Play и INFIPLAY | Да / да | Да / да / да | Нет / нет | WeChat |
| VNG 1.781.0 · APKCube | Да / да | Да / да / да | Нет / нет | — |
| JP 1.781.0 · APKCube | Да / да | Да / нет / да | Нет / нет | Zlong |
| CN 1.818.0 · Tencent MyApp | Нет / нет | Нет / нет / нет | Нет / нет | QQ, WeChat, Tencent Midas |

В Global Google Play и обоих RU APK есть по 17 классов в пространстве имён Huawei HMS, а в AppGallery Global их 903, включая проверенные API доступности HMS, входа и покупок. Отдельный тайваньский APK в этой сверке отсутствует. Наличие класса подтверждает состав APK. Использование конкретного SDK нужно проверять отдельно.

В журнале запуска Global видны автоматическая инициализация Firebase Crashlytics и Sessions, проверка доступности Play Store библиотекой Play Core и попытка подключения Google Billing. При отключённом Play Store Billing вернул код `3` (`Billing service unavailable on device`). Отдельный вариант с физически удалёнными Google SDK следует проверять при включённых Play Store и Play Services на устройстве.

#### Mall и пополнение Gold Ingots

YuanBao отображается в Global как Gold Ingots. Это премиальная игровая валюта. В Mall клиент отправляет покупку за существующий остаток по игровому TCP. Сервер уже списывает YuanBao и выдаёт предмет в одной транзакции. В штатном APK покупка Guild Speaker за 30 YuanBao и сохранение после повторного входа подтверждены. [Прогон Mall](ui-acceptance.md#обычная-витрина-mall).

`Recharge` открывает витрину покупок YuanBao за реальные деньги. Клиент читает предложения из `RechargeNew`. После положительного ответа сервера для обычного товара клиент вызывает `PlatformHelper.MakePay` и передаёт оплату в SDK. В локальном прототипе проверено открытие каталога. Платёж и зачисление остаются открытыми. [Разбор Recharge](bug-evidence.md#пополнение-и-отображение-stats).

![Вкладка Recharge справа от каталога Gold Ingots](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/mall/windows-recharge-catalog.png?raw=true)

![Предложение пополнения при нулевом балансе в Mall](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/mall/windows-guild-speaker-insufficient.png?raw=true)

| Сценарий | Результат и граница проверки |
|---|---|
| Библиотека Billing присутствует, Play Store отключён | При запуске зафиксирован отказ подключения. Текст сообщения после выбора платного пакета остаётся для проверки |
| Google SDK удалены из APK, Play Store и Play Services включены | Отдельный эксперимент. При отключении пополнения нужно проверить вкладку `Recharge` и приглашение пополнить баланс после отказа в Mall. Серверный флаг уже позволяет закрыть каталог, однако в одном из проверенных сценариев вход в пополнение остаётся видимым и показывает сообщение о недоступности |

Для минимальной сборки локальный сервер оставляет `recharge_catalog` выключенным по умолчанию. Это закрывает платёжный маршрут через `Recharge` и сохраняет покупки Mall за уже начисленный YuanBao. Billing по-прежнему инициализируется при запуске, ещё до входа в игровой мир. Если понадобится скрыть саму вкладку и подсказку пополнения, их видимость проверяется в APK отдельно. Собственный платёжный маршрут потребует отдельной проверки подтверждения и однократного зачисления.

После сверки повторно прошли два TCP-теста покупки и сохранения в Mall и тест явного включения каталога Recharge.

#### Нажатие Recharge на локальном сервере

7 декабря Global 1.799.0 (252) вошёл в Local Lab на Android 14. Google Play Store и Google Play Services были установлены и включены, на тестовом Android не было аккаунтов Google. Манифест и DEX в APK совпали с оригиналом Google Play. Для входа изменены только CDN и флаг диагностического режима в ресурсах, а APK подписан лабораторным ключом.

При включённом `--game-recharge-catalog` открылась вкладка Recharge. Нажатие на пакет из 60 Gold Ingots с ценой $0,99 отправило в наш игровой TCP запрос `12151` с `producttype=0`, `productid=8` и `productnum=1`. Сервер подтвердил доступность каталога сообщением `10289`. Обработки `12151` и ответа `12175` в текущем прототипе нет. После нажатия каталог остался открыт, касса Play не открылась, баланс сохранился на 30 Gold Ingots. В SQLite записи о зачислении нет.

11 декабря на RTX в Global 17990 / ASTC 3715 повторили выбор пакета
и проверили закрытие панели. За один тап по **60 Gold Ingots** за
$0,99 сервер получил одно сообщение `12151` длиной шесть байт.
`12175` в журнале нет. Unity сохранила фокус, окно оплаты не открывалось.
**X** вернула в HUD. При повторном открытии видны те же восемь предложений
и остатки. SQLite сохранила все четыре баланса и прежнюю квитанцию
тестового ваучера. Закрытие панели завершает этот сценарий интерфейса.
Отмена заказа остаётся отдельной проверкой локального провайдера.
[После выбора](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/recharge/rtx-20261211/package-selected.png) ·
[После закрытия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/recharge/rtx-20261211/closed.png) ·
[Повторное открытие](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/recharge/rtx-20261211/reopened.png) ·
[Журнал и состояние кошелька](screenshots/recharge/rtx-20261211/acceptance.json)

В базовом обработчике Global 17990 для `12175` поле `result`
читается по смещению `0x11` (`0x590A6A4`). При `result=false`
переход `0x590A6A8 → 0x590AA6C` сразу завершает обработчик.
В этой ветке нет вызова кассы и сообщения об отказе в интерфейсе.
Это статический результат для встроенного кода. Перед ним есть
ветка ILFix, поведение загруженного переопределения не проверено.
Для видимого отказа на локальном стенде нужен отдельный подтверждённый
клиентский сигнал. [Тестовые пополнения #19](https://github.com/CPiracy/PWMobile/issues/19)

В этом профиле Billing при запуске сообщил о недоступности, хотя оба системных пакета Google были включены. В журнале после нажатия отсутствовал вызов оплаты. Отдельная проверка полного платёжного сценария потребовала бы ответа `12175`, который у штатного клиента запускает SDK оплаты. Основание для вывода о текущем сервере — полученный игровой запрос, отсутствие ответа и состояние клиента. [Обработчик каталога](../prototype/src/pwm/game/global_game.py#L967) · [Разбор клиентского вызова](bug-evidence.md#пополнение-и-отображение-stats).

![Recharge после выбора пакета на локальном сервере](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/mall/windows-recharge-local-after-press.png?raw=true)

#### Платёжная ветка материкового Tencent

В APK Tencent MyApp 1.818.0 метод `SDKService.payMidas` вызывает `APMidasPayAPI.launchPay` с запросом пополнения валюты, покупки товара или подписки. В `classes2.dex` также есть `initMidas` и `fetchMidas`, а в манифесте зарегистрированы активности Midas, WeChat Pay и QQ Wallet. В Unity найдены `PlatformHelper.PayMidas` и обработчик ответа на пополнение. Это подтверждает клиентскую интеграцию. Оплату, доступность каждого способа и подтверждение заказа на сервере этой игры не проверяли.

| Запрос `CG_REQUEST_RECHARGE` | ID в проверенной версии |
|---|---:|
| Global 1.799.0 (252) | 12151 |
| RU 1.781.3 | 12626 |
| Tencent CN 1.818.0 | 11425 |

В Global и CN совпали имена полей `producttype`, `productid`, `productnum` и `param`. ID Global и CN прочитаны в ветках `GetMessageID`, ID RU взят из перечисления `MessageID`. Для общего сервера можно декодировать игровые пакеты по версии клиента и сводить их к одной операции пополнения. Сериализацию и ответы CN предстоит сверить отдельно. У платёжных SDK свои данные заказа и способы подтверждения. В исходниках Tencent Midas также разделены получение данных заказа на сервере и запуск платёжного интерфейса. [Документация Tencent Midas](https://mc.qcloudimg.com/static/qc_doc/2b53b2f2994504156d65893b3aeedc3f/14820.pdf#page=38).

#### Опыт с удалением Google SDK

Из отдельной лабораторной копии Google Play Global удалены 5 150 классов из трёх DEX-файлов, включая 197 классов Billing. Из манифеста удалены 27 связанных объявлений, из APK — четыре нативные библиотеки Crashlytics. Первая копия была отклонена при установке из-за пустого `intent` внутри `queries`. После удаления пустой записи Android установил переподписанный APK.

При включённых Play Store и Google Play Services на устройстве приложение завершилось в `GlobalApplication.onCreate` с `NoClassDefFoundError` для `FirebaseCrashlytics`. Прямой вызов идёт из логирующего адаптера `com.wpsdk.global.base.utils.o`. В шести методах этого адаптера вызов Crashlytics соседствует с обычной записью в лог WPSDK. Сбой произошёл до входа и до запроса флага Recharge. В рабочем варианте решено сохранить SDK и оставить пополнение выключенным по серверному флагу.

#### Телеметрия и отдельный Android-пакет

Переподписанный APK с исходным пакетом `com.pwrd.pwm` и исходными настройками Firebase инициализировал Crashlytics и получил настройки Firebase Sessions. В логах также есть запуск компонентов Google Analytics, Adjust, AppsFlyer и регистрация событий SDK издателя. Это наблюдение о запуске и вызовах. Тела исходящих отчётов в этом прогоне не снимались.

Crashlytics по умолчанию собирает стек сбоя, связанное состояние приложения, сведения об устройстве и идентификатор установки. Приложение может добавлять свои записи лога и ключи. Ключи и проект Firebase берутся из встроенных `google_app_id`, `project_id` и `google_api_key`. Firebase использует эти параметры для привязки данных к проекту и записи приложения. Смена Android ID сама по себе не создаёт новый проект и не меняет эти поля. [Состав данных Firebase Android](https://firebase.google.com/docs/android/play-data-disclosure) · [Конфигурация Firebase](https://firebase.google.com/docs/android/google-services-plugin-and-file).

Для установки рядом с официальной сборкой нужен отдельный Android application ID. В исходном манифесте двенадцать имён провайдеров начинаются с `com.pwrd.pwm`, а ещё один провайдер Facebook использует отдельное фиксированное имя. Скриптом можно менять поля бинарного манифеста и ресурсы, сохраняя исходные имена Java-классов. Отдельно проверяются ссылки из кода на провайдеры, собственные разрешения, путь хранения и запуск обеих установок. Google Sign-In связывает Android-клиент с именем пакета и сертификатом подписи. [Идентификатор приложения Android](https://developer.android.com/build/configure-app-module#set-application-id) · [Имена провайдеров](https://developer.android.com/guide/topics/manifest/provider-element#auth) · [Авторизация клиентов Google](https://developers.google.com/android/guides/client-auth).

#### Готовые способы отключения Google-интеграций

| Способ | Что даёт для нашей сборки |
|---|---|
| Настройки Firebase по компонентам | Автоматическая отправка Crashlytics управляется отдельно от Analytics и регистрации Cloud Messaging. Это узкие переключатели. Google Sign-In, Billing и другие SDK проверяются своими настройками. [Crashlytics](https://firebase.google.com/docs/crashlytics/android/customize-crash-reports#enable_opt-in_reporting) · [Analytics](https://firebase.google.com/docs/analytics/android/configure-data-collection) · [FCM](https://firebase.google.com/docs/cloud-messaging/android/get-started#prevent-auto-init) |
| RethinkDNS Firewall | Готовый монитор соединений приложения с возможностью блокировки. Подходит для отдельного прогона с разрешённым нашим сервером и CDN и для проверки, какие внешние подключения остаются. Правила настраиваются на устройстве. [Документация Rethink](https://docs.rethinkdns.com/firewall/) |
| Готовые патчи ReVanced для удаления GMS | Есть сторонний набор для GMS, Billing и Analytics. По его документации, Crashlytics и FCM вне покрытия. Billing может сообщать о готовности без ожидаемого обратного вызова. Для нашего APK этот набор сам по себе не закрывает найденный сбой запуска. [Описание патчей](https://github.com/hulahupjingga/revanced-patches-gms-removal#what-it-patches) |
| Apktool и инструменты DEX | Дают управляемую повторную сборку манифеста и байткода. Удаление вызовов остаётся привязано к конкретному APK и проверенной версии. [Документация Apktool](https://apktool.org/docs/2.x/cli-parameters/) |
| microG | Заменяет часть функций системных Play Services на устройстве. Сетевые обращения к Google могут остаться. Для распространяемого APK это другой сценарий эксплуатации. [microG](https://github.com/microg/GmsCore) · [Сетевые соединения microG](https://github.com/microg/GmsCore/wiki/Google-Network-Connections) |

Флаг одного SDK не удостоверяет отсутствие сетевых соединений. Для этого критерия нужно наблюдать холодный запуск, обновление, вход и работу в мире с разрешёнными адресами нашей установки.

#### Минимум по сравнению с материковым клиентом

| Задача | Global из Google Play | Материковый Tencent |
|---|---|---|
| Вход | WPSDK с Google Sign-In и другими способами | Tencent MSDK с QQ и WeChat |
| Ресурсы и игровой мир | Штатный Global CDN и игровой TCP | Dolphin/Puffer и свой игровой профиль |
| Пополнение | Игра запрашивает пополнение по TCP, затем SDK может открыть Google Billing | Игровой запрос имеет те же имена основных полей, затем клиент вызывает Tencent Midas |
| Телеметрия | В DEX есть Firebase, Adjust, AppsFlyer и Tencent Bugly | В DEX есть CrashSight. Проверенные библиотеки Firebase, Adjust и AppsFlyer отсутствуют |

Для своей установки достаточно сохранить запуск Unity, загрузку ресурсов, локальный вход и игровой TCP. Пополнение можно закрыть серверным флагом и сохранить Mall за игровую валюту. Привязка телеметрии и параллельная установка требуют собственных проверок.

## Проверка копии

В локальном каталоге профиля рядом с APK находятся `UpdateResPackage`, `SubResPackage` и `PufResPackage`. Офлайн-проверка на Python 3.11+ читает все три каталога и сверяет каждый файл по размеру и MD5. Код завершения `0` означает, что все записи подтверждены.

```sh
python experiments/verify_cdn_cache.py '/path/to/Ресурсы CDN ASTC'
```

Для выгрузки CN `Update.info` лежит в корне снимка. Режим `--cn` читает его и два добавленных пакета. Для файлов от 100 МиБ используются блоки по 16 КиБ с пропуском 10 МиБ между чтениями и с выборкой хвоста. Порог и шаг подтверждены в установленных ClientConfig JD и HJ. Обычный полный MD5 применяется к меньшим файлам и к транспортным архивам Dolphin.

```sh
python experiments/verify_cdn_cache.py --cn '/path/to/Android ASTC 1.818.0.75'
```

## Локальная раздача

`experiments/serve_resources.py` отдаёт сохранённые байты прямо из каталогов. `GET` возвращает файл, `HEAD` сообщает его размер, одиночный диапазон `Range` позволяет читать части больших бандлов, видео и IFS. Служба слушает loopback. Точное правило `--file` позволяет подставить список локального мира поверх архивного каталога. Из двух совпавших каталогов используется более длинный префикс.

При `If-Range` локальная служба возвращает весь текущий файл с кодом `200`. Для продолжения загрузки по этому условию нужен совпадающий валидатор текущей версии. Полный ответ позволяет клиенту заменить частичный файл из прежней ревизии. [RFC 9110 §13.1.5](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5)

| Путь в локальном зеркале | Каталог на диске |
|---|---|
| `/1781/res_zs/res/Android/ASTC` и `/1781/res_zs/res/Android/PVRETC` | `Ресурсы CDN ASTC` и `Ресурсы CDN PVRETC` рядом с APK RU |
| `/1799/res_zs/res/Android/ASTC` и `/1799/res_zs/res/Android/PVRETC` | Те же два профиля рядом с APK Global |
| `/1781` и `/1799` | `Ресурсы CDN` рядом с APK RU и Global, в том числе конфигурация мира и превью Global |
| `/cn/snapshot` | `Ресурсы CDN/Android ASTC 1.818.0.75` с распакованными файлами, индексами и архивами Dolphin |
| `/cn/preview` и `/cn/wmydserverlist` | Одноимённые каталоги внутри `Ресурсы CDN` рядом с APK CN |

Для воспроизведения Global назначить локальному имени сертификат и передать локальный список миров. В существующем стенде имя CDN направлено в loopback через его DNS, а обе сетевые колонки списка содержат адрес игрового приёмника.

```sh
python3 -B experiments/serve_resources.py \
  --host cdn.pwm-release-local.test --port 443 \
  --tls-cert "$cdn_chain" --tls-key "$cdn_key" \
  --mount /1799 "$global_release/Ресурсы CDN" \
  --mount /1799/res_zs/res/Android/ASTC "$global_release/Ресурсы CDN ASTC" \
  --mount /1799/res_zs/res/Android/PVRETC "$global_release/Ресурсы CDN PVRETC" \
  --file /1799/conf/serverlist/Android_HW.txt "$local_world_list" \
  --file /1799/conf/serverlist/NewServerList_ZS.txt "$empty_server_list"
```

Снимок CN доступен под указанными локальными путями. Штатному клиенту CN требуется отдельная проверка начального обмена Dolphin и Puffer. Серверный сценарий имеет собственные данные и правила для спавна, квестовых действий, боя и завершения экземпляров. [Границы готовности](server-readiness.md).

В контрольном прогоне повторно сверены размеры и MD5 всех 10 618 записей из индексов. Через локальный HTTPS получены `HEAD 200` с ожидаемым размером для 10 698 путей, включая индексы, превью, архивы Dolphin и локальные переопределения. По одному полному `GET` из каждого слоя каждого профиля дали совпадающий MD5. Начало и конец CN-архива IFS на 3 827 583 391 байт совпали с диском при чтении через `206 Partial Content`.

Global 1.799.0 при холодном старте получил `ResVersion.txt` и локальный список миров. В тестовом Android перенесены в резерв только прежние маркеры и установочные индексы Sub и Puffer. APK запросил оба исходных индекса с `Range`, получил `206` и после штатной проверки вновь записал 1 124 и 286 записей с маркерами `-1`. Кнопка `Play` открыла игровую сессию. Запросы к `UpdateResPackage/config.txt` и `Android_Notice.txt` вернули `404`. Эти два ответа зафиксированы вне индексов в том же успешном прогоне. [Игровой вход и граница проверки](client-entry.md#тестовый-запуск-без-ответа-wpsdk).
