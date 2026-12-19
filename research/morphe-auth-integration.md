# Интеграция HTTPS-логина в Global 1.799.0 — живой журнал

Живой журнал: что пробовали, что получилось, что нет и почему.
Обновлять при каждом значимом шаге.
Итоговый отчёт об успехе авторизации (диаграммы методов, гейт
«формы до ресурсов», подстановка CDN):
[morphe-auth-success-report.md](morphe-auth-success-report.md).
Управление кнопками домашнего экрана (гейты видимости, рычаги):
[morphe-home-ui-controls.md](morphe-home-ui-controls.md).
Вариант 2 адаптера (штатные listener-ы WPSDK как доставка):
`experiments/morphe/auth-listener/README.md`.

## Архитектура

- Целевой APK: Global Google Play 1.799.0 (vc=252, SHA-256 `aff0d52a…`).
- Патч Morphe: `experiments/morphe/auth/PwmAuthPatch.kt` — 8 методов (3 SDKService + 5 PlatformHelper).
- Override-классы: `experiments/morphe/auth/{SDKServiceOverride,PlatformHelperOverride}.java` — статические, не связаны с транспортом.
- Bridge: `experiments/morphe/auth/Bridge.java` — HTTPS-клиент контракта #278.
- Классы auth + zeus-стобы компилируются отдельно (javac + D8) и инжектятся как `classes9.dex`.
- Сервер: `experiments/morphe/api/serve.py`, порт 19545 (HTTPS API), 19546 (game TCP), 19547 (res).
- CDN-сервер: `work/cdn-https-server.py`, порт 19544 (HTTPS, lab CA).

## Порядок операций (требование пользователя)

1. Логин ДО загрузки ресурсов.
2. Адрес CDN НЕ хардкодится: на первом запуске кэшировать нечего → старый адрес
   заменить на invalid-домен (`invalid.invalid`); после логина адрес приходит
   от сервера в поле `cdn` ответа `/session/ticket`.
3. Решение: до логина `getCDNUrlList`/`getCDNIP` возвращают `invalid.invalid`
   (загрузки быстро падают), после логина — серверный адрес.
4. **Формы авторизации ДО CDN**: Unity должен показать формы перед проверкой
   обновления ресурсов. `isEnableUpdate` → "0" до `markLoginCompleted()`,
   "1" после.

## Что сделано

### 1. Загрузка ресурсов (Zeus) — stubs

Java-классы Zeus-даунлоадера отсутствуют во всех 6 штатных DEX (они в companion
DEX из `libzeushttpdownloader.so`). Unity `HttpDownloader.GenAndroidJavaClass`
ищет их в рантайме. Создали stub-классы в `classes9.dex`:

- `com.unity3d.player.UnityPlayer`
- `com.zeus.androidkeepalive.KeepAliveManager`
- `com.zeus.zeusnativedownloader.*` (6 классов)

### 2. NPE в `SDKService.jniCall` — `doCall` на null

**Решение (по требованию пользователя): «вешаем хвост на оригинальный jniCall»**.
Оригинальное тело `jniCall` остаётся полностью, после `Log.d` — хук
`invoke-static {v2, v3}, PlatformHelperOverride->onJniCall`.

`SDKService.init(Activity)` НЕ патчится (VerifyError на append).
Ленивая инициализация: `ensureBridge()` из первого `onJniCall` или `cdnUrlList`.

### 3. MPP: как вставлять код в методы

- `addInstructions(0, smali)` — полная замена метода (doLogin/doLogout/enterUserCenter/CDN/isEnableUpdate).
- `addInstructions(index+1, smali)` — хук после инструкции (jniCall).
- `addInstructions(-1, smali)` — НЕ РАБОТАЕТ (отрицательные индексы не поддерживаются).
- `returnEarly(smali)` для void — НЕ РАБОТАЕТ (type mismatch).

### 4. TLS: TOFU (Trust On First Use)

Bridge использует TOFU: первый TLS handshake с accept-all `trustAll()`,
извлечение CA из peer chain, SHA-256 fingerprint → SharedPreferences.
При повторном запуске: fingerprint сравнение, mismatch = отказ.
`labTls()` строит trust-only context из кэшированного CA PEM.
CA **не в APK**, не в коде — только в SharedPreferences после TOFU.

**Проблема (18.12):** `HttpsURLConnection.getSSLSession()` не работает в runtime
(`NoSuchMethodError`). Заменено на прямой `SSLSocket` через
`trustAll().getSocketFactory().createSocket(host, port)`.

