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
