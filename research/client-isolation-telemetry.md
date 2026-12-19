# Изоляция клиента: WPSDK, телеметрия, реклама, уведомления

[Текущий патч и контрольные запуски на RTX](android-privacy-startup.md) сохраняют GlobalSdk.init. Ниже описаны предыдущие опыты и варианты.

Статус: исследование. Цель — понять, что наш Morphe-патч уже изолирует, а что
продолжает «звонить домой» (телеметрия/реклама/уведомления), и как это отключить
стандартными приёмами Morphe. Связано:
[world-entry-investigation.md](world-entry-investigation.md),
[apk-endpoints.md](apk-endpoints.md), [morphe-auth-integration.md](morphe-auth-integration.md).

## Что изолирует наш патч (listener-вариант)

Перехваты (`experiments/morphe/auth-listener/PwmAuthListenerPatch.kt`):
- `SDKService.doLogin/doLogout/enterUserCenter` → наш Bridge (локальный HTTPS);
- `SDKService.initSDK` → целиком замена: штатные колбэки `$3/$4` отдаются Bridge,
  WPSDK получает инертные моки;
- `PlatformHelper.getCDNUrlList/getCDNIP` → CDN только после логина;
- `PlatformHelper.isEnableUpdate`, `getDeviceUDID` → лабораторные значения.

То есть изолированы **аутентификация, CDN-адрес, обновление, UDID**. Всё остальное
SDK/телеметрия работает штатно.

## Что остаётся активным (улики, diag-maskfix.log, pid игры)

- **Firebase:** `FirebaseApp … initializing all Firebase APIs`,
  `FirebaseCrashlytics 19.4.0`, `FirebaseSessions`, `FA … debug.firebase.analytics.app
  local.pwrd.pwm` → **Firebase Analytics (FA) активен**.
- **Facebook SDK:** `UserSettingsManager … AdvertiserIDCollectionEnabled` не задан →
  сбор рекламного ID/аналитики по умолчанию.
- **GCloudVoice** (голос/телеметрия Tencent): инициализация движка, config.json.
- **Adjust / AppsFlyer / Bugly / Crashlytics:** присутствуют в APK и логах
  (см. также [apk-endpoints.md](apk-endpoints.md): adjust/appsflyer/facebook/firebase/gcloud).
- **Телеметрия игры:** `RecordEvent` / `wanmeiTrackEvent` (18+ вызовов) → штатный
  сбор событий через `SDKService.jniCall:RecordEvent` (не перехвачен).
- **Уведомления/анонсы:** `Notice`/`notification` — издательские анонсы и push;
  модальное окно анонсов блокирует тапы при 200 (см. world-entry-investigation).

Вывод: **изоляция неполная** — auth/CDN закрыты, но телеметрия (FA/Crashlytics/
Sessions/Adjust/AppsFlyer/Facebook/Bugly/GCloud/RecordEvent), реклама (ad-id) и
уведомления продолжают работать и могут слать данные издателям/третьим сторонам.

## Стандартные приёмы Morphe для отключения аналитики