**Race condition:** `init()` запускает `bootstrapTofu` в фоне, `login()` тоже.
Fix: `CountDownLatch tofuLatch`, `labTls()` ждёт до 30с.

### 5. Register-shift в хуке `jniCall`

Статический метод с `ins=2`: v2=func (param0), v3=paramJson (param1).
Было `{v1, v2}` → logcat показывал `onJniCall: SDK` (tag из Log.d, v1).
Исправлено на `{v2, v3}` → реальные func names.

### 6. TOTP только если настроен

Сервер в `--mode plain` возвращает 201 (success, no TOTP).
Код: 201 → сразу `finishLogin()`, 202 (с `challenge_id`) → TOTP flow.

### 7. classes9.dex — build-glob bug

`d8 ... fullbuild/*.class` глотаел только верхний уровень. Auth-классы в
`authbuild/lab/pwm/auth/` не попадал в DEX → `NoClassDefFoundError`.
Fix: скопировать все `.class` в одну директорию перед d8.

### 8. OBB: patch.252 встраивается в APK

По issue #278: `patch.252.com.pwrd.pwm.obb` (1.8GB, 32881 файлов) — ОБЯЗАТЕЛЬНЫЙ,
`assets/` встраиваются в APK. `main.252` (2.1GB) — НЕ НУЖЕН.
APK с patch OBB: ~1.7GB.

### 9. isEnableUpdate: CDN до/после login

**Проблема:** Unity зацикливается на `GetResVersion` (CDN) и не показывает формы.

**Решение:**
- `PlatformHelperOverride.isEnableUpdate()` → `"0"` до `markLoginCompleted()`, `"1"` после.
- `Bridge.onLoginSuccess()` вызывает `PlatformHelperOverride.markLoginCompleted()`.
- `PwmAuthPatch.kt`: `PlatformHelper.isEnableUpdate()` → редирект на адаптер.

## Текущее состояние (18.12, 21:45)

### Подтверждено работающим

```
TOFU: first trust established, fp=cd611b3c…
CDN from server: http://127.0.0.1:19544
cdnUrlList -> http://127.0.0.1:19544
isEnableUpdate -> 0 (loginCompleted=false)   ← запрос Unity на +5 с
gameGetServerListBegin  http://127.0.0.1:19544/1799/conf/serverlist/Android_ZS.txt
gameGetServerListSuccess                     ← final15, CDN GET 200 в журнале
markLoginCompleted (+15 с в final15)
```

| Компонент | Статус |
|---|---|
| TOFU bootstrap (CA fingerprint) | ✅ |
| Login (POST /session → 201, TOTP при 202) | ✅ |
| Ticket (POST /session/ticket → CDN) | ✅ |
| onLogin → UnitySendMessage | ✅ |
| Register fix (jniCall {v2,v3}) | ✅ |
| classes9.dex (auth + zeus stubs) | ✅ |
| table.data (patch.252 в APK) | ✅ |
| getCDNUrlList → серверный адрес со схемой | ✅ (final15) |
| isEnableUpdate=0 на запросе Unity (+5 с) | ✅ (final15) |
| Список миров с локального CDN (HTTP) | ✅ (final15) |
| Формы авторизации до докачки ресурсов | ✅ (final16: домашний экран + START до CDN) |
| Общие бандлы (main.252 common) в APK | ✅ (final16) |
| depstexture_0..7 в APK | 🟠 final17 |
| Единый onLogin (без второго билета) | 🟠 final17 |
| Вход в мир | 🔴 нужны Sub-бандлы после логина |

### Решённые проблемы

#### P1 (решена, final15): Zeus/Unity не подключался к CDN

**Корневая причина:** адрес CDN отдавался БЕЗ схемы (`127.0.0.1:19544`).
Unity падал локально за ~85 мс (`gameGetServerListError`, errorCode `Can`),
ни одной TCP-попытки на сервере. Штатное значение `getCDNUrlList` в
resources.arsc содержит схему (`https://patch.playperfectworld.com`);
в прошлых успешных опытах адрес тоже был со схемой
(`https://cdn.pwm-release-local.test`, `http://pwm-cdn.release-x.test:8088`).

**Вторая причина (TLS):** сетевой конфиг APK — только
`cleartextTrafficPermitted=true`, targetSdk 36 → пользовательские CA не
доверяются. Unity импортирует корни из Java TrustManagerFactory
(`libunity.so` RVA 0x836990), т.е. системный store; CA в
`/data/system/cacerts` и `/data/misc/keychain/trusted` не читается.
Прошлый успех HTTPS требовал CA без critical Name Constraints в системном
store ([global-https-and-gameplay-data.md](global-https-and-gameplay-data.md)).

