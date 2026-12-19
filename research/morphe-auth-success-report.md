# Отчёт: успешная авторизация в Global 1.799.0 через Morphe-патч

Дата: 18.12.2026, итерации final12–final18. Целевой APK: Global Google Play
1.799.0 (vc=252, SHA-256 `aff0d52a2b4185064058c14da4d330ff7fe9034e1fa919b012f186444b95283a`).
Живой журнал итераций: [morphe-auth-integration.md](morphe-auth-integration.md).

## 1. Что подтверждено живым прогоном

| Шаг | Доказательство |
|---|---|
| TLS-доверие TOFU | `TOFU: first trust established, fp=cd611b3c…` (+30 мс от старта) |
| HTTPS-логин | сервер: `REPLY … /session 201`, `/session/ticket 201` (+0.2 с) |
| CDN от сервера | `CDN from server: http://127.0.0.1:19544` (поле `cdn` билета) |
| Пропуск докачки до форм | `isEnableUpdate -> 0 (loginCompleted=false)` на запросе Unity (+5 с) |
| Формы ДО загрузки ресурсов | домашний экран Unity: `[1S] Local Lab`, `Select Server`, `START` — кадр `work/final16-screen1.png`; ни одного запроса тел ресурсов до этого |
| Список миров с локального CDN | `gameGetServerListSuccess`, в журнале CDN `GET …/Android_ZS.txt 200` |
| Вход по кнопке формы | `jniCall doLogin` → `onLogin -> Unity` (held-билет отпущен) |
| Игровой TCP-вход | сервер: `game_login_accepted roles=2` → `RoleChooseWindow` (кадр `work/final18-screen4.png`) |
| Выбор роли и сцена | `game_role_selected role_id=1`, `game_scene_assigned scene=11 instance=1 position=(206.42, 323.463, 201.0)`, клиент получил `GC_ENTER_SCENE` |

Вход в мир после назначения сцены пока не завершён: клиенту не хватает
бандлов `scene/single/launchscene.data` и `common/deps_scene_*.data`, которых
нет ни в Google Play-дистрибутиве, ни на CDN издателя (все варианты путей —
404); это отдельная открытая задача, не связанная с авторизацией.

## 2. Диаграмма переопределённых методов

Патч Morphe (`experiments/morphe/auth/PwmAuthPatch.kt`, 8 fingerprint-ов)
перенаправляет точки входа WPSDK на наш модуль `lab.pwm.auth`
(`SDKServiceOverride`/`PlatformHelperOverride` + `Bridge`, инжектятся как `classes9.dex`). Штатные
библиотеки Unity и WPSDK не изменены; WPSDK остаётся в APK, но его пути
запуска мертвы.

```mermaid
flowchart TD
    subgraph Unity["Unity C# (il2cpp, не изменён)"]
        J["PlatformHelper.jniCall(func, json)"]
        DL["SDKService.doLogin()"]
        DLO["SDKService.doLogout()"]
        UC["SDKService.enterUserCenter()"]
        CDN["PlatformHelper.getCDNUrlList()"]
        IP["PlatformHelper.getCDNIP()"]
        EU["PlatformHelper.isEnableUpdate()"]
        UD["PlatformHelper.getDeviceUDID()"]
    end

    subgraph Patch["Morphe-патч (classes7.dex)"]
        J -->|"хвост после Log.d"| H["PlatformHelperOverride.onJniCall(v2, v3)"]
        DL -->|"замена тела с 0"| A1["SDKServiceOverride.doLogin()"]
        DLO -->|"замена тела с 0"| A2["SDKServiceOverride.doLogout()"]
        UC -->|"замена тела с 0"| A3["SDKServiceOverride.enterUserCenter()"]
        CDN -->|"замена тела с 0"| A4["PlatformHelperOverride.cdnUrlList()"]
        IP -->|"замена тела с 0"| A5["PlatformHelperOverride.cdnIp()"]
        EU -->|"замена тела с 0"| A6["PlatformHelperOverride.isEnableUpdate()"]
        UD -->|"замена тела с 0"| A7["PlatformHelperOverride.deviceUDID()"]
    end

    subgraph Ours["classes9.dex (наш модуль)"]
        H -->|"lazy ensureBridge + switch func"| B["Bridge"]
        A1 --> B
        A2 --> B
        A3 --> B
        A4 --> B
        A6 --> B
        A7 -->|"константа lab-udid"| CG["CG_LOGIN.bimac"]
        B -->|"HTTPS + TOFU"| S["локальный сервер serve.py :19545"]
        B -->|"UnitySendMessage AndroidHelper.onLogin"| U2["Unity: LoginData.SetAccountInfo"]
    end
```

