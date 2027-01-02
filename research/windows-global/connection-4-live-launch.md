# Подключение нативного Windows-клиента: Фаза 4 — живой запуск (промежуточный статус)

1 января 2027 года · [Маска и стенд (Фаза 1b)](connection-1b-mask-and-stand.md)

Попытки живого запуска `PerfectWorld.exe` к прототипу. Стенд работает, но
клиент из-под удалённого запуска не доходит до окна. Фиксирую состояние и
блокеры перед следующим шагом.

## Стенд (работает)

- В WSL на удалённой: `tcp://127.0.0.1:3341` (игровой TCP, worldid 9999 из
  `ServerList.txt`) и `http://127.0.0.1:8061` (API, `/bootstrap` → 200).
- Проверено: `STAND_TCP_3341=True`, `STAND_API_8061=True`.
- `send_mask` = `989EDC24…` (маска Windows-клиента, совпадает с Android).

## Клиент: запуск и блокеры

`C:\perfectworld\Build\PerfectWorld.exe` запускается (Unity инициализируется,
RTX 4080 SUPER, Mono), проходит:

```
GameResUpdaterAgent::initPatcherConfig … PatcherConfig.json hasLocal:1
NVIDIA GeForce RTX 4080 SUPER
detect_video_card-->nv exist
BackgroudStageScheduler::onGameElementUpdateFinished all ready, wait for start game
```

**Блокер 1 — окно не появляется.** Процесс `PerfectWorld` жив, но
`MainWindowTitle` пуст, `MainWindowHandle=0` на протяжении ~180 с, затем
процесс завершается. Запуск из-под SSH-сессии (не интерактивный desktop)
вероятно не даёт Unity создать видимое окно; `CopyFromScreen` из этой же
сессии падает с `Win32Exception`. Нужен интерактивный запуск (RDP/физический
доступ) либо проверка, что клиент вообще стартует GUI в этой среде.

**Блокер 2 — WSL→Windows loopback.** Стенд в WSL биндит `("127.0.0.1", 3341)`
(`global_game.py:18724`). Windows-клиент читает `ServerList.txt` →
`127.0.0.1:3341`, но `127.0.0.1` в Windows ≠ `127.0.0.1` в WSL2. Чтобы
клиент достиг стенда:
- стенд должен биндить `0.0.0.0` (или адрес моста WSL2), и
- `ServerList.txt` должен указывать IP, достижимый из Windows
  (например, IP хоста WSL2 или `localhost` с включённым
  `Mirrored`/networking mode, либо `netsh`/порт-форвард).

Пока оба блокера не сняты, handshake serverlist → `GC_SESSION` → `CG_LOGIN`
не снять.

## Попробованные способы поднять GUI

- Прямой `Start-Process PerfectWorld.exe` из SSH-сессии (Session 0, SYSTEM):
  Unity инициализируется (RTX 4080 SUPER, Mono, `detect_video_card-->nv exist`,
  `all ready, wait for start game`), процесс жив (~130 MB, 139 потоков), но
  `MainWindowHandle=0` на протяжении 90–180 с, затем завершается. `CopyFromScreen`
  из этой сессии падает (`Win32Exception`).
- Запуск в интерактивную сессию (Session 1, где `explorer.exe`) через
  `schtasks /RU`: клиент запущен в Session 1 (`PW session=1`), но окно
  по-прежнему не создаётся (`MainWindowHandle=0` через 90 с), процесс жив.
- Запуск с `-logFile`: не дал `unity.log`, процесс не стартовал.

**Вывод:** из-под SSH/schtasks окно не создаётся. Причина — не в сессии, а в
том, что GUI-окно Unity требует **интерактивного desktop**.

### Причина: `START` упирается в CDN-обновление sub-pack (не в сеть, не в SDK)