**Решение:** `game.cdn_address = "http://127.0.0.1:19544"` (схема + HTTP),
CDN-сервер `work/cdn-http-server.py` (plain HTTP, 0.0.0.0:19544).
HTTPS-вариант сохранён в `work/cdn-https-server.py` для будущих опытов.
Результат: `gameGetServerListSuccess`, в журнале CDN `GET …Android_ZS.txt 200`.

**Разбор Zeus:** `libzeushttpdownloader.so` — нативный даунлоадер на
libcurl 7.83.1 + OpenSSL 3.0.3 (JNI_OnLoad, StartDownload, GetLastErrorStr).
Java-классы `com.zeus.*` — только JNI-хелперы (BackgroundUtil, InternetUtil,
NotificationUtil), companion DEX внутри .so НЕТ. Наши stub-классы достаточны;
гипотеза «native socket не ходит через adb reverse» опровергнута:
`nc 127.0.0.1 19544` из гостя подключается (exit 0).

#### P2 (решена, final16): формы до CDN

`isEnableUpdate=0` на запросе +5 с пропускает проверку обновления:
`FinishCheckRes` → `LoadServerList` без `gameResReqBegin`. Ранний
`onLogin` (+0.15 с) заставлял Unity пропускать окна логина.
**final16:** Bridge аутентифицируется сразу (ticket+CDN), но держит
`onLogin` до запроса `doLogin` из Unity либо страховочных 30 с.
`markLoginCompleted` — фиксированно +10 с от init.

**Наблюдение final16 (21:53):** после списка миров и LoadCommonAssets
открылся домашний экран Unity: логотип, `[1S] Local Lab`, `Select Server`,
`START` — ДО какой-либо докачки ресурсов (кадр
`work/final16-screen1.png`). Касание START → `ServerChooseWindow` →
`jniCall doLogin` → `triggerLogin` → `onLogin -> Unity`.
Требование «формы до CDN» выполнено.

**Дефект final16:** pre-login и doLogin выдавали ДВА билета и два
`onLogin` (21:53:16.018 и .071). После этого Unity открыл игровой TCP
(сессия на сервере есть), но не прислал login-кадр; сервер закрыл сессию
через 60 с (`game_session_closed TimeoutError`), клиент показал диалог
«Failed to connect to the server». additionally UILoadQueue не нашёл
`common/depstexture_*.data` (их нет в main.252, только в Sub).
**final17:** guard `authCompleted` (doLogin только отпускает held onLogin,
без второго билета) + `depstexture_0..7` (454 МБ) встраиваются в APK
(APK 3.71 ГБ < 4 ГБ).

### Проблемы, которые нужно решить

#### P4: общие AssetBundle отсутствуют в APK (final15 стопор на 100%)

**Симптом:** после списка миров `LoadCommonAssets` не может открыть
`assets/ResData/common/animation_player.data`, `animation_npc.data`,
`texture.data`, `depstexture_*.data`, `local/en/animation.data`;
UILoadQueue встаёт на `can not load dep ab:common/texture.data`.

**Причины:**
- `User denied external storage read permission. Unable to load OBBs.` —
  Android 14 отказывает в READ/WRITE_EXTERNAL_STORAGE (подтверждено
  пилотом), OBB с внешнего хранилища Unity не монтирует.
- `animation_npc/texture/deps_fashion` лежат в **main.252** (984 записи),
  который раньше считался ненужным; `animation_player/depstexture_*` —
  только в CDN `SubResPackage/ResData/sub_ResData/common/`.

**Решение (final16):** ассеты main.252 встраиваются в APK вместе с patch.252
(APK ~3.8 ГБ). Sub-бандлы клиент докачивает после логина
(`ServerChooseWindow.LoginResult`/`RoleChooseWindow.OnEnable` →
`TryStartDownLoad`, ветка учитывает isEnableUpdate → к тому моменту "1").
CDN-дерево уже содержит SubResPackage/PufResPackage.
Запасной путь — предзаполненный кэш `Android/data/<pkg>/files/`
([windows-android-pilot.md](windows-android-pilot.md), 8.9 ГБ, 15 ГБ свободно).

#### P5 (решена в final18): CG_LOGIN.bimac = null без WPSDK

**Симптом (final16/17):** после `onLogin` Unity открывает игровой TCP,
сервер шлёт `GC_SESSION`, но клиент не отправляет `CG_LOGIN`:
`ArgumentNullException: Required by proto specification. Parameter name: bimac`
в `CG_LOGIN.Serialize` ← `LoginData.SendLogin` ← `GC_SESSION_Handler`.
Сессия на сервере умирает через 60 с (`game_session_closed TimeoutError`),
клиент показывает «Failed to connect to the server».

