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

**Вывод:** клиент стабильно проходит раннюю инициализацию (патчер, GPU, Mono),
но не доходит до создания окна Unity при запуске из-под удалённого управления
(SSH/schtasks). Нет `Player.log`, нет dump, нет записи в Application event log —
это не краш, а «застревание» на этапе GUI. Вероятные причины: окружение без
прямого интерактивного ввода / RDP-сессия без полноценного desktop, либо
`Load Bundle Failed` (из [Подключение клиента](native-integration.md))
блокирует сцену до окна. Для продолжения нужен **интерактивный запуск через
RDP (Remmina)** — открыть сессию на `spb.cpiracy.net`, запустить
`C:\perfectworld\Build\PerfectWorld.exe` с клавиатуры, снять окно и
`Player.log`.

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