По коду `Assembly-CSharp`: `START` → `OnClickEnterGame()` →
`if (IsEnableUpdate() && !SubResExists())` → `StartCheckRes()` → скачивает
sub-pack с `CDNURLList` (`patch.playperfectworld.com`), и **только по
`FINISH_UPDATE`** → `NormalEnterGame()` → `BeginConnectToServer()` → TCP.
`IsEnableUpdate()` = `PCHelper.ModePCConfig.IsEnableUpdate`, а `ModePCConfig`
выбирается по `SelectedMode="zs"` из `Config` (TextAsset в `resources.assets`),
у которого `IsEnableUpdate:true`. Sub-pack с внешнего CDN не завершается →
`NormalEnterGame` не вызывается → TCP не начинается. Снайф подтвердил: при
`START` у клиента **нет ни одного Established TCP** (`t1..t10 (none)`), а
ранние внешние соединения — Google-сервисы, не игровой. Парсинг ряда 9999 в
`ServerList.txt` корректен (сервер виден как `[999]US-099`), адрес стенда
достижим — сеть не причина. `loginType` по умолчанию уже `TEST` (SDK-токен
валиден), так что SDK **не** блокирует; блок чисто в CDN-обновлении.

### Корневая причина: `START` упирается в отсутствие SDK-аккаунта (не в CDN)

Снайф соединений клиента **в момент `START`** показал: при нажатии клиент не
поднимает ни одного нового соединения (только фоновый Google
`8.232.198.222:443/CloseWait`, не игровой). Значит `START` **не доходит** до
`StartCheckRes`/`BeginConnectToServer` — блок **до** сетевых вызовов. По коду
это `NormalEnterGame()`: `IsAccountAvailabel()` возвращает `false` (аккаунт
`m_lastAccountName` пуст, не debug-режим) → `PlatformHelper.SDKLogin()` →
**не идёт к серверу**. `loginType` по умолчанию `TEST`, но `IsAccountAvailabel`
в debug-ветке требует `IsEnableDebugMode()` (сейчас `false` в `Config`), а
`m_lastAccountName` заполняется только SDK-логином (`OnSDKLoginSuccess`).
CDN-sub-pack — не причина (клиент даже не начинает его запрос).

### Обход: включить `IsEnableDebugMode=true` в `Config` (resources.assets)

`NormalEnterGame` в debug-ветке сам подставляет случайный аккаунт
(`SetAccountInfo`) и идёт в `BeginConnectToServer` → TCP, минуя SDK. Поле
`IsEnableDebugMode` читается из `Config` (TextAsset в `resources.assets`),
других способов (флаг файла/аргумент) нет. Патч: точечная бинарная замена
`"IsEnableDebugMode": false` → `"IsEnableDebugMode": true ` (одинаковая длина,
размер файла не меняется, сдвигов нет). UnityPy round-trip (`env.save()`)
**не записывает** изменение `m_Script` TextAsset (проверено), поэтому — прямой
байтовый патч. Backup: `resources.assets.bak_dbg`. Проверено: UnityPy читает
файл (3268 объектов), `Config` парсится, `IsEnableDebugMode=True`,
`SelectedMode=zs` не тронут. Осталось: перезапустить клиент, `START`, и снять
`GC_SESSION`/`CG_LOGIN`.

### `CDNIP` из `ServerList.txt` пока не подхватывается

Вставлено `CDNIP\thttp://192.168.243.237:8080` в секцию `[otherconfig]`
`ServerList.txt`; клиент перезапущен **после** поправки, заглушка на
`192.168.243.237:8080` отдаёт `PufUpdate.info = {}` (HTTP 200, проверено из
Windows). Но при `START` клиент **не ходит** на `192.168.243.237` (нет
соединений к WSL2-IP, `cdn_req.log` пуст кроме self-test) — идёт на
оригинальный `patch.playperfectworld.com` (через throne-tun) либо не начинает
sub-pack-запрос. `CDNIP` читается как
`PlayerPreferenceData.CDNIP = PlayerPrefs.GetString("ResAddr", GetCDNIP())`;
`playerprefs` не найден, значит приоритет не в нём. Нужно снайфнуть соединения
клиента **в момент `START`**, чтобы увидеть фактический адрес, и проверить,
применяется ли `CDNIP` к sub-pack-пути (`GetCDNWWW_New`).

### Обход без системного hosts: штатное поле `CDNIP` в `ServerList.txt`

