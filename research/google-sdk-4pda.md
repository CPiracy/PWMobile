# Google SDK в Perfect World Mobile Global

Проверен исходный `base.apk` из Google Play для `com.pwrd.pwm`, версия `1.799.0 (252)`, ARM64. SHA-256 `aff0d52a2b4185064058c14da4d330ff7fe9034e1fa919b012f186444b95283a` совпал с эталоном. [Исходные файлы и хэши](clients.md#скачанные-официальные-android-клиенты).

## Файлы Google внутри APK

В общих файлах APK перечислены только классы и записи, относящиеся к SDK Google. Состав проверен по оглавлению ZIP, определениям классов DEX, бинарному манифесту и ключам ресурсов.

| Путь в APK | Что найдено | Что затронет отвязка |
| --- | --- | --- |
| `AndroidManifest.xml` | `FirebaseInitProvider`, `ComponentDiscoveryService` и регистраторы Firebase, `FirebaseMessagingService`, обработчики `AppMeasurement*` и DataTransport. Есть записи Sign-In, Billing, Play Core, Install Referrer и разрешение `AD_ID`. | Отключить запуск соответствующих компонентов, удалить их объявления, разрешения и запросы к Play после отключения функций. |
| `classes.dex` | `com.android.billingclient.*`, `com.android.installreferrer.*`, `com.android.vending.licensing.*`, `androidx.credentials.playservices.*`. | Проверить обращения к оплате, рефереру установки, лицензированию и входу. Удалять адресно только классы выведенных из работы интеграций. |
| `classes3.dex` | `com.google.android.gms.*`, включая Measurement, Sign-In, рекламный идентификатор и внутренний код Billing. Здесь же `com.google.android.datatransport.*`, `com.google.android.play.*` (Integrity и Review), `com.google.android.recaptcha.*`, `com.google.android.libraries.identity.googleid.*`, `com.google.android.finsky.externalreferrer.*` и `com.google.android.vending.expansion.downloader.*`. | Учитывать отдельные пути аналитики, передачи событий, входа, оплаты, проверок Play и загрузки OBB. Убирать код по интеграциям после проверки вызовов. |
| `classes4.dex` | `com.google.firebase.*`, включая Crashlytics, Analytics, Sessions, Messaging, Installations и интерфейсы Remote Config. | Отключить инициализацию и отправку по компонентам. Для оставшихся прямых вызовов сохранить контракт локальной заглушкой или вывести из работы вызывающую функцию до удаления SDK. |
| `lib/arm64-v8a/libcrashlytics-common.so`<br>`lib/arm64-v8a/libcrashlytics-handler.so`<br>`lib/arm64-v8a/libcrashlytics-trampoline.so`<br>`lib/arm64-v8a/libcrashlytics.so` | Четыре нативные библиотеки Crashlytics. | Удалять после отключения инициализации и загрузки Crashlytics NDK. |
| `resources.arsc` | Есть `google_app_id`, `google_api_key`, `project_id`, `default_web_client_id`, `gcm_defaultSenderId`, `firebase_database_url`, `google_storage_bucket`, `google_crash_reporting_api_key`, `com.google.firebase.crashlytics.mapping_file_id` и `google_play_services_version`. | Очистить относящиеся к удалённым интеграциям записи после отключения кода, который их читает. Gradle встраивает Firebase-конфигурацию в ресурсы при сборке. [Документация Firebase](https://firebase.google.com/docs/android/google-services-plugin-and-file). |
| `billing.properties`, `core-common.properties`, `googleid.properties`, `integrity.properties`, `recaptcha.properties`, `review.properties`, `firebase-*.properties` (6), `play-services-*.properties` (20), `META-INF/androidx.credentials_credentials-play-services-auth.version` | Сведения о версиях библиотек. | Сопутствующая очистка при физическом удалении SDK. |
| `res/color/common_google_signin_btn_text_dark.xml`<br>`res/color/common_google_signin_btn_text_light.xml`<br>`res/color/common_google_signin_btn_tint.xml` | Цвета кнопки Google Sign-In. | Сопутствующая очистка после удаления интерфейса входа через Google. |

При прежнем удалении SDK прямой вызов Crashlytics из кода клиента приводил к падению ещё до входа. Для полной отвязки важны все точки запуска и отправки Google SDK, включая вызовы на старте и вызовы через Play Services. Критерий проверки — отсутствие попыток соединения с Google при холодном старте, входе, игре, переходе в фон и повторном запуске после сбоя. В этой проверке APK анализировался статически. [Результат предыдущего прогона](cdn-resources.md#опыт-с-удалением-google-sdk).

## Готовые инструменты из обсуждений 4PDA

| Инструмент | Что подтверждено | Что важно для Global |
| --- | --- | --- |
| AntiAnalytics для MPatcher и Shim ApkTool | Есть готовый патч против аналитики и порт для Shim ApkTool. [Порт на 4PDA](https://4pda.to/forum/index.php?showtopic=981810&st=20), [карточка AntiAnalytics](https://maximoff.su/mpatcher/s/QW50aUFuYWx5dGljcy5tcGF0Y2guemlw). | Кандидат для проверки известных SDK. Покрытие компонентов Global этим патчем требует отдельного прогона. |
| APK Editor | На форуме опубликованы отдельные патчи для Google Analytics и других SDK. [Патч Google Analytics](https://4pda.to/forum/index.php?showtopic=575450&st=11900), [каталог патчей](https://4pda.to/forum/index.php?showtopic=575450&st=22580). | Подход строится на правилах для отдельных SDK. Совместимость с версией Firebase из Global требует проверки. |
| App Cloner | В клон APK можно встроить блокировку хостов. В описании оговорено ограничение для прямых сетевых соединений. [Обсуждение на 4PDA](https://4pda.to/forum/index.php?showtopic=728647&st=7940). | Покрытие сетевых путей Unity и вызовов через системный Play Services остаётся открытым. |

Отдельный набор патчей ReVanced охватывает GMS, Billing и Firebase Analytics. Crashlytics, Firebase Messaging и остальные продукты Firebase находятся за пределами заявленного покрытия. [Описание набора](https://github.com/hulahupjingga/revanced-patches-gms-removal#what-it-patches).

Из найденного ближе всего AntiAnalytics как отправная точка для правил по отдельным SDK. Готового решения с подтверждённым полным отключением Google-связей для Global на 4PDA не нашлось. Патчи на APK в этой проверке не запускались.
