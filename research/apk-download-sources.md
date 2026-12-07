# Источники загрузки APK и OBB

Проверка от 7 декабря 2026 года для Global (`com.pwrd.pwm`) и Gods War RU (`com.pwrd.pwmru`). Цель — получить исходные файлы для повторяемой сборки без телефона и ручной работы с ADB. Сохранённый комплект Global из Google Play использован как эталон. [Исходные файлы и хэши](clients.md#скачанные-официальные-android-клиенты) · [Повторяемая сборка](https://github.com/CPiracy/PWMobile/issues/38)

## Что удалось скачать

«Полностью» означает получение всего APK или комплекта. HTTP Range подтверждает доступ к байтам и позволяет посмотреть содержимое архива с ограниченным трафиком. Карточка показывает данные каталога на день проверки.

| Источник | Global | Gods War RU |
|---|---|---|
| Google Play на Android | Ранее полностью получены `base.apk` 1.799.0 (252) ARM64, `main.252…obb` и `patch.252…obb`. APK и OBB сохранены через ADB. | Сопоставимый комплект для сравнения отсутствует. [Исходные комплекты](clients.md#скачанные-официальные-android-клиенты) |
| Aptoide | Полностью скачан APK 1.799.0 (252) ARM64. SHA-256 совпал с Google Play. Прочитаны оглавления обоих OBB `.126` и извлечён файл стартовых таблиц. | Полностью скачан APK 1.781.3 (1033) ARM64. Сертификат совпал с известным сертификатом INFIPLAY. Прочитаны оглавления обоих OBB `.218`. [JSON Global](https://ws75.aptoide.com/api/7/app/get/package_name=com.pwrd.pwm) · [JSON RU](https://ws75.aptoide.com/api/7/app/get/package_name=com.pwrd.pwmru) |
| AppGallery и INFIPLAY | Ранее полностью получен APK AppGallery 1.799.0 (17990) со встроенными базовыми ресурсами. Прямой HTTPS повторно вернул первые 64 байта APK с HTTP 206. | Ранее полностью получен APK INFIPLAY 1.781.3 (1010) со встроенными базовыми ресурсами. [AppGallery](https://appgallery.huawei.com/app/C102114333) · [INFIPLAY](https://pwm.infiplay.com/) · [Архивы и хэши](clients.md#скачанные-официальные-android-клиенты) |
| Google Play Games для Windows | Игра установлена. Выгрузка APK и OBB не подтверждена. | Игра установлена. Выгрузка APK и OBB не подтверждена. [Документация Google](https://developer.android.com/games/playgames/pg-emulator) |
| APKPure | В карточке есть ARM64 XAPK 1.799.0 (252) с `main.obb` и `patch`. Запрос файла вернул HTTP 403. | Карточка найдена по `com.pwrd.pwmru`. Запрос XAPK вернул HTTP 403. [Global](https://apkpure.net/perfect-world-for-android/com.pwrd.pwm/download) · [RU](https://apkpure.net/perfect-world-mobile-gods-war/com.pwrd.pwmru) |
| Uptodown | В каталоге есть XAPK для `com.pwrd.pwm` 1.790.0. Запрос загрузки в проверявшей оболочке не прошёл проверку TLS. Состав XAPK не проверен. | Выдача файла для `com.pwrd.pwmru` не подтверждена. [Global](https://perfect-world.en.uptodown.com/android/download) |
| F-Droid | Активный каталог ответил HTTP 404 по `com.pwrd.pwm`. | Активный каталог ответил HTTP 404 по `com.pwrd.pwmru`. Контрольный запрос `org.fdroid.fdroid` вернул HTTP 200 и три версии. [API F-Droid](https://f-droid.org/docs/All_our_APIs/#active-packages) |
| APKCombo | В индексе найдена карточка Global. Прямой запрос каталога вернул HTTP 410. | В индексе найдена карточка 1033. Прямой запрос каталога вернул HTTP 410. [Global](https://apkcombo.com/perfect-world-mobile/com.pwrd.pwm/) · [RU](https://apkcombo.com/perfect-world-mobile-gods-war/com.pwrd.pwmru) · [Загрузчик](https://apkcombo.com/apk-downloader/) |
| APKMirror | Поисковый запрос вернул HTTP 403. Файл не получен. | Поисковый запрос вернул HTTP 403. Файл не получен. [Форматы APKMirror](https://www.apkmirror.com/faq/) |
| AndroidPot | Сайт принимает имя пакета и описывает загрузку XAPK. Получение файла для Global не подтверждено. | Получение файла для RU не подтверждено. [Загрузчик](https://androidpot.net/apk-downloader) |

Сохранённые APK с Aptoide проверены через `aapt dump badging` и `apksigner verify --print-certs`. Для Global получено 84 318 932 байта, SHA-256 `aff0d52a2b4185064058c14da4d330ff7fe9034e1fa919b012f186444b95283a`. Для RU получено 84 795 966 байт, SHA-256 `96f014533439df0cfcb969ff983862e87b70359bf402122229f1492ece54efde`. Совпадение подписи RU подтверждает ключ издателя. Для проверки совпадения самого APK нужны байты RU из Google Play. [Отпечатки сертификатов](clients.md#скачанные-официальные-android-клиенты)

## Что проверено в OBB

Все четыре ссылки Aptoide дали HTTP 206 и ZIP. Оглавления прочитаны по HTTP Range, целиком эти архивы не скачивались. Для Global оглавления сравнены с эталонными OBB Google Play на совпадение пути, размера и CRC32.

| OBB Aptoide | Байт | Записей | Сверка с Google Play |
|---|---:|---:|---|
| Global `main.126.com.pwrd.pwm.obb` | 2 000 792 958 | 2 460 | У `main.252` 978 записей. Совпадений 0. |
| Global `patch.126.com.pwrd.pwm.obb` | 1 942 825 313 | 47 837 | У `patch.252` 32 882 записи. Совпадений 6. |
| RU `main.218.com.pwrd.pwmru.obb` | 2 054 570 229 | 4 | Эталон RU не проверен. |
| RU `patch.218.com.pwrd.pwmru.obb` | 2 013 603 218 | 22 285 | В оглавлении есть `assets/ResData/common/table.data`. Эталон RU не проверен. |

Файл `assets/ResData/common/table.data` извлечён из обоих Global `patch.obb`. Это разные сборки стартовых таблиц. Сравнение отдельных игровых записей остаётся открытым.

| Архив | Байт | Заголовок | Unity | CRC32 |
|---|---:|---|---|---|
| Aptoide `patch.126` | 2 267 768 | UnityFS 7 | 2019.4.36f1 | `6de8309d` |
| Google Play `patch.252` | 42 708 046 | UnityFS 8 | 2022.3.62f3 | `6e8b5a95` |

Google Play допускает повторное использование OBB, поэтому номер в имени проверялся вместе с содержимым. В отдельном чистом запуске оригинального Global APK с изменённым адресом CDN наличие `patch.252` позволило запросить обновления с локального CDN при отсутствии `main.252`. Совместимость с `patch.126` живым запуском пока не проверена. [Правила имён Google Play](https://developer.android.com/google/play/expansion-files) · [Запуск с одним OBB](cdn-resources.md#холодный-запуск-google-play-без-obb)

## Машиночитаемые интерфейсы

| Источник | Что можно автоматизировать | Статус для проекта |
|---|---|---|
| Aptoide | `GET /api/7/app/get/package_name=<package>` возвращает JSON без входа. У `nodes.meta.data.file.path` ссылка на APK, у `nodes.meta.data.obb.main` и `.patch` метаданные OBB. | APK успешно скачаны для обоих пакетов. Состав OBB нужно сверять с конкретной сборкой. Гарантия стабильности публичного интерфейса не найдена. [Клиент Aptoide](https://github.com/Aptoide/aptoide-client-v8) · [Проверенный ответ Global](https://ws75.aptoide.com/api/7/app/get/package_name=com.pwrd.pwm) |
| `apkeep` 1.1.0 | В справке релиза три источника — `google-play`, `apk-pure`, `f-droid`. Источник выбирается параметром `-d`. Поддерживается список версий APKPure в JSON. Google Play требует авторизацию и поддерживает `split_apk=true` и `include_additional_files=true`. | На Windows каталог APKPure вернул версии обоих пакетов без аккаунта. Получение комплектов через CLI остаётся открытым. [Релиз](https://github.com/EFForg/apkeep/releases/tag/1.1.0) · [Google Play](https://github.com/EFForg/apkeep/blob/1.1.0/USAGE-google-play.md) · [APKPure](https://github.com/EFForg/apkeep/blob/1.1.0/USAGE-apkpure.md) |
| `gplaydl` | Python CLI по имени пакета. Документация заявляет получение base APK, splits, OBB и asset packs. Первичная авторизация использует Android Authenticator и сервер привязки. | Загрузка этих игр через него не проверена. Android требуется для штатной первичной настройки. [Настройка и загрузка](https://github.com/rehmatworks/gplaydl#first-time-setup) |
| APKPure | Страница показывает архитектуру и состав XAPK. Команда `apkeep -l -d apk-pure -o output_format=json -a <package>` выдаёт JSON со списком версий. | В JSON подтверждены Global `1.799.0` и RU `1.781.3`. Запросы к веб-ссылкам XAPK и отдельный запрос к API каталога из Python вернули HTTP 403. Публичный поддерживаемый API загрузки не подтверждён. [Карточка ARM64](https://apkpure.net/perfect-world-for-android/com.pwrd.pwm/download) · [Реализация JSON в apkeep](https://github.com/EFForg/apkeep/blob/1.1.0/src/download_sources/apkpure.rs) |
| F-Droid | Документированный JSON по имени пакета для активного каталога. Для скачивания F-Droid предлагает подписанные индексы. | Оба пакета отсутствуют в проверенном активном каталоге. Произвольные сторонние репозитории и архив F-Droid не проверялись. [API F-Droid](https://f-droid.org/docs/All_our_APIs/) |
| AppGallery и INFIPLAY | Официальные HTTPS-ссылки на APK конкретного канала. | Подходят для своих сборок. AppGallery имеет отдельную подпись и профиль запуска. [Сравнение каналов](clients.md#скачанные-официальные-android-клиенты) |
| Uptodown, APKMirror, APKCombo, AndroidPot | Есть браузерные карточки или формы загрузки. APKCombo и AndroidPot принимают имя пакета. | Публичный поддерживаемый API для автоматической выдачи этих комплектов не найден. [Uptodown](https://support.uptodown.com/hc/en-us/articles/360061571552-How-to-download-previous-versions-of-an-app) · [APKMirror](https://www.apkmirror.com/faq/) · [APKCombo](https://apkcombo.com/apk-downloader/) · [AndroidPot](https://androidpot.net/apk-downloader) |

При проверке обычного Google Play Games на Windows работал `crosvm`. В проверенных каталогах клиента и службы отдельных APK и OBB не нашлось. У пользовательского профиля обнаружен образ диска с логическим размером 80 ГиБ. Доступ к файлам внутри гостевой системы не проверялся. Google документирует ADB отдельно для Developer Emulator. Экспорт из обычного ПК-клиента остаётся неподтверждённым. [Google Play Games Developer Emulator](https://developer.android.com/games/playgames/pg-emulator)

Для base APK уже подтверждён Aptoide. Для точного комплекта Global с OBB подтверждён сохранённый снимок Google Play с Android. Ближайший вариант проверки без телефона — получить комплект через `apkeep` с разрешённым доступом к Google Play и сравнить APK и OBB с этим снимком. Для RU нужен контрольный комплект Google Play. Решение об источнике для утилиты остаётся открытым.