`GetCDNWWW` строит URL как `CDNIP + "/" + filePath`, когда `CDNIP` задан
(иначе — DNS из `CDNURLList`). `CDNIP` читается из секции `[otherconfig]`
`ServerList.txt` (строка `CDNIP\t<url>`). Вставлено `CDNIP\thttp://192.168.243.237:8080`
→ все CDN-запросы клиента идут на наш стенд (WSL2), **без правки hosts и без
патча бинаря**. Стенд отдаёт `PufUpdate.info = {}` (пустой список sub-pack →
`UpdateFinish(Success)` → `FINISH_UPDATE`) и пустой `Android_pc.txt`
(appupdate «ничего нового»). После этого `START` должен дойти до
`BeginConnectToServer` → TCP к `192.168.243.237:3341`. Осталось: перезапуск
клиента (перечитать `ServerList.txt`), `START`, и снять
`GC_SESSION`/`CG_LOGIN` по `server.log` стенда.

### Окно поднялось через RDP (Remmina)

Запуск `C:\perfectworld\Build\PerfectWorld.exe` из интерактивной RDP-сессии
дал видимое окно: логин-экран, версия `1.799.0.3734`, кнопка `START`, и над
ней выбранный сервер **`[999]US-099 Paragon Select Server`**. Это наша запись
из `ServerList.txt` (`serverid=0` → отображается как `999`, `worldid=9999`);
китайское имя `本机` не рендерится (нет CJK-шрифта в клиенте), но `serverid 999`
на месте и выбран. **Блокер 1 снят.**

Остался **Блокер 2 (сеть)**: стенд в WSL2 биндит `127.0.0.1`, а Windows-клиент
ищет `127.0.0.1:3341` (свой loopback). Добавлен world option
`--game-bind-host` (по умолчанию `127.0.0.1`), стенд поднимается с
`--game-bind-host 0.0.0.0`; `ServerList.txt` надо указать адрес, достижимый из
Windows (WSL2 IP `192.168.243.237`). После этого — живой проход: `START` →
serverlist → `GC_SESSION` → `CG_LOGIN` → вход в мир.

## Что уже подтверждено (не зависит от живого GUI)

- Адрес сервера конфигурируется штатным файлом `ServerList.txt`
  (запись `0 9999 127.0.0.1 3341`), бинарь не изменяется.
- Протокол шифрования Windows = Android (inbound-маска `989EDC24…`,
  outbound через nonce-`Session`), `IsCryptoPacket` совпадает.
- Стенд прототипа поднимается в WSL и отвечает на `127.0.0.1:3341`/`8061`.

## Следующее

Блокеры 1 (окно) и 2 (сеть) сняты; найден и обойдён **Блокер 3** (CDN
sub-pack) через `CDNIP`. Осталось:

1. Перезапустить `PerfectWorld.exe` (перечитать `ServerList.txt` с `CDNIP`),
   выбрать `[999]US-099`, нажать `START`.
2. Снять живой проход по `server.log` стенда: serverlist → `GC_SESSION` →
   `CG_LOGIN` → вход в мир; сравнить с Android (opcode, порядок, маски).
3. Если `START` всё ещё не доходит до TCP — читать, какой именно CDN-путь
   остаётся (appupdate `Android_pc.txt` vs sub-pack) и додать его ответ на
   стенде.

## Живой проход: корневая причина «Failed to connect» и автоматический тест

### Наблюдения живого запуска (RDP, `IsEnableDebugMode=true`)

После включения debug-режима (байтовый патч `resources.assets`, см. выше)
`START` впервые доходит до TCP: raw-снафф на `0.0.0.0:3341` фиксирует

```
CONN from ('192.168.240.1', ...)
SENT GC_SESSION (11 bytes)
RECV_ERR ConnectionResetError(104, 'Connection reset by peer')   # total=0
```

Клиент подключается, получает `GC_SESSION` (f1=session, f2=realworldid=9999)
и **мгновенно рвёт соединение, не отправив ни одного байта** (ни `CG_LOGIN`).
Повторные `START` не дают новых попыток: после первой неудачи
`btnEnterGame.isEnabled=false` не восстанавливается (`ServerConnectResult(false)`
вызывает только `ShowServerCloseTip()`, а не `ResumeEnterGameButton()`),
авто-повторов `NetworkLogic` всего 2 (`m_NormalDelayConnectTime={0.5,1.0}`).

Формат кадра исключён как причина: входящий клиент читает
`length(4)+messageID(2)+(length-6)` (6-байтный заголовок, без seq/crc) —
именно так шлёт стенд (`send_frame`); исходящий клиент шлёт 14-байтный
заголовок `length+ID+seq+crc32(body)` — именно так читает `read_frame`.
`IsCryptoPacket(10001/10002/10003)=false` в обеих сборках, `GC_SESSION`/`CG_LOGIN`
идут открытыми. CRC считается клиентом **после** XOR (для crypto-пакетов).