**Корневая причина:** `PlatformHelper.getDeviceUDID()` (private, ()String,
classes4.dex) = `GlobalSDKGamePlatform.getInstance().getDFUniqueIDs(activity)
.get("udid")` — карта WPSDK; без живой WPSDK-сессии null. Unity кладёт это
значение в обязательное поле `CG_LOGIN.bimac`.

**Решение (final18):** 8-й Morphe fingerprint
`PlatformHelperGetDeviceUDIDFingerprint` → `PlatformHelperOverride.deviceUDID()`
(константа `lab-udid-000000000001`). Проверено по дизассемблеру:
`getChannelName` читает ресурсы (безопасен), `GetChannelId` возвращает
int-строку через WPSDK (не null-блокер).

**Прочее в final17:** страховочные 30 с отпустили onLogin до касания START
(ролик пропустили касанием); после START — `NormalEnterGame` → SendLogin →
тот же bimac-блок. UILoadQueue additionally просит Puffer-бандлы
(`common/puf_deps_equip.data` и др.) — их нет в APK; после входа клиент
должен докачать Sub/Puf с CDN либо кэш предзаполняется по
[windows-android-pilot.md](windows-android-pilot.md).

#### P3: CDN-данные и докачка Sub после логина

**Статус (final18, 22:32):** игровой вход подтверждён сервером:
`game_login_accepted roles=2` → `RoleChooseWindow` (обе роли, модель
персонажа) → Enter → `game_role_selected role_id=1` →
`game_scene_assigned scene=11 instance=1 position=(206.42, 323.463, 201.0)`.
Билет принят из поля 7 `CG_LOGIN.token` (fallback в `roles.game_ticket`,
450 тестов прошли).

**Кэш вместо докачки:** клиент не стартовал Sub-докачку сам; сцена требует
`scene/single/launchscene.data` из Sub. Предзаполнение кэша
(`Android/data/<pkg>/files/`) по схеме пилота:
- Sub ResData целиком (3.1 ГБ), Map только `Zc_jianxiancheng.poles` (сцена 11),
  Puf только три общих бандла (1.4 ГБ); Update на устройстве удалён как
  ненужный (роль-окно рендерилось и без него), `VersionData/Update.info` —
  EN-фильтр издательского индекса (65 записей, как в пилоте).
- Ловушки: (1) места на /data (20 ГБ) не хватает на полный кэш 8.9 ГБ —
  minimale-набор ~4.6 ГБ; (2) `Utils.CleanCacheSourceByBigVersion` удаляет
  кэш на ПЕРВОМ запуске после установки (keyAppVersion пуст) — сначала
  холостой первый запуск, потом seeding; (3) после uninstall+install uid
  меняется (10214→10215) — chown заново; (4) `rm -rf /data/incremental/*`
  ломает backing-store установленного APK (incremental-fs mount) —
  libmain.so not found, лечится переустановкой; НЕ трогать /data/incremental.

**Мелькающие окна при загрузке (наблюдение пользователя):**
- Системное `GrantPermissionsActivity` (~600 мс): на Android 14 в запросе
  нет выдаваемых разрешений (legacy STORAGE) → viewModel пуст → авто-закрытие.
  Косметика; RECORD_AUDIO выдан через `pm grant`.
- Внутриигровое окно анонсов: клиент тянет
  `1799/res_zs/notice_EN/Android_Notice/Android_Notice.txt`, получал 404 →
  окно мелькало. Добавлен пустой файл на CDN (200) — мелькание устранено.

**Осталось:**
- [ ] Кадр мира после Enter (сцена 11) и подтверждение `game_scene_acknowledged`.
- [ ] Проверить, что окно анонсов больше не мелькает (пустой notice).
- [ ] Коммит этапа.

## Прогон варианта 2 (listener3, 19.12 00:02–00:04)

Эквивалентность варианту 1 подтверждена живым прогоном:

```
00:02:42.503 PwmAuthListener: initSDK: stock callbacks bound to bridge, WPSDK got mocks
00:02:42.527 TOFU: fingerprint confirmed (CA restored from prefs)
00:02:42.609 CDN from server: http://127.0.0.1:19544   (resume: /session/refresh)
00:02:43.288 onLogin held until Unity doLogin
00:02:50.251 isEnableUpdate -> 0 (loginCompleted=false)
00:02:52.492 markLoginCompleted (+10 с)
00:03:13.288 onLogin -> Unity (страховочные 30 с; доставка через штатный $3)
00:03:53.446 gameGetServerListSuccess (формы до CDN)
00:04:16     game_login_accepted roles=2
00:04:26     game_role_selected role_id=1, game_scene_assigned scene=11
00:04:27     Load Scene Bundle Error: scene/single/launchscene.data (известный стопор мира)
```