### Таблица методов и техника патча

| Класс | Метод | Сигнатура / access | Техника | Куда ведёт | Зачем |
|---|---|---|---|---|---|
| `SDKService` | `doLogin` | `()V` PUBLIC | замена тела, инструкции с 0 | `SDKServiceOverride.doLogin` → `Bridge.login` + release | вход без WPSDK-форм |
| `SDKService` | `doLogout` | `()V` PRIVATE | замена тела с 0 | `Bridge.logout` | выход и сброс CDN |
| `SDKService` | `enterUserCenter` | `()V` PUBLIC | замена тела с 0 | `Bridge.userCenter` | кабинет (stub) |
| `PlatformHelper` | `jniCall` | `(String,String)String` PUBLIC STATIC | **хвост**: `invoke-static {v2,v3}` сразу после ведущего `Log.d`; штатный диспетчер сохраняется | `onJniCall`: lazy-инициализация Bridge + маршрутизация `doLogin/login/doLogout/logout/enterUserCenter` | единственный хук на все вызовы Unity; регистрация `v2=func, v3=json` (сдвиг регистров статического метода) |
| `PlatformHelper` | `getCDNUrlList` | `()String` PUBLIC | замена тела с 0 | `Bridge.cdnUrlList` | CDN только от сервера после логина |
| `PlatformHelper` | `getCDNIP` | `()String` PUBLIC | замена тела с 0 | `""` | без IP-пиннинга |
| `PlatformHelper` | `isEnableUpdate` | `()String` PUBLIC | замена тела с 0 | `"0"` до `markLoginCompleted`, затем `"1"` | гейт «сначала формы, потом докачка» |
| `PlatformHelper` | `getDeviceUDID` | `()String` PRIVATE | замена тела с 0 | константа `lab-udid-000000000001` | штатное тело читает карту WPSDK `getDFUniqueIDs()["udid"]` → null → `CG_LOGIN.bimac` null → `ArgumentNullException` при сериализации login-кадра |

`SDKService.init(Activity)` НЕ патчится: append после штатного тела ломает
верификацию D8 (последний регистр — `Display`, не `Activity`). Вместо этого
Bridge инициализируется лениво из первого `jniCall`/CDN-геттера через
рефлексию к приватному статическому `SDKService.unity3DActivity`.

### Как собран патч

1. MPP: `bash experiments/morphe/build.sh <outdir>` → `identity.mpp`.
2. `java -jar morphe-desktop-2.7.0-all.jar patch --unsigned -p identity.mpp -o patched.apk global.apk`
   (переписанные методы попадают в `classes7.dex`).
3. `classes9.dex`: javac (`--release 17`, android-37) наших `Bridge`/Override-классов
   против stub-ов `SDKService`/`UnityPlayer` + stub-ы Zeus-хелперов
   (`com.zeus.androidkeepalive.KeepAliveManager`, `com.zeus.zeusnativedownloader.*` —
   настоящие Java-классы Zeus отсутствуют в DEX, нативный
   `libzeushttpdownloader.so` = libcurl 7.83.1 + OpenSSL 3.0.3 ищет их по JNI);
   все `.class` плоско в одну папку → `d8 --min-api 26`.
