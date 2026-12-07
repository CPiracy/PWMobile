# Движок перепаковки APK и источники локализации PWMobile

Проверка от 7 декабря 2026 года. Состав архивов и хэши прочитаны из локальных образцов. APK и OBB использовались на чтение. Результаты прежнего запуска на Android обозначены отдельно.

## Различия между клиентами

Для каждого издания сверены идентификатор и версия в манифесте, все файлы DEX, нативная библиотека игрового кода ARM64 и метаданные Unity. В таблице приведены первые 12 символов SHA-256 файлов. [Происхождение исходников](clients.md#скачанные-официальные-android-клиенты).

| Издание | Пакет, версия (код) | DEX, файлов | `libil2cpp.so` | `global-metadata.dat` | Контейнер стартовой `table.data` |
| --- | --- | ---: | --- | --- | --- |
| Global Google Play / APKCube | `com.pwrd.pwm`, 1.799.0 (252) | 6 | `63f4b9e943c1` | `bd9bf1e227e8` | `patch.obb` |
| Global AppGallery | `com.pwrd.pwm`, 1.799.0 (17990) | 6 | `73e7165c0e4f` | `bd9bf1e227e8` | APK |
| RU INFIPLAY | `com.pwrd.pwmru`, 1.781.3 (1010) | 6 | `babe1f3b2a48` | `ba224dbf9711` | APK |
| RU APKCube | `com.pwrd.pwmru`, 1.781.3 (1033) | 6 | `063ce4322410` | `ba224dbf9711` | `patch.obb` |
| VNG APKCube | `com.gs5.pw`, 1.781.0 (3506) | 6 | `719c8a179e5a` | `b1b9ec2f5520` | `main.obb` |
| JP APKCube | `com.zlongame.jp.wmsj`, 1.781.0 (281) | 4 | `52a8a5ac8a56` | `39c7f800462c` | `patch.obb` |
| TW APKCube | `tw.com.iwplay.pwm`, 1.799.10 (239) | 4 | `7ca5f68407d2` | `d727b2aaa0d4` | `main.obb` |
| CN Tencent | `com.tencent.wmsj`, 1.818.0 (18180) | 3 | `8ffb26793f46` | `aa31e3c079bf` | APK |

APK Global из APKCube целиком совпал с `base.apk` из Google Play. У всех остальных строк полный набор DEX и ARM64 `libil2cpp.so` различаются. У двух Global совпали `global-metadata.dat`, `ScriptingAssemblies.json`, ARM64 `libunity.so` и стартовая `table.data`. У двух RU совпали метаданные, список сборок Unity и ARM64 `libunity.so`, а стартовые таблицы различаются. Разные хэши показывают различие сборок. Совместимость с игровым сервером определяется протоколом. Например, у Global, RU и материкового Tencent один запрос пополнения имеет разные ID. [Сравнение протокола](cdn-resources.md#платёжная-ветка-материкового-tencent).

Во всех пяти проверенных XAPK лежит по одному APK. У Global, RU и JP есть `main.obb` и `patch.obb`. У VNG есть только `main.obb`. В TW путь к `main.obb` записан трижды с одинаковыми размером и CRC32. Для поиска стартовых ресурсов надёжнее проверять наличие `assets/ResData/common/table.data`, поскольку название OBB зависит от канала.

## Что брать для одной локализованной сборки

1. **База клиента** — Global из Google Play с собственными стартовыми файлами. Без внешнего OBB и встроенных стартовых файлов этот APK останавливался до CDN. В проверенной отдельной сборке 32 881 файл из `patch.obb` добавили под `assets/`. Она установилась одним APK, получила 65 файлов стартового обновления с Global CDN и открыла экран входа. Файлы основного OBB Global присутствуют в его опубликованных индексах. [Чистый запуск и состав](cdn-resources.md#apk-google-play-со-встроенным-patchobb).
2. **Донор перевода** — его CDN и языковые ресурсы. Если известны рабочие адрес, ветка, индексы и профиль текстур, для получения опубликованных файлов отдельный APK донора не требуется. APK полезен для установления версии, канала, адресов и относительных путей. OBB или встроенные ресурсы донора нужны, если требуемый текст или ресурс отсутствует в его CDN. В Global стартовая `table.data` содержит базовые тексты. Штатные языковые оверлеи Global приходят с CDN как `ResData/<код>/Table/*_JD.txt`. [Схема локализации Global](global-locales.md) · [Адреса из APK](apk-endpoints.md#реестр-маршрутов).
3. **Слияние переводов** — перенос строк по ID в схемы таблиц выбранного Global, плюс нужные шрифты и ресурсы интерфейса. В русском `StrDictionary_JD.txt` 60 171 ID совпадает с Global, а у семи общих таблиц различаются определения колонок. У Global уже есть внутренняя запись `Assets_RU`, а производственный список миров и CDN штатно русский язык не включают. Первую проверку RU можно провести своим списком языков и отдельным оверлеем из CDN. Нужно проверить значения ID, подстановки, шрифты и видимость языка в живом клиенте. [Сверка русских таблиц](global-locales.md#сопоставление-русских-и-глобальных-таблиц).

Слияние split APK применяется к частям одной установки, например основному APK и APK ресурсов для языка или архитектуры. Перенос переводов между изданиями выполняется на уровне ресурсов. Для текущих XAPK операция объединения split APK не требуется. [Формат Android App Bundle](https://developer.android.com/guide/app-bundle/app-bundle-format).

## Сравнение движков перепаковки

| Инструмент | Возможности для PWMobile | Практическое ограничение |
| --- | --- | --- |
| **Morphe Patcher / Desktop** | Модульные правила на Kotlin для DEX, Android-ресурсов и файлов. Поддерживает включение нового кода из предварительно собранного DEX. Desktop CLI объединяет split APK, выравнивает и подписывает результат. При ошибке патча по умолчанию останавливается. [Патчер](https://github.com/MorpheApp/morphe-patcher) · [CLI](https://github.com/MorpheApp/morphe-desktop/blob/main/docs/documentation.md) | Для PWMobile нужны правила переноса OBB, настройки CDN и подключения нового экрана. Новый Android-экран можно добавить как расширение. Для окна внутри Unity требуется отдельная работа с кодом и ресурсами игры. [Расширения DEX](https://github.com/MorpheApp/morphe-patcher/blob/main/docs/2_2_patch_anatomy.md#-extensions) |
| **ReVanced Patcher / CLI** | Та же базовая модель Kotlin-патчей для DEX, манифеста, ресурсов и файлов. CLI собирает и подписывает APK. [Патчер](https://github.com/ReVanced/revanced-patcher) · [CLI](https://github.com/ReVanced/revanced-cli) | В просмотренной версии CLI отдельный патч может завершиться ошибкой, после чего CLI сохранит APK и вернёт `0`. При автоматизации нужно проверять применение обязательных правок. [Код CLI](https://github.com/ReVanced/revanced-cli/blob/main/src/main/kotlin/app/revanced/cli/command/PatchCommand.kt#L343-L400) |
| **APKEditor / ARSCLib** | Самостоятельный Java-инструмент с правкой бинарного манифеста и таблицы ресурсов, сборкой smali и объединением split APK. Подходит для варианта, ограниченного CDN, манифестом и переносом файлов. [APKEditor](https://github.com/REAndroid/APKEditor/blob/master/README.md) · [ARSCLib](https://github.com/REAndroid/ARSCLib) | При нескольких связанных правках и новом коде организовать правила, их зависимости и подпись нужно в своей сборке. |
| **DTL-X** | Python-утилита запускает APKEditor или Apktool, поддерживает архивы с правилами добавления и удаления файлов и обработки классов. [Формат патчей](https://github.com/Gameye98/DTL-X/blob/master/README_PATCH.md) · [Сборки DTL-X](https://github.com/Gameye98/DTL-X/releases) | OBB-режим запрашивает путь интерактивно, вкладывает архив и дописывает код распаковки в каталог OBB при запуске. Для проверенной раскладки Global файлы переносились прямо в `assets/` и читались оттуда. [Реализация DTL-X](https://github.com/Gameye98/DTL-X/blob/master/dtlx.py#L1582) |
| **Apktool / DexPatcher** | Apktool декодирует ресурсы и smali и собирает обратно. У DexPatcher есть патчи на Java и Gradle-интеграция для APK. [Apktool](https://apktool.org/docs/2.x/faq/) · [DexPatcher Gradle](https://github.com/DexPatcher/dexpatcher-gradle) | У Apktool автоматизацию правок и подпись нужно добавить отдельно. Для текущей среды сборки совместимость DexPatcher требует отдельной проверки. |

Morphe вырос из ReVanced и имеет свою экосистему пакетов `.mpp`. Для него есть Adobo с правилами Firebase Analytics, Performance и метрик WebView, а также набор Kondratjev с отключением отдельных компонентов и вызовов аналитики. У последнего для Crashlytics есть флаг сбора, покрытие всех каналов отправки на Global требует проверки. [Происхождение Morphe](https://github.com/MorpheApp/morphe-patcher) · [Adobo](https://github.com/jkennethcarino/adobo/blob/main/PATCHES.md) · [Правила Kondratjev](https://github.com/kondratjev/morphe-patches/blob/main/patches/src/main/kotlin/app/morphe/patches/all/analytics/DisableAnalyticsPatch.kt).

На момент проверки у ReVanced Patcher было 3 565 звёзд, у Morphe Patcher — 281. У менеджеров было 30 354 и 11 275 звёзд соответственно. Это сравнение видимости на GitHub. [ReVanced Patcher](https://github.com/ReVanced/revanced-patcher) · [Morphe Patcher](https://github.com/MorpheApp/morphe-patcher) · [ReVanced Manager](https://github.com/ReVanced/revanced-manager) · [Morphe Manager](https://github.com/MorpheApp/morphe-manager).

Для пробы полного набора правок первый кандидат — **Morphe Desktop и один Kotlin-пакет PWMobile**. Строгая остановка при сбое обязательного патча здесь важнее объединения split APK. Python и отдельная оболочка для этого профиля необязательны. Готовый CLI запускается на Java. Если первая версия ограничится встраиванием ресурсов и заменой URL, достаточно проверить этот объём без переноса существующего CLI на Kotlin.

## Граница проверки

Проверены состав и отпечатки APK и OBB, исходники инструментария и прежние результаты запуска Global. Новый прогон Morphe на полном Global со встроенным OBB оставлен отдельным этапом. Для сравнения движков его критерии — чистая установка, проверка SHA-256 встроенной `table.data`, старт с собственным списком миров и первый запрос к нашему CDN. Для переноса RU отдельный критерий — выбор языка и чтение русского оверлея со штатным кодом Global.