Уроки доступа (два `IllegalAccessError` в listener1/listener2):
- штатное поле `SDKService.unity3DActivity` — private static: читать только
  рефлексией (compile-time stub public, рантайм — нет);
- штатные `SDKService$3/$4` — package-private (access 0x0000): конструировать
  только рефлексией (`getDeclaredConstructor(SDKService.class)` +
  `setAccessible`), вызывать через публичный интерфейс WPSDK;
- d8: не flattening-копировать классы в плоскую папку — одноимённые классы
  разных пакетов затирают друг друга и ломают nest-hostresolution;
  передавать файлы из дерева пакетов;
- self-test `build.sh` применяет бандл к dialog-приложению: патчи авторизации
  не должны deklarировать совместимость с `lab.pwm.dialog` (убрана из обоих kt).

## Вход в мир: корневая причина (probe 19.12)

- Сцена 11 и сцена 12 (Archosaur из профиля) дают **одинаковый** запрос
  `scene/single/launchscene.data` → `Load Scene Bundle Error` → SIGABRT
  UnityMain. Значит `launchscene` — базовый бандл любой сцены, не зависит
  от scene id; подбор «валидного сцены» гипотезу не подтвердил.
- `launchscene`/`deps_scene_*` отсутствуют во всём Google Play-комплекте
  (base.apk, main.252, patch.252), в индексах CDN (зеркало и живые индексы
  издателя), в литералах il2cpp и во всех 2566 таблицах table.data.
  По clients.md: patch.252 ⊂ assets AppGallery (32881 из 32882), а
  main.252 = Sub-контент; недостающие бандлы — дельта AppGallery-пакета,
  где они встроены. Пилотные входы в мир делались на AppGallery-пакете.
- Решение: скачать AppGallery APK (прямая ссылка Huawei, 1 974 479 306 байт,
  SHA-256 409f17d5…), извлечь дельту бандлов и подложить в кэш/ APK.
- **ПОПРАВКА (19.12, позже):** гипотеза «дельта AG содержит launchscene»
  **опровергнута**. AG-APK == patch OBB один-в-один (32095 файлов, 7 каталогов,
  байт-в-байт одинаковый UnityFS-индекс `assets/ResData/ResData`), каталога
  `scene/` и файла `launchscene` в AG **нет**. `launchscene.data` нет и в
  `scene/single` main OBB (34 файла, все `fb_*/jy_*/empty_*`), и в скачанном
  кэше оригинала. Извлечение «дельты из AG» ничего не даёт; EMBED=3 (встроить
  `scene/single`) обречён по построению. Актуальное расследование и программа
  разбора обоих APK — [world-entry-investigation.md](world-entry-investigation.md).
- Попутные fixes: `Bridge.tryResume` считал 401-тело ошибки успехом
  (проверял только null) → после рестарта сервера клиент не перелогинивался;
  теперь успех только при `access_token` в ответе. `adb reverse` залипает
  после переустановки APK — пересоздавать туннели перед прогоном.

## Диск эмулятора 50 ГБ (19.12)

Userdata эмулятора **шифрован at rest** (Android 14): raw-конверт qcow2 не
содержит ext4-суперблока, `resize2fs` с хоста невозможен. Рабочая процедура:
1. `adb emu kill` (graceful, fs чистая);
2. `qemu-img resize userdata-qemu.img.qcow2 50G` (виртуальный диск, данные целы);
3. `config.ini`: `disk.dataPartition.size=50G`;
4. холодный boot; при необходимости `su 0 resize2fs <dm-устройство /data>`
   из гостя (ext4 online resize по расшифрованному mapper-устройству).
Хостовые sudo/root не нужны. Скрипт: `work/resize-avd-finish.sh`.
Лабораторный кэш на время работ отложен в `/data/local/tmp/lab-cache-hold/`.

## Прогон оригинала у издателя (19.12, захват состояния)

- Регион: гостевой вход без прокси → `Your region is not supported.(20024869)`.
  Прокси пользователя (США/НЛ) снимает блокировку.
