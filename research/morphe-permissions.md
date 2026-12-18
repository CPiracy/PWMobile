# Разрешения Morphe для Global 252

Оригинальный APK Google Play 1.799.0 (252), минимум API 23, целевой API 36. Учитываются явные uses-permission. Проверка подписанной тестовой копии с [LabIdentity](../experiments/morphe/LabIdentity.kt) подтвердила 14 объявлений вместо 30. [Проверка](../experiments/morphe/check.py) сравнивает набор с исходным за вычетом ровно 16 пунктов, учитывает переименование внутреннего разрешения и сверяет остальные элементы манифеста в контрольной сборке. Пройдены проверка подписи, выравнивания, 95 локализованных подписей и содержимого APK. Однофайловый APK с этим набором прошёл ролик, загрузку с локального CDN и дошёл до вызова `SDKService.doLogin`; вход в мир и игровые возможности с этим набором ещё не проверены.

## Исключены

| Разрешение | Причина |
|---|---|
| android.permission.POST_NOTIFICATIONS | Внешние уведомления не нужны. Объявления показываются внутри игры |
| android.permission.ACCESS_NOTIFICATION_POLICY | Игра не должна управлять режимом «Не беспокоить» |
| com.google.android.c2dm.permission.RECEIVE | Не требуется доставка push через Google |
| com.google.android.gms.permission.AD_ID | Рекламный идентификатор Google |
| android.permission.ACCESS_ADSERVICES_ATTRIBUTION | Рекламная атрибуция |
| android.permission.ACCESS_ADSERVICES_AD_ID | Рекламный идентификатор Android |
| android.permission.ACCESS_ADSERVICES_CUSTOM_AUDIENCE | Рекламные аудитории |
| android.permission.ACCESS_ADSERVICES_TOPICS | Рекламные интересы |
| com.google.android.finsky.permission.BIND_GET_INSTALL_REFERRER_SERVICE | Не собираем источник установки Google Play |
| com.google.android.providers.gsf.permission.READ_GSERVICES | Настройки Google Services Framework. Ссылки найдены в Google Auth и Measurement |
| com.android.vending.BILLING | Покупки Google Play вне объёма проекта |
| com.samsung.android.mapsagent.permission.READ_APP_INFO | Нет требуемой интеграции с магазином Samsung |
| com.huawei.appmarket.service.commondata.permission.GET_COMMON_DATA | Нет требуемой интеграции с магазином Huawei |
| android.permission.RECEIVE_BOOT_COMPLETED | Не нужен запуск при загрузке. В манифесте не найден соответствующий получатель, в APK не найдены явные строки BOOT_COMPLETED, LOCKED_BOOT_COMPLETED и QUICKBOOT_POWERON с полными именами действий |
| android.permission.READ_MEDIA_IMAGES | Ограничено API 23, появилось в API 33. Диапазон пуст |
| android.permission.ACCESS_MEDIA_LOCATION | Ограничено API 23, появилось в API 29. Диапазон пуст |

## Сохранены

Просмотрены шесть DEX, ссылки на API, строки в нативных библиотеках и манифест. Наличие ссылки в библиотеке не означает, что игрок задействует эту функцию. Поиск строк не исключает динамически сформированные имена.

| Разрешение | Наблюдение и решение |
|---|---|
| INTERNET | Игра, собственный HTTPS и CDN. Оставить |
| ACCESS_NETWORK_STATE | Состояние сети, в том числе Unity. Оставить |
| ACCESS_WIFI_STATE | Чтение состояния Wi-Fi в WPSDK и Tencent Upload. Проверить без него отдельно |
| WRITE_EXTERNAL_STORAGE | Есть ссылки в Unity. На Android 11 и новее при текущем target SDK не расширяет доступ. Проверить сохранение на старых устройствах |
| READ_EXTERNAL_STORAGE | maxSdkVersion=23. Для этого приложения применимо только на Android 6. Проверить импорт и сохранение изображений |
| WAKE_LOCK | Используется не только в Firebase, есть вызовы в Tencent Upload и WPSDK. Проверить загрузку ресурсов при гашении экрана |
| VIBRATE | В libunity и IL2CPP есть Handheld.Vibrate. Оставить для виброотклика |
| RECORD_AUDIO | Основная Activity, голосовой модуль, запись экрана. Проверить голосовой чат |
| MODIFY_AUDIO_SETTINGS | Управление динамиком в голосовом модуле |
| com.android.launcher.permission.INSTALL_SHORTCUT | Обнаружена ссылка в AndroidX ShortcutManagerCompat. Игровая потребность не подтверждена. Кандидат на отдельный тест |
| BLUETOOTH | Голосовой модуль проверяет состояние гарнитуры |
| BLUETOOTH_ADMIN | Строка в Facebook Validate. Прямых вызовов начала поиска устройств не найдено. Проверить с гарнитурой на старой версии Android |
| CAMERA | maxSdkVersion=23. Разрешение существовало на Android 6 |
| DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION | Внутреннее разрешение пакета. Сохранено с новым именем для защиты получателей |

## Камера

В DEX есть прямой вызов камеры из сканера ZXing WPSDK. Отдельно в игровом SDKService найдены проверка доступа и запуск съёмки с возвратом результата. В метаданных Unity найдены GyroArCamera-InitWebCam, GyroArCamera-InitWebCamReal, WebCamTexture и AndroidCallback-OnCameraPermissionResult. Это признаки поддержки дополненной реальности. Не установлено, что этот режим доступен в меню Global 252. Обычная съёмка игровой сцены не доказывает использование физической камеры.

Камеру сохраняем с исходным ограничением для API 23. На Android 7 и новее декларация не действует. Условие удаления только при использовании для QR-кодов не подтверждено. На Android 6 нужна проверка с разрешённой и запрещённой камерой. Микрофон проверяется отдельно в голосовом чате.

## Следующая проверка

Отсутствие разрешений не исключает передачу телеметрии через INTERNET. Для приёмки нужны наблюдения при чистом старте, входе, сворачивании и повторном открытии. Убраны обе декларации с пустым диапазоном. Нужна проверка на API 23 и современной версии Android. Проверить также, не зависит ли библиотека от чтения самого списка разрешений.

Контрольный запуск 18 декабря на Android 15 подтвердил эту границу: после
удаления `AD_ID` Google Services отказала приложению в выдаче рекламного
идентификатора, но сама попытка обращения к `AdvertisingIdClient` осталась в
журнале. В том же варианте с сохранённым Firebase provider наблюдалась DNS
ошибка обращения к `firebase-settings.crashlytics.com` при отключённой внешней
сети. Это не доказательство успешной передачи данных; исключение разрешений
не заменяет проверку и отключение самих внешних модулей.

Источники — [правило maxSdkVersion](https://developer.android.com/guide/topics/manifest/uses-permission-element), [READ_MEDIA_IMAGES](https://developer.android.com/reference/android/Manifest.permission#READ_MEDIA_IMAGES), [ACCESS_MEDIA_LOCATION](https://developer.android.com/reference/android/Manifest.permission#ACCESS_MEDIA_LOCATION), [WRITE_EXTERNAL_STORAGE](https://developer.android.com/reference/android/Manifest.permission#WRITE_EXTERNAL_STORAGE).