4. Инжекция в APK: `classes9.dex` + ассеты `patch.252` целиком +
   `assets/ResData/common/` из `main.252` + `depstexture_0..7` из CDN-зеркала
   (Android 14 не даёт монтировать OBB: отказ READ_EXTERNAL_STORAGE).
   APK 3.71 ГБ; `zipfile.ZIP64_LIMIT = (1<<32)-1` — иначе данный Python пишет
   лишние ZIP64-extra при offset > 2^31, а zipalign/Android их не принимают.
5. `zipalign -f 4` + `apksigner` (ключ `work/morphe-global/r7.p12`).

## 3. Сначала авторизация, потом ресурсы

Хронология живого прогона (final18, старт 22:39:10):

```mermaid
sequenceDiagram
    participant U as Unity
    participant A as Override-классы/Bridge
    participant S as serve.py (HTTPS 19545)
    participant C as CDN (HTTP 19544)
    participant G as игровой TCP 19546
    U->>A: первый jniCall (+0.05 с)
    A->>S: TOFU handshake, fp CA в SharedPreferences
    A->>S: POST /session (201) [+0.2 с]
    A->>S: POST /session/ticket (201) → ticket + cdn
    Note over A: onLogin HELD (билет готов, но не отправлен)
    U->>A: isEnableUpdate? (+5 с)
    A-->>U: "0" → Unity пропускает проверку обновления
    Note over A: markLoginCompleted (+10 с) → далее "1"
    U->>C: GET conf/serverlist/Android_ZS.txt (200)
    U->>U: домашний экран: Select Server / START (формы!)
    U->>U: окно анонсов (notice с CDN)
    U->>A: jniCall doLogin (кнопка START)
    A-->>U: UnitySendMessage onLogin "local\t<ticket>"
    U->>G: TCP + CG_LOGIN (ticket в поле 7)
    G-->>U: GC_LOGIN_RET (2 роли)
    U->>G: CG_SELECT_ROLE → GC_ENTER_SCENE (scene 11)
```

Механика гейта:

- `isEnableUpdate()` возвращает `"0"`, пока не вызван `markLoginCompleted()`.
  Unity спрашивает его один раз на ~+5 с и при `"0"` идёт
  `FinishCheckRes → LoadServerList` **без** `gameResReqBegin`/докачки.
- `markLoginCompleted()` планируется в `Bridge.init` на +10 с от старта:
  после запроса Unity, но до post-login проверок Sub/Puf.
- `onLogin` держится (`holdUser/holdToken`) до запроса `doLogin` из формы
  Unity (или страховочных 30 с), поэтому окна логина видны до любого
  обмена билета; `authCompleted` гарантирует единственный билет
  (повторный `doLogin` только отпускает held-callback).
- До логина `getCDNUrlList`/`getCDNIP` возвращают `invalid.invalid` —
  загрузки быстро падают, локального зеркала «по умолчанию» нет.

## 4. Подстановка CDN

- Адрес НЕ хардкодится: `Bridge.finishLogin` читает поле `cdn` ответа
  `/session/ticket` и кладёт в SharedPreferences (`KEY_CDN`).
  `cdnUrlList()` возвращает его; до логина — `invalid.invalid`.
- Сервер (`serve.py`) отдаёт `game.cdn_address = "http://127.0.0.1:19544"`.
- **Схема обязательна**: без `http://` Unity падает локально за ~85 мс
  (`errorCode "Can"`, ни одной TCP-попытки). Штатное значение в
  resources.arsc — `https://patch.playperfectworld.com`, т.е. со схемой.