- `-http-proxy` эмулятора (даже с валидным auth) → клиент сам себя убивает
  (SIG 9 себе) через ~2 с после init. Рабочая схема: локальный CONNECT-релей
  `experiments/morphe/lab/proxy-relay.py <env-file>` на 127.0.0.1:8899 +
  `settings put global http_proxy 10.0.2.2:8899` + exclusion-list
  `global_http_proxy_exclusion_list` для localhost/10.0.2.2 и доменов
  Google/AppsFlyer/Facebook (иначе тоже self-kill). Секреты — только в
  `/data/pwmobile/proxy.env`, в репозиторий не попадают.
- Штатный домашний экран показывает полный ряд кнопок: Аккаунт, карточка,
  видео, поддержка (наушники), Fix Client, New Server, Switch — в лабе не
  хватает Аккаунт/поддержки/New Server: гейт видимости сидит в состоянии
  SDK/конфиге, не в наших редиректах.
- Анонсы издателя: `1799/res_zs/notice_EN/Android_Notice/Android_Notice.txt`,
  формат NGUI `<TextArea>Maintenance^-1^-1^[ff0000]…`; файл скопирован в
  `work/cdn-serve/…` — лаба теперь показывает реальные анонсы.
- Докачка Sub у оригинала: диалог `2002282KB` (~1955.4M), скорость ~1.5 МБ/с;
  URL тел в RecordEvent не пишутся (только индексы/версии).
- План: после входа оригинала в мир вынуть его `files/` (VersionData +
  докачанные бандлы) и `shared_prefs` (su) и воспроизвести состояние в лабе.
- **Итог захвата**: оригинал вошёл в мир (гость, США-прокси), кэш 4.2 ГБ и
  prefs вынуты (`work/stock-state/`, скрипт `work/pull-stock-state.sh`).
  В кэше оригинала **нет** `launchscene.data`, и в его logcat **нет**
  `Load Scene Bundle Error` — штатный клиент этот бандл не запрашивает.
  Лаба (GP-база 85 МБ + встроенные ассеты OBB) запрашивает и падает SIGABRT
  даже с кэшем и prefs оригинала. Отличие от успешных Windows-пилотов:
  они собирались на **AppGallery-базе** со встроенными базовыми ресурсами.
  Гипотеза: путь загрузки сцен зависит от базы пакета (split/OBB-режим GP
  против embedded AG). Проверка: listener5 = Morphe-патч поверх AG-базы
  (`EMBED=0`, ассеты не встраиваются), кэш = состояние оригинала.
- Оригинал, захват logcat и прокси-релей выключены; прокси в госте снят.
- **Гипотеза OBB (listener6)**: лаба падает на `launchscene.data` и на GP-,
  и на AG-базе со встроенными ассетами; оригинальный GP-клиент с
  примонтированными OBB входит в мир. Встраивание ассетов + исключение
  `unity_obb_guid` не эквивалентно монтированию OBB: ветка разрешения путей
  бандлов зависит от presence OBB. Сборка «только из Google Play-файлов»:
  GP-base APK без встраивания (`EMBED=0`), OBB `main.252/patch.252` под
  именем `local.pwrd.pwm` в `Android/obb/local.pwrd.pwm/`, grants
  READ/WRITE_EXTERNAL_STORAGE (Unity проверяет флаг permission, хотя на
  Android 14 свой obb-каталог читается и без них). Проверка: listener6.
- Диагностика отказа игрового входа: временные `game_login_debug` /
  `game_reject_reason` в `global_game.py`; отказ оказался маршрутизацией:
  prefs оригинала `LastIP/LastPort/LastServerID` уводили клиента на
  «последний сервер» издателя; после их удаления — `game_login_accepted`.

## Жизненный цикл билета и политика сервера

- Билет выдаётся при **pre-login** (+0.2 с от старта), `onLogin` держится до
  `doLogin` из Unity либо страховочных 30 с. На GP-ветке `doLogin` вызывает
  `ServerChooseWindow`; на AG-ветке START шлёт `CG_LOGIN` **напрямую** из
  токена, закэшированного при `onLogin`, без `doLogin` — поэтому
  перевыпуск по `doLogin` там не срабатывает.
- Симптом: пользователь проводит в меню > `TICKET_SECONDS` →
  `game_reject_reason: expired` → диалог «Failed to connect to the server».
- **Политика лаб-сервера (исправление)**: `redeem_ticket` не проверяет
  возраст билета; билет одноразовый (pop из store) и живёт вместе с сессией
  (`sign_ins.admit`). `TICKET_SECONDS = 120` остаётся только для pruning
  неиспользованных билетов при выдаче. Защита от replay — одноразовость и
  проверка сессии, а не возраст.
- Для веток с `doLogin` добавлен `Bridge.reissue()` (свежий билет в момент
  запроса входа) + `SDKServiceOverride.triggerLogin` выбирает
  reissue/login по `isAuthCompleted()`.
