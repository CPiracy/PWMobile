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
