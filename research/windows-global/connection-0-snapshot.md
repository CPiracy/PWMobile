# Подключение нативного Windows-клиента: Фаза 0 — снимок доступа и конфигов

1 января 2027 года · [Инвентаризация Windows](README.md) · [Подключение клиента](native-integration.md)

Первая итерация ветки `windows`. Подключение к исследовательской машине по SSH,
снимок установки и конфигурации клиента, определение точки, где задаётся адрес
сервера. Цель — сделать адрес сервера **конфигурируемым** (не зашивать в бинарь)
и подготовить живой проход Windows-клиента к прототипу.

## Доступ

| Параметр | Значение |
|---|---|
| SSH | `ssh spb.cpiracy.net` (порт 10022), хост `STEEL-LEGEND-B550`, Windows 11 `10.0.26300` |
| Клиент | `C:\perfectworld\Build\PerfectWorld.exe` (+ `PerfectWorldLauncher.exe`) |
| Рабочая папка | `G:\CODEX\WORKDIR\Perfect World Mobile` (клон репо `PWMobile`, ветка `master 252532f3`, чистая) |
| GPU | NVIDIA GeForce RTX 4080 SUPER, драйвер 621.47 |
| Loopback в Windows | Работает |
| WSL2 на Windows | Есть, дистрибутив `Running` (поднимем стенд в нём) |
| Связь с нашей машиной | **Только по SSH.** Windows не видит нашу WSL-машину по LAN (`Destination host unreachable`), межмашинный проброс портов невозможен. |

**Следствие:** стенд прототипа поднимаем **в WSL на той же (удалённой) машине**;
Windows-клиент и WSL-стенд общаются через `localhost` (WSL2 forwarding).

## Конфиги клиента (на диске, в `C:\perfectworld`)

Поиск `*.ini *.toml *.json *.cfg` по установке дал (помимо системных
`MonoBleedingEdge` и кэшей):

| Файл | Формат | Роль |
|---|---|---|
| `PerfectWorldLaunch\Config\Config.ini` | INI (текст) | Общие настройки лаунчера, CDN обновлений |
| `PerfectWorldLaunch\Config\game\zh_cn\game_1000027.cfg` | **бинарный** | Конфиг игры (не текст) |
| `PerfectWorldLaunch\ResFilesM\1000027\PatcherConfig\PatcherConfig.json` | JSON | **Адреса CDN ресурсов и serverlist** |
| `PerfectWorldLaunch\ResFilesM\1000027\PatcherConfig\InstallConfig.json` | JSON | Настройки установки |
| `PerfectWorldLaunch\ResFilesM\1000027\PatcherConfig\PatcherPath.json` | JSON | Пути патчера |
| `Build\PerfectWorld_Data\StreamingAssets\gsdk.json` | JSON | Настройки SDK |
| `Build\PerfectWorld_Data\Plugins\x86_64\config.json` | JSON | Конфиг плагина |

### `Config.ini` (выдержки)

```ini
[General]
Client=PerfectWorldGame.exe
GameID=1000027
PackageName=com.pwrd.pwm
[VERSION]
VersionInfoFileURL=https://wmsjydglbcdn1.wmupd.com/hd/PCoffical/launcher/Version.ini
[UPDATE_CONFIG]
Branch=PCoffical
BackupServer=https://wmsjydglbcdn2.wmupd.com
Language=en
```

Адреса в `Config.ini` — CDN **обновлений лаунчера**, не обязательно игровой
сервер.

### `PatcherConfig.json` (полностью)

```json
{
  "appVersion": "0.0",
  "minVersion": "0.0",
  "gameResUrl": [
    "https://wmsjydglbcdn1.wmupd.com/clientRes",
    "https://wmsjydglbcdn2.wmupd.com/clientRes"
  ],
  "gameGetServerListUrl": [
    "https://wmsjydglbcdn1.wmupd.com",
    "https://wmsjydglbcdn2.wmupd.com"
  ],
  "branchName": "ZS_23",
  "gameUpdateAssetUrl": [
    "https://wmsjydglbcdn1.wmupd.com/clientRes",
    "https://wmsjydglbcdn2.wmupd.com/clientRes"
  ]
}
```

- `gameResUrl` — CDN игровых ресурсов (два зеркала).
- **`gameGetServerListUrl` — отсюда клиент берёт serverlist (список миров).**
- `branchName: ZS_23` — режим `zs`, совпадает с наблюдением в
  [Подключение клиента](native-integration.md).

## Что это значит для конфигурируемого адреса

`PatcherConfig.json` — **читаемый JSON-конфиг**, где уже лежат `gameResUrl` и
`gameGetServerListUrl`. Это штатная точка, куда можно указать адреса нашего
стенда (localhost в WSL), **не трогая бинарь**. Открытый вопрос из
[native-integration.md](native-integration.md): передаёт ли лаунчер эти URL в
игру, или игра берёт основной CDN из встроенного `CommonPCConfig`
(`resources.assets`). Это разберём в Фазе 1 по `PatcherSDK_x86.dll` /
`PlatformHelper.GetServerListPath` / `CommonPCConfig`.

Кандидатные механизмы подмены адреса (по порядку предпочтения):

1. **Штатный JSON-конфиг** — правка `gameGetServerListUrl`/`gameResUrl` в
   `PatcherConfig.json` (и/или CDN в `Config.ini`). Бинарь не изменяется.
   Работает, если игра/лаунчер реально читают эти поля.
2. **Локальный `Config.json` / `CommonPCConfig`** — если игра читает
   `StreamingAssets/Config.json` с приоритетом над ресурсом, кладём туда адрес.
   Тоже файл, не бинарь.
3. **hosts + TLS-прокси** — без изменения клиента: штатный hostname →
   `127.0.0.1`, TLS-MITM с одноразовым ЦА + CRL. Запасной, если 1–2 не дают
   точки входа.

## Следующее (Фаза 1)

- Разобрать `PatcherSDK_x86.dll` (`gameGetServerListUrl`),
  `PlatformHelper.GetServerListPath`, `CommonPCConfig`, `PCHelper.ParseConfig` —
  подтвердить, какое поле реально определяет адрес serverlist и CDN.
- Извлечь XOR-маски из `Assembly-CSharp.dll` (.NET metadata, не il2cpp) —
  отдельная утилита `windows-locator`.
- Поднять стенд в WSL на удалённой, проверить, что Windows-клиент видит
  `localhost` (WSL2 forwarding).