- Временная диагностика `game_login_debug` (поля пакета, длина билета)
  подтвердила: билет 32 байта в поле 7 `CG_LOGIN.token`, поле 6 = account.

## OBB / guid и состояние SDK (находки listener5–7)

- В GP-базе два guid-файла: `assets/bin/Data/unity_app_guid` и
  `assets/unity_obb_guid`; в AppGallery single-APK **только**
  `unity_app_guid`. Наличие `unity_obb_guid` переключает Unity в OBB-режим
  разрешения путей бандлов. Embedded-сборка без удаления этого файла идёт
  по OBB-ветке и требует `scene/single/launchscene.data`, которого нет ни в
  одном пакете → SIGABRT. Флаг сборки `DROP_OBB_GUID=1` убирает файл.
- listener6 (GP + OBB в `Android/obb/local.pwrd.pwm/` + grants) тоже падает
  на launchscene → одного OBB недостаточно; отличие оригинала — живое
  состояние WPSDK (конфиг/сессия). Внутренние `files/` и `databases/`
  оригинала скопированы в лабу (`work/stock-internal/`) — проверка listener7.
- Анонсы: издательский файл сохранён (`work/notice-publisher.txt.bak`);
  при 200 окно блокирует тапы, при 404 — мелькает и скрывается (используется
  в прогонах). Полный ряд кнопок домашнего экрана появляется на AG-базе
  с воспроизведённым состоянием оригинала.

## Корневые причины падения при входе в мир (найдены 19.12)

1. **Имя OBB против versionCode патча.** Morphe-identity ставит
   `versionCode=17990` (как AppGallery), а OBB были положены как
   `main.252.local.pwrd.pwm.obb` → Unity ищет `main.17990.…`, не находит,
   не монтирует OBB и разрешает пути бандлов из APK → `launchscene.data`
   (которого нет ни в одном пакете) → SIGABRT. Оригинал GP имеет
   versionCode 252 и OBB 252 → монтирует → входит в мир. Лечение: OBB
   переименованы в `main.17990/patch.17990.local.pwrd.pwm.obb`; для
   single-APK (`DROP_OBB_GUID=1`) OBB не нужны вовсе.
2. **Enter до завершения докачки Sub/Puf.** `cdn-resources.md`: при
   смонтированном OBB клиент пропускает 975 тел Sub; без OBB докачивает
   их. Вход в мир возможен только после полной докачки; преждевременный
   Enter даёт тот же launchscene-аборт. Маркер готовности окна ролей —
   `RoleChooseWinOpen` (не `gameUpdateAssetSuccess`, который срабатывает
   раньше, на слое Update). Драйвер `lab/drive-client.sh` обновлён.
3. **Morphe сам удаляет `assets/unity_obb_guid`** при патче (в global.apk
   есть, в patched.apk нет) → любой Morphe-APK работает в embedded-режиме
   и никогда не монтирует OBB. Поэтому OBB-вариант лабы бесперспективен;
   рабочая комплектация — single-APK с встроенными patch-ассетами
   (`EMBED=1`, как AppGallery-образец 1.97 ГБ) + докачка Sub/Puf с CDN.
   listener5/6/7 падали именно из-за неполного embedded-набора при
   отсутствии guid.
4. Дополнительно: политика билета (возраст не проверяется), маршрутизация
   через `LastIP/LastPort` prefs оригинала, регион-блок гостя (прокси).

## Следующие шаги

1. ~~Прогон варианта 2 (listener1)~~ — выполнено (listener3), эквивалентность
   подтверждена; fixes закоммичены.
2. Вход в мир: ~~извлечь дельту бандлов из AppGallery-пакета~~ — подход
   опровергнут (в AG нет `launchscene`). Актуальный план: офлайн-разбор логики
   разрешения путей сцен из обоих APK, поиск источника имени `launchscene` и
   условия OBB/embedded-ветки. См.
   [world-entry-investigation.md](world-entry-investigation.md).
3. Кнопки домашнего экрана: гейты видимости по
   [morphe-home-ui-controls.md](morphe-home-ui-controls.md) (после авторизации).
4. Коммит этапа и пуш ветки `auth`.

## Команды (цикл итерации)

Полный цикл сборки final16: `bash /data/pwmobile/work/build-final16.sh`
(javac + d8 → classes9.dex → APK с ассетами patch.252 + common из main.252 →
zipalign → apksigner → install → launch). APK обязан быть < 4 ГБ:
zipalign и Android не принимают ZIP64.