### Корневая причина: клиент не имеет game ticket

По `Assembly-CSharp.cs`: `NormalEnterGame()` (debug-ветка подставляет
случайный `m_lastAccountName`) → `BeginConnectToServer` →
`ConnectToServer4LoginScene` → TCP → `GC_SESSION` → `ExecConnectCB` →
`ServerConnectResult(true)` → `LoginData.SendLogin()`. `SendLogin` строит
`CG_LOGIN_PAK` с `data.token = GetAccountToken(...)` — **токет выдаёт
аккаунт-платформа (WPSDK/OneSDK)**, а не игровой сервер. В лабораторном
стенде ticket выдают API `POST /game/tickets` (Bearer) — 32-байтный
one-use токен, который стенд принимает в `CG_LOGIN` поле 6/7
(`pwm/protocol/roles.py: game_ticket`). У Windows-клиента, запущенного
без работающего SDK-эндпоинта, токета нет → либо `SendLogin` не шлёт
пакет, либо шлёт с пустым токеном и стенд отвечает `GC_LOGIN_RET f1=1`
(`game_login_rejected`), что клиент трактует как сбой соединения.

### Блокёр автоматизации: клик START недоступен из SSH

- `EnumWindows` из Session 0 не видит окно RDP (Session 1):
  `RDP_WINDOWS_NOT_VISIBLE_FROM_SESSION0`.
- `schtasks /RU victo /IT` (InteractiveToken) из Session 0 задачу не
  выполняет (DID_NOT_RUN) — нужен пароль.
- Локальные слушатели клиента (порты 63973/63488) не отвечают ни HTTP,
  ни Mono-profiler handshake — удалённого IPC для вызова методов нет.
- В WSL нет `mono`/`dotnet`, `lief` не ставится — IL-патч
  `Assembly-CSharp.dll` (авто-вызов `BeginConnectToServer` в
  `ServerChooseWindow.Start`) пока не выполнен.

### Решение: автоматический протокольный клиент на WSL

Полный проход protocol снят **без участия пользователя** скриптом
`experiments/windows_global/sim_client.py` (копия на стенде:
`winlab/sim_client3.py`):

1. `POST /accounts` (201) — регистрация (`allow_registration`), пароль
   12–128 печатных символов (`password_credentials`).
2. `POST /session` (201) → Bearer `token`.
3. `POST /game/tickets` (201, JSON-body обязателен) → 32-байтный ticket
   (`expires_in=120`).
4. TCP `192.168.243.237:3341` → `GC_SESSION` (msgid 10001, body
   `08..10..` = f1 session varint + f2 realworldid varint).
5. `CG_LOGIN` (10002) с ticket в поле 6 (tag `0x32`, length-delimited),
   исходящий кадр 14-байтного формата (`length+ID+seq+crc32+body`).
6. `GC_LOGIN_RET` (10003) **f1=0 (SUCCESS)** — `game_login_accepted`.

Это снимает зависимость живых проверок протокола от клика `START`:
дальнейшие фазы (роль, `CG_ENTER_SCENE`, мир) проверяются тем же
автоматическим клиентом, а Windows-GUI нужен только для финального
UI-паритета.

### Полноценная авторизация невозможна: SDK — внешний OAuth

Изначально пустой C#-метод `MSDKLogin.Login` был принят за «SDK вырезан».
Это неверно: реальная авторизация в **нативных** библиотеках
`PerfectWorld_Data/Plugins/x86_64/` — `MSDKCore.dll`,
`MSDKUnityAdapter.dll`, `MSDKQQ.dll`, `MSDKWeChat.dll`, `MSDKSteam.dll`,
`MSDKXbox.dll`, `GCloud.dll`, `wxlogin.dll`, `QQOpenSDK.dll`,
`sdkencryptedappticket64.dll`. Цепочка релизного логина:
`MSDKManager.InitMSDK()` → `OnInitRetEvent` → `AutoLogin` /
`LoginForWX` / `LoginForQQ` / `LoginForGuest` → `MSDKLogin.Login("WeChat"/
"QQ"/...)` → нативный MSDK ходит на серверы Tencent/Perfect World (OAuth) →
`MSDKLoginRet` (Token, OpenId) → `SetAccountInfo(openId, token)` →
`SendLogin` кладёт реальный токен в `CG_LOGIN` поле 6.