- **Транспорт HTTP**: сетевой конфиг APK — только
  `cleartextTrafficPermitted=true`, targetSdk 36 → пользовательские CA не
  доверяются; Unity импортирует корни из Java TrustManagerFactory
  (`libunity.so` RVA 0x836990), т.е. системный store, куда lab CA не попасть
  (`/system` read-only, verity). HTTPS-вариант CDN сохранён
  (`work/cdn-https-server.py`) для будущих опытов с системным CA.
- `adb reverse tcp:19544..19547` — клиент ходит на loopback эмулятора;
  проверено, что reverse работает и для native-сокетов (nc-контроль).
- Дерево CDN `work/cdn-serve/1799/…`: `conf/serverlist/Android_ZS.txt`
  (шаблон `experiments/global-local-world-list.txt`, мир 9999 →
  `127.0.0.1:19546`), `NewServerList_ZS.txt`,
  `res_zs/notice_EN/Android_Notice/Android_Notice.txt` (пустой — иначе окно
  анонсов мелькало на 404), `res_zs/res/Android/ASTC/{Update,Sub,Puf}ResPackage`.
- Игровой TCP-адрес приходит клиенту из списка миров (поле ip/port),
  билет — из `onLogin`; сервер читает билет из поля 7 `CG_LOGIN.token`
  (fallback в `pwm/protocol/roles.py:game_ticket`, поле 6 сохранено для
  диагностической ветки; 450 тестов прошли).

## 5. TOFU (доверие к CA)

Первый handshake — accept-all `SSLSocket`, из peer-chain берётся последний
сертификат (CA), DER → PEM + SHA-256 fingerprint в SharedPreferences.
Повторные запуски: trust-only контекст из кэшированного CA; смена fingerprint
останавливает вход. CA не в APK и не в коде. `CountDownLatch tofuLatch`
синхронизирует bootstrap и первый запрос (до 30 с).

## 5a. Билет игрового входа: выдача, доставка, политика

- Выдача при pre-login (+0.2 с); `onLogin` держится до `doLogin` из Unity
  либо страховочных 30 с, чтобы формы были видны до обмена билета.
- На GP-ветке `doLogin` вызывает `ServerChooseWindow`; на AG-ветке START
  шлёт `CG_LOGIN` напрямую из токена, закэшированного при `onLogin`.
  Поэтому для веток с `doLogin` добавлен `Bridge.reissue()` — свежий билет
  в момент запроса входа (`triggerLogin` выбирает reissue/login).
- Политика лаб-сервера: `redeem_ticket` не проверяет возраст билета
  (навигация в меню не ограничена); билет одноразовый и живёт с сессией
  (`sign_ins.admit`); `TICKET_SECONDS=120` — только pruning неиспользованных.
  Симптом старой политики: `game_reject_reason: expired` → диалог
  «Failed to connect to the server» при паузе в меню > 2 минут.
- Билет передаётся в поле 7 `CG_LOGIN.token` (32 байта), поле 6 — account;
  подтверждено временной диагностикой `game_login_debug`.

## 6. Артефакты

- Исходники патча: `experiments/morphe/auth/{PwmAuthPatch.kt,SDKServiceOverride.java,PlatformHelperOverride.java,Bridge.java}`.
- Вариант 2 (штатные listener-ы `$3/$4` как доставка, моки в WPSDK, патч
  `initSDK` вместо хвоста `jniCall`): `experiments/morphe/auth-listener/`.
- Сервер: `experiments/morphe/api/serve.py`; список миров:
  `experiments/global-local-world-list.txt`.
- Сборки: `work/build-final16.sh`, `work/build-final18.sh`, APK
  `work/morphe-r12/global-final18.apk`.
- CDN: `work/cdn-http-server.py`, `work/cdn-https-server.py`, `work/cdn-serve/`.
- Кадры: `work/final16-screen1.png` (формы до CDN), `work/final18-screen4.png`
  (окно выбора роли), `work/final18-world8.png` (окно анонсов).
- Кэш-скрипт (запасной путь для мира): `work/seed-cache.sh`.