Уже учтено в [apk-repackaging-engines.md](apk-repackaging-engines.md): для Morphe
есть **Adobo** (правила Firebase Analytics/Performance, метрики WebView) и набор
**Kondratjev** (отключение компонентов/вызовов аналитики; у Crashlytics флаг сбора,
покрытие всех каналов отправки на Global требует проверки). Официального
**универсального** патча «disable Google analytics» в Morphe нет
([issue #3552](https://github.com/MorpheApp/morphe-patches/issues/3552) закрыт
not-planned; рекомендуется adobo). Референсы:

**Adobo Universal** ([PATCHES.md](https://github.com/jkennethcarino/adobo/blob/main/PATCHES.md))
— апп-агностик, применим к нашей игре:
- **Deactivate Firebase Analytics** — деактивирует FA + удаляет его broadcast
  receivers и services;
- **Deactivate Firebase Performance Monitoring**;
- **Disable metrics collection in WebView** / **Disable Google Safe Browsing in WebView**;
- **Block ads, trackers, and analytics** — hosts-файл (опции: hosts, redirect IP, wildcard);
- **Disable mobile ads** — AdMob/AppLovin/BIGO и др.;
- **Spoof Advertising ID** — нулевой ad-id;
- **Spoof Firebase certificate hash** — сохраняет push/remote-config после репака
  (важно: мы меняем пакет на `local.pwrd.pwm`, иначе Firebase Installations/push
  ломаются);
- **Remove internet permission** (для офлайн-способных приложений).

**Morphe «Disable trackers» / universal DisableAnalytics (dh6k)** — manifest opt-out
+ отключение объявленных компонентов + runtime-setters:

1. **Manifest opt-out (resource patch)** — «Disable trackers» (Reddit) и
   универсальный `DisableAnalyticsPatch` (dh6k/morphe-patches). Мета-данные
   `<application>`:
   - `firebase_analytics_collection_deactivated=true`,
     `firebase_analytics_collection_enabled=false`,
     `firebase_crashlytics_collection_enabled=false`,
     `firebase_sessions_enabled=false`,
     `firebase_data_collection_default_enabled=false`,
     `google_analytics_adid_collection_enabled=false`,
     `google_analytics_ssaid_collection_enabled=false`,
     `google_analytics_default_allow_analytics_storage/ad_storage/ad_user_data/ad_personalization_signals=false`,
     `firebase_performance_collection_enabled=false` (+`_deactivated=true`),
     `io.sentry.enabled=false`, `io.appmetrica.analytics.auto_tracking_enabled=false`.
   Отключает сбор Firebase/Google Analytics **без байткод-правок**.
2. **Отключение объявленных компонентов** (universal `isAnalyticsComponent`):
   `com.adjust.*`, `com.appsflyer.*`, `com.facebook.*`, `com.moengage.*`,
   `com.comscore.*`, `com.amplitude.*`, `com.mixpanel.*`,
   `com.google.android.gms.analytics.*`, `com.google.android.gms.tagmanager.*`,
   `io.sentry.*`, `com.my.tracker.*` — disabled в манифесте.
3. **Runtime-setters (bytecode)**: `FirebaseCrashlytics.setCrashlyticsCollectionEnabled(false)`,
   `FirebasePerformance.setPerformanceCollectionEnabled(false)`,
   `MyTracker init → return-void`; AppsFlyer `stop(true, ctx)` вместо init.
4. **Strip App Measurement** (Salaat First/DeviceInfo): удалить сервисы/ресиверы
   `com.google.android.gms.measurement.*` / `AppMeasurement*`, убрать permission
   `ACCESS_ADSERVICES_AD_ID`/`ATTRIBUTION` и `uses-library android.ext.adservices`.
5. **Facebook ad-id:** мета `com.facebook.sdk.AdvertiserIDCollectionEnabled=false`
   (+ `AutoLogAppEventsEnabled=false`).

## Применимость к нашему APK и план

- Наш APK содержит Firebase (FA/Crashlytics/Sessions), Facebook, Adjust, AppsFlyer,
  Bugly, GCloud → приёмы 1–5 применимы.
- **Шаг 1 (дёшево, безопасно):** resource-патч manifest opt-out (приём 1) +
  Facebook ad-id (приём 5) + отключение объявленных analytics-компонентов (приём 2).
  Добавить в наш Morphe identity как отдельный patch (не смешивать с auth).
- **Шаг 2:** при необходимости runtime-setters/strip App Measurement (приёмы 3–4)
  и перехват `RecordEvent`/`wanmeiTrack` (игровая телеметрия) на наш логгер/no-op.
- **Уведомления:** решить, глушить ли FCM/push и издательские анонсы (notice 404
  уже используется в прогонах); для лаборатории — отключить авто-инициализацию
  messaging, оставив локальные окна.
- **Проверка:** после патча — logcat (нет FA/Crashlytics/Adjust init) + сетевой
  мониторинг (нет обращений к adjust/appsflyer/facebook/firebase/gcloud).

## Подход «не инициализировать» (WPSDK/телеметрия/реклама/уведомления)

Вместо перехвата каждого метода телеметрии — **не запускать init-точки**
(подтверждено [morphe-wpsdk.md](morphe-wpsdk.md)):
- `UnityPlayerApplication.onCreate → GlobalSdk.init`
  (`com.wpsdk.global.core.application.GlobalSdk`, classes3.dex) — ранние
  AppsFlyer через `AdvertiseManager`, контекст DFGA, Firebase Crashlytics.
  **Отдельная точка от `SDKService.initSDK`**; пустой `initSDK` её не отключает.
- `ContentProvider.onCreate` (раньше Application): `FirebaseInitProvider`,
  `FacebookInitProvider`, `Adjust SystemLifecycleContentProvider`, три
  `AppsFlyer *ReferrerInitProvider`, `VKInitProvider`,
  `wpsdk.log.InitPersistentLogProvider`, `AGConnectInitializeProvider`.
- Push/учёт: `wpsdk…push.FMPushService` (токен → AppsFlyer
  updateServerUninstallToken), `wpsdk…record.RoleLoginRecordReceiver`
  (событие входа + AlarmManager 24ч), `gms.measurement.AppMeasurement*`.

Реализация: [`DisableWpsdkTelemetryInitPatch.kt`](../experiments/morphe/auth-listener/DisableWpsdkTelemetryInitPatch.kt)
— no-op `GlobalSdk.init` (head-redirect `return-void`) + resource-патч
`android:enabled=false` для init-провайдеров/push/receiver/AppMeasurement.
**Оговорка:** поздние `FirebaseCrashlytics.getInstance()/log` должны оставаться
безопасными — оставляем collection-off флаги (DisableGoogleAnalyticsPatch), чтобы
getInstance работал, но ничего не слал; полное удаление класса может дать ошибку
вместо тихого отключения. Игровая телеметрия `RecordEvent`/`wanmeiTrack` — отдельно.
Проверка: запуск/вход/мир/возврат из фона + сетевой захват (нет обращений к
adjust/appsflyer/facebook/firebase/gcloud).

## Сеть стенда: изоляция и «куда именно»

- **Стенд НЕ изолирован от интернета** (проверено 19.12): `http_proxy=null`,
  `ping 8.8.8.8` из гостя проходит (~38 мс). Эмулятор по умолчанию имеет NAT-выход.
- Мы подменяем **только auth/CDN** (Bridge/PlatformHelper → 127.0.0.1 через
  adb-reverse). Эндпоинты телеметрии/рекламы/push **зашиты в SDK** и не подменяются
  → при наличии интернета достижимы. Подмена адреса не равна изоляции.
- Полный сетевой захват ранее **не делался** ([morphe-wpsdk.md](morphe-wpsdk.md):
  «для условия нет лишних соединений нужен отдельный сетевой захват при запуске,
  входе, игре и возврате из фона»).
- План захвата+изоляции: [`work/isolate-net.sh`](../../work/isolate-net.sh) —
  guest iptables: allow lo + 10.0.2.0/24 (host reverse/DNS), остальное
  `LOG --log-prefix PWM_DROP` + `DROP`; [`work/run-isolated.sh`](../../work/run-isolated.sh)
  прогоняет лабу под изоляцией и собирает уникальные `DST=` из logcat (kernel LOG).
  Reverse-DNS полученных IP с хоста называет эндпоинты. Java-телеметрия дополнительно
  видна через logging-CONNECT-прокси при необходимости; native (GCloud/Crashlytics)
  ловится iptables.
- **Результат изолированного прогона (listener10, 19.12):** изоляция работает —
  логин/роль-окно проходят через adb-reverse при обрезанном egress. Но телеметрия
  **всё ещё пытается наружу** (SYN_SENT, заблокировано): GCP
  `35.230.172.183:3906` (googleusercontent.com), AWS CloudFront
  `2600:9000:…/54.192.35.122/108.157.229.…:443`, Tencent CN
  `14.22.7.140/119.147.179.152:80`, NAT64 `64:ff9b::3133:43c8` (49.51.67.200).
  Патчи подтверждены применёнными (Morphe «Applied: Disable Google/Firebase
  analytics», «Do not initialize WPSDK…»; строки манифеста в UTF-16). Вывод:
  **no-init `GlobalSdk.init` + manifest component-disable недостаточны** —
  телеметрия инициируется и из native (GCloud/DFGA/Crashlytics), Unity-SDK и
  `androidx.startup.InitializationProvider`; надёжная изоляция = сетевой блок
  (iptables) + дополнительное отключение init-точек/setters.
- iptables legacy в госте **без модуля LOG** (`--log-prefix` неизвестен) → захват
  назначений делаем опросом `/proc/net/tcp{,6}` (SYN_SENT при DROP), не LOG.

## Карта/движение после входа (отдельный пробел данных)

Краш при движении/открытии карты на лабе связан с нехваткой данных карты/ground:
EMBED=3 встраивает только `scene/single`, **без `scene/block`/Map**; у сцены 600
`ScenePolesInfo=''` (нет poles). Клиенту для карты/движения нужны block/poles/Map
или серверные пакеты ground/карты. Трейс `Games.Map.MapLogic.<OpenMap>d__33`
(InvalidCastException) **не соответствует нашей 1.799.0** (в metadata/lab-APK нет
`MapLogic`) — вероятно другая сборка/клиент; уточнить источник кадра. На нашей
лабе чинить данные карты/ground (embed scene/block+Map для сцены, либо сцена с
полными данными CDN, либо серверные ground/poles), а не analytics-патч.

## Применение google-патча (эксперимент, 19.12)

Применили manifest opt-out (adobo/Morphe-эквивалент) к listener9 через apktool
(15 meta-data флагов + 15 отключённых analytics-компонентов), пересобрали,
подписали, установили (`work/global-listener9-noanalytics.apk`), прогнали
(`work/run-noanalytics.sh`, лог `work/il2cpp/diag-noanalytics.log`):
- **Firebase Analytics отключён:** `FA: App measurement deactivated via the
  manifest`. FirebaseApp/Crashlytics/Sessions ещё инициализируются (логи init),
  но сбор данных выключен флагами; для полного удаления init — strip
  App Measurement / runtime-setters (приёмы 3–4) или bytecode no-op.
- **Вход в мир сохранён:** `game_scene_assigned`/`game_scene_acknowledged
  scene 600`, процесс жив; кадр `work/il2cpp/diag-noanalytics-world.png`.
- Симптом внешности (голова отдельно от тела) виден на окне ролей — подтверждает
  инициализацию стенда (см. ниже), не связан с google-патчем.
- **WPSDK/игровая телеметрия НЕ покрыты:** `RecordEvent`/`wanmeiTrackEvent`,
  GCloudVoice, Adjust/AppsFlyer/Bugly продолжают работать → изолировать отдельно
  (наш auth-патч + перехват RecordEvent / no-op телеметрии).
- Reusable патч для будущих сборок:
  [`experiments/morphe/auth-listener/DisableGoogleAnalyticsPatch.kt`](../experiments/morphe/auth-listener/DisableGoogleAnalyticsPatch.kt)
  (resourcePatch, manifest opt-out + component disable).

## Внешность персонажа — засчитано как инициализация стенда

Голова/тело/движение после входа — не дефект клиента, а инициализация стенда:
`serve.py seed_roles` создаёт роли с пустой внешностью `()`. Known-class:
[bug-evidence.md:10-11](bug-evidence.md), фикс `d40064cf` (нормализация модели/
внешности). Принято как ограничение инициализации; для полного вида сид должен
передавать нормализованную внешность. Клиентский дефект не засчитывается.