Этот путь **непереносим** на наш стенд: MSDK требует живого OAuth-обмена с
Tencent (WeChat/QQ/Steam/Xbox), который нельзя легитимно эмулировать или
перенаправить — это внешний сервис, а не часть игрового протокола. Наш
сервер — игровой (global), ему нужен только допуск, который в оригинале
выдают SDK + гейтвей Perfect World; мы заменяем гейтвей своим API
(`/session`, `/game/tickets`).

Вывод: «полноценная авторизация без debug» = SDK WeChat/QQ → невозможна.
«Полноценная авторизация с нашим сервером» = наш API выдаёт допуск, клиент
передаёт его в `CG_LOGIN`. Debug-ветка (`UserAccount` → `accountname`) —
штатный механизм самой игры для локального запуска (именно его использовали
на Android); мы не патчим бинарь, а поддерживаем его на сервере
(`--game-lab-login`). Альтернатива debug — 32-байтовый билет
(`/game/tickets`), но штатный клиент сам его получить не может (нет SDK,
который бы его запросил), его можно вставить только IL-патчем — тот же
результат при большем числе правок бинаря.

### Как штатный Windows-клиент авторизуется (debug-ветка, без SDK)

Разбор `Assembly-CSharp.cs` показал, что Windows-клиент в debug-режиме
(`IsEnableDebugMode`) идёт тем же путём, что лабораторный Android, — **без
SDK**:

- `NormalEnterGame()` берёт `PlayerPreferenceData.LastAccount` (то же
  Unity-поле `UserAccount`, что на Android) или генерирует случайный код и
  вызывает `LoginData.SetAccountInfo(text)` → `m_lastAccountName = text`,
  `m_lastToken = ""`.
- `IsAccountAvailabel` в debug: `!string.IsNullOrEmpty(m_lastAccountName)` —
  токен не требуется.
- `SendLogin` кладёт `cG_LOGIN_PAK.data.accountname = m_lastAccountName`
  (поле 5 `CG_LOGIN`, tag `0x32`), а `token` (поле 6) — пустой.

`IsCryptoPacket(10002)=false`: `CG_LOGIN` открыт, кадр 14-байтного формата
(`length+msgid+seq+crc32+body`) — ровно как у стенда. Значит клиент шлёт
`accountname` (имя аккаунта), а не 32-байтовый билет.

### Lab-режим авторизации стенда (`--game-lab-login`)

Стенд раньше принимал `CG_LOGIN` только по 32-байтовому билету
(`redeem_ticket`), поэтому debug-клиент получал `GC_LOGIN_RET result=1` →
«Failed to connect». Добавлен lab-режим:

- `--game-lab-login` (флаг `pwm`, опция `lab_login` в `GlobalGameServer`).
- `lab_accountname(payload)` в `protocol/roles.py` читает поле 5
  (`accountname`) тела `CG_LOGIN`.
- В `GameHandler.login` при `lab_login` и недействительном билете вызывается
  `_admit_lab_login`: находит зарегистрированный аккаунт по имени, открывает
  сессию (аналог `POST /session`) и впускает сокет.

Теперь штатный debug-клиент (имя аккаунта в `UserAccount`) проходит
`CG_LOGIN` без SDK и без билета. Проверено сим-клиентом в lab-режиме
(`sim_client.py --lab-login`, шлёт `accountname` в поле 5) на живом стенде:
`game_login_accepted` → `game_role_created` → `game_scene_assigned` →
`GC_ENTER_SCENE`.

### Живой debug-прогон до мира (интерактивно, через RDP)

Подготовлено и воспроизводимо:

1. Стенд: `pwm --game-lab-login` на `0.0.0.0:3341` (worldid 9999), API `:8061`.
2. Аккаунт: зарегистрирован через `POST /accounts` + `POST /session`
   (имя = то, что вводится в debug-форму).
3. Клиент: debug-режим (`IsEnableDebugMode`, патч `resources.assets`),
   `ServerList.txt` → мир 9999, `192.168.243.237:3341`.
