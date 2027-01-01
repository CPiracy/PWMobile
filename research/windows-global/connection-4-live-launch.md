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

### `START` пока не идёт к стенду

После поправки `ServerList.txt` (запись 9999 → `192.168.243.237:3341`) и
перезапуска клиента, нажатие `START` **не поднимает** TCP-соединение к нашему
стенду. `Get-NetTCPConnection` по процессу показывает только внешние адреса
(`35.241.18.140:80`, `8.232.198.222:443` — оба `*.googleusercontent.com`,
сторонние сервисы, через `throne-tun 172.19.0.1`), нет соединения к
`192.168.243.237:3341`. Первый (до поправки) `START` дал `ConnectionResetError`
на стенде — соединение было; после поправки и перезапуска — нет. Возможные
причины: `START` на этой сборке идёт по пути `CommonPCConfig`/CDN (а не
`ServerList.txt`), либо требует логин-форму/CDN-ресурсы до игрового TCP.
Нужен скриншот экрана после `START` (логин-форма? загрузка? ошибка?) и
дополнительная диагностика (sniff игрового потока, `CommonPCConfig` из
`resources.assets`).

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

1. Снять **Блокер 1**: запустить клиента в интерактивной сессии (RDP) либо
   убедиться, что GUI стартует; поймать окно и лог `Player.log` с причиной
   завершения.
2. Снять **Блокер 2**: перевести стенд на бинд `0.0.0.0` и указать в
   `ServerList.txt` адрес, достижимый из Windows (IP WSL2/моста).
3. После этого — живой проход: serverlist → выбор мира 9999 → `GC_SESSION` →
   `CG_LOGIN` → вход в мир, сравнение с Android.
