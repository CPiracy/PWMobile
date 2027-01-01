# Подключение нативного Windows-клиента: Фаза 1 — источник serverlist и точка конфигурируемого адреса

1 января 2027 года · [Снимок доступа (Фаза 0)](connection-0-snapshot.md) · [Подключение клиента](native-integration.md)

Разбор `Assembly-CSharp.cs` (декомпиляция ILSpyCmd, `windows-global\decompiled\`)
показал, откуда Windows-клиент берёт serverlist и где задаётся адрес сервера.
**Вывод: адрес сервера конфигурируется штатным текстовым файлом
`ServerList.txt` в `StreamingAssets` — бинарь не изменяется.**

## Откуда клиент берёт serverlist (ветка Windows)

Коробина `BeginRequestLoginRoleData4WindowsOnly` (коробина `<...>d__151`):

```csharp
if (LoginData.m_winPlatform < 0)          // Windows
{
    string url = "file://" + Application.streamingAssetsPath + "/ServerList.txt";
    retWWWServerList = DownloadHelper.GetWWWRes(url, ...);
    // затем:
    LoginData.InitServerList(retWWWServerList.text);
    ServerChooseWindow.Instance().InitWindow();
}
else if (LoginData.m_winPlatform == 3)    // iOS
    "zxydserverlist/serverlist/iOS_AppStore.txt"   // по CDN
else if (LoginData.m_winPlatform == 4)    // Android
    "zxydserverlist/serverlist/Android_LaoHu.txt"  // по CDN
```

- **Windows (`m_winPlatform < 0`)** читает serverlist из **локального файла
  `file://StreamingAssets/ServerList.txt`** (не по CDN, не из `resources.assets`).
- iOS/Android читают по CDN (`GetCDNWWW`).
- `CommonPCConfig` (из `Resources.Load<TextAsset>("Config")`, т.е.
  `resources.assets`) определяет `ServerListPath`/`NewServerListPath` и
  `CDNURLList` — это путь **для CDN-веток** (iOS/Android), а также
  `GetNewServerListPath()`. На Windows основной serverlist — файл `ServerList.txt`.

## Файл `ServerList.txt`

Путь: `C:\perfectworld\Build\PerfectWorld_Data\StreamingAssets\ServerList.txt`.
Кодировка: **UTF-8 с BOM** (`EF BB BF`), переводы строк **CRLF**. Размер 5152 байта.

Структура (INI-подобно, секции `[...]`):

```ini
[hotserver]
#рекомендуемые серверы, порядок отображения
100

[serverlist]
#нормальный список серверов; строка, начинающаяся с "-", — название группы
#stateIcon  0-скрыт 1-плавный 2-насыщенный 3-обслуживание
#stateIcon2 0-скрыт 1-новый сервер
#serverid worldid name ip port stateIcon stateIcon2 tgwAddress tgwPort
-локальный
0	9999	локальный	127.0.0.1	3341	1	0	127.0.0.1	3341
-800-809區
800	800	800	124.243.242.51	3341	1	0	124.243.242.51	3341
...
[testlist]
#серверы для тестирования
#serverid worldid serverName ip port stateIcon stateIcon2 tgwAddress tgwPort channel IsShowOther GameVersion ProgramVersion BuildVersion
-тест
100	1001	тест2	123.59.38.45	3351	1	0	123.59.38.45	3351	n	y	1	1	0
...
[forceupdate]
#принудительное обновление
TY	0	1	0
[otherconfig]
CrashLogUrl	http://124.243.242.17/Crash/src/collectClientCrash.php
ErrorLogUrl	http://124.243.242.17/Crash/src/collectClientCrash.php
OpenQRFunc	1
```

**Первая запись `[serverlist]` уже указывает на loopback:**
`serverid=0 worldid=9999 name=本机(локальный) ip=127.0.0.1 port=3341`.
Это штатная точка подмены: строка `0 9999 本机 127.0.0.1 3341 1 0 127.0.0.1 3341`.

## Формат строки serverlist (Windows)

`serverid  worldid  name  ip  port  stateIcon  stateIcon2  tgwAddress  tgwPort`
(разделитель — табы). `ip`/`port` — игровой TCP-адрес; `tgwAddress`/`tgwPort` —
адрес гейтвея (здесь совпадает с `ip`/`port`).

## Значение для конфигурируемого адреса

- **Адрес сервера задаётся строкой в `ServerList.txt`** — это файл, не бинарь.
- Чтобы направить клиента на наш прототип, достаточно **записать в
  `ServerList.txt`** (или использовать существующую запись `worldid 9999`) адрес
  `127.0.0.1:<порт>` — стенд прототипа в WSL на той же машине будет доступен из
  Windows через `localhost` (WSL2 forwarding).
- **Бинарь (`Assembly-CSharp.dll`, `resources.assets`) не изменяется.**
- Это штатный механизм (не патч): клиент сам читает этот файл на Windows.

## Открытые вопросы (Фаза 1, дальше)

- Точное определение `m_winPlatform` (какие значения `< 0` = какие Windows-режимы).
- `LoginData.InitServerList` — парсинг (секции, как выбирается конкретный мир,
  есть ли валидация `worldid`).
- Нужен ли `worldid`/`serverid` из `ServerList.txt` для `CG_LOGIN`/`GC_SESSION`
  (совпадает ли с тем, что ждёт прототип).
- **Извлечение XOR-маски** из `Assembly-CSharp.dll` (.NET metadata, не il2cpp) —
  отдельная утилита `windows-locator`.

## Следующее

- Поднять стенд прототипа в WSL на удалённой машине, слушая `127.0.0.1:3341`.
- Запустить клиент, выбрать мир `worldid 9999`, снять
  `GC_SESSION`/`CG_LOGIN`/вход в мир; сравнить с Android.
- Извлечь XOR-маски из `Assembly-CSharp.dll` → `windows-locator`.