```bash
# 0. Переменные
export ANDROID_HOME=/data/pwmobile/android-sdk
export MORPHE_DESKTOP=/data/pwmobile/tools/morphe-desktop-2.7.0-all.jar
BT=$ANDROID_HOME/build-tools/36.0.0
ADB=$ANDROID_HOME/platform-tools/adb
API=$ANDROID_HOME/platforms/android-37.0/android.jar

# 1. MPP (только при смене fingerprints)
cd /data/pwmobile/PWMobile/experiments/morphe
bash build.sh /data/pwmobile/work/mpp-rebuildN

# 2. Morphe patch (только при смене MPP)
WORK=/data/pwmobile/work/morphe-rN
java -jar $MORPHE_DESKTOP patch --unsigned \
  -p /data/pwmobile/work/mpp-rebuildN/identity.mpp \
  -o $WORK/patched.apk /data/pwmobile/work/xapk/global.apk

# 3. DEX (auth + zeus stubs) — внутри build-final16.sh
cd /tmp/stubs9
javac --release 17 -encoding UTF-8 -classpath "$API" -d authbuild \
  com/wm/shh/zx/SDKService.java com/unity3d/player/UnityPlayer.java \
  /data/pwmobile/PWMobile/experiments/morphe/auth/{SDKServiceOverride,PlatformHelperOverride}.java \
  /data/pwmobile/PWMobile/experiments/morphe/auth/Bridge.java
cp build/com/unity3d/player/UnityPlayer.class fullbuild/
cp build/com/zeus/androidkeepalive/KeepAliveManager.class fullbuild/
cp build/com/zeus/zeusnativedownloader/*.class fullbuild/
cp authbuild/lab/pwm/auth/*.class fullbuild/
$BT/d8 --min-api 26 --lib "$API" --output fullbuild fullbuild/*.class

# 4. APK: patched + classes9.dex + assets patch.252 + assets/ResData/common из main.252
#    (полный main.252 даёт 4.03 ГБ → ZIP64 → zipalign отказывает)

# 5. Zipalign + sign
$BT/zipalign -f 4 $WORK/finalN.apk $WORK/finalN-aligned.apk
$BT/apksigner sign --ks /data/pwmobile/work/morphe-global/r7.p12 \
  --ks-pass pass:pwm123 --key-pass pass:pwm123 --ks-key-alias 1 \
  --out $WORK/global-finalN.apk $WORK/finalN-aligned.apk

# 6. Серверы
cd /data/pwmobile/PWMobile && nohup uv run --project prototype \
  python3 experiments/morphe/api/serve.py \
  --folder /data/pwmobile/work/pwm-tls --mode plain --roster \
  > /data/pwmobile/work/serve.log 2>&1 &
nohup python3 /data/pwmobile/work/cdn-http-server.py \
  > /data/pwmobile/work/cdn-http.log 2>&1 &

# 7. Установка + запуск
$ADB install -r $WORK/global-finalN.apk
$ADB reverse tcp:19544 tcp:19544
$ADB reverse tcp:19545 tcp:19545
$ADB reverse tcp:19546 tcp:19546
$ADB reverse tcp:19547 tcp:19547
$ADB shell pm clear local.pwrd.pwm
$ADB logcat -c
$ADB shell am start -n local.pwrd.pwm/com.wanmei.pwim.UnityPlayerActivity
```

## Известные ограничения

- `/system` read-only (verity mode) — CA в system store через `su` не работает.
- Сетевой конфиг APK: только `cleartextTrafficPermitted=true`, targetSdk 36 →
  пользовательские CA не доверяются; CDN в лабе отдаётся по HTTP.
- `adb reverse` работает и для native socket (nc-контроль), гипотеза
  «Zeus не ходит через reverse» опровергнута.
- Адрес CDN обязан содержать схему (`http://…`/`https://…`): без схемы
  Unity падает локально за ~85 мс без сетевых попыток.
- APK < 4 ГБ и без ZIP64: zipalign/Android не принимают ZIP64. Данный
  Python 3.10 пишет лишние ZIP64 extra при offset > 2^31 — в сборке
  поднят `zipfile.ZIP64_LIMIT = (1<<32)-1` (все значения влезают в 32 бита).
- Android 14 отказывает в READ/WRITE_EXTERNAL_STORAGE → OBB не монтируются;
  нужные ассеты OBB встраиваются в APK (patch.252 целиком + common main.252).
- `Log.d` от game process невидим в logcat; использовать `Log.i`+.
- `/tmp` волатилен — артефакты в `/data/pwmobile/work/`.
- OBB на эмуляторе (`patch.252.local.pwrd.pwm.obb`) не нужен — assets в APK.