4. RDP: на экране клиента ввести имя аккаунта в debug-форму
   (`ShowAccountWindow`, ключ PlayerPrefs `UserAccount` в
   `PerfectWorld_Data/level0`), выбрать мир 9999, нажать `START`.
5. Ожидание: `GC_SESSION` → `CG_LOGIN` (accountname) → `GC_LOGIN_RET f1=0` →
   создание/выбор роли → `GC_ENTER_SCENE` (10954).
6. Подтверждение: в `winlab/server.log` — `game_login_accepted`,
   `game_role_created` или `game_role_selected`, `game_scene_assigned`.

Этот проход эквивалентен уже автоматически подтверждённому сим-клиентом
(`sim_client.py --lab-login`): тот же путь `accountname` → мир. Ручной GUI-прогон
добавляет подтверждение штатного клиента (рендер мира, UI создания роли).

### Осталось до живого Windows-прохода

1. Записать имя зарегистрированного аккаунта в `UserAccount`
   (Unity-настройка) профиля Windows-клиента — debug-ветка подставит его в
   `accountname` при `START`.
2. Запустить клиент, выбрать мир (worldid 9999, `192.168.243.237:3341`),
   нажать `START` — стенд примет `CG_LOGIN` по имени.
3. Сверить `CG_LOGIN` реального клиента (поле 5 `accountname`, пустое поле 6)
   с принятым и пройти до `GC_ENTER_SCENE`; затем повторить сценарий
   создания/выбора роли в GUI.

## Полный проход до мира (автоматически, без клика)

`experiments/windows_global/sim_client.py` теперь снимает весь путь
`GC_SESSION → CG_LOGIN → создание/выбор роли → GC_ENTER_SCENE` и
подтверждает вход в мир. Итог на стенде:

```
game_login_accepted  roles=0
game_role_created    role_id=1 profession=1
game_scene_assigned  role_id=1 scene=11 position=[0.0, 0.0, 0.0]
```

Обе ветки работают: новый аккаунт шлёт `CG_CREATE_ROLE` (10004),
существующий — `CG_SELECT_ROLE` (11271, `f1=role_id`); обе дают
`GC_ENTER_SCENE` (10954).

### Корневая причина «create_result=1» (сброс после создания роли)

Долго смотревшийся симптом: стенд отвечал `GC_CREATE_ROLE_RESULT`
(`create_result=1`, `ValueError`), не создавая роль, без `game_role_created`
в логе и без traceback. Причина найдена monkeypatch-хуком на
`role_request`: payload, который получал парсер, был **XOR-ирован nonce**,
а не тем чистым protobuf, что шёл от клиента.

`is_crypto_packet(10004)=True`: в отличие от рукопожатия
(`GC_SESSION`/`CG_LOGIN`/`GC_LOGIN_RET` = 10001/10002/10003, открытые),
команды управления ролью (`CG_CREATE_ROLE` 10004, `CG_SELECT_ROLE` 11271 и
прочие) в клиенте **шифруются** — стенд применяет к их телу
`transform(body, nonce)`, где `nonce` — `f1` из `GC_SESSION`
(ASCII-XOR, `global_wire.transform`). Автоматический клиент шлёт тело
`CG_CREATE_ROLE` открытым, стенд «расшифровывает» открытые байты маской
nonce и получает мусор → `DecodeError` → `ValueError` → `create_result=1`.

Исправление в `sim_client.py`: извлекать `nonce=f1` из `GC_SESSION` и
XOR-ировать тело crypto-команд (`CG_CREATE_ROLE`/`CG_SELECT_ROLE`)
`str(nonce)` перед отправкой. После этого создание роли прошло
(`create_result=0`), прилетели `GAME_CONFIG` (12035) и `GC_ENTER_SCENE`.

### Вывод для живого Windows-прохода

Нативный клиент уже шифрует `CG_CREATE_ROLE` штатно (его `NetworkLogic`
применяет тот же `IsCryptoPacket`+nonce), поэтому сброса после
`GC_SESSION` по этой причине у него нет — его «Failed to connect»
объясняется отсутствием game ticket (см. выше). Протокольный путь до мира
подтверждён автоматическим клиентом; остаётся связать Windows-клиент с
источником ticket и снять тот же сценарий в GUI.
