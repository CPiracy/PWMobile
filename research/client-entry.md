# Вход в мир на оригинальных Android-сборках

В Global 1.799.0 и RU 1.781.3 штатный интерфейс выбирает ID уже загруженного мира. Ввод адреса своего сервера не подтверждён. Для игрового прогона нужен поддерживаемый локальный маршрут до выбора персонажа и игрового транспорта.

## Откуда берутся адреса

| Наблюдение | Global | RU |
|---|---|---|
| `classes4.dex`, `PlatformHelper.getServerListPath` | `0x4386F0` | `0x3C8998` |
| Значение из `resources.arsc` | `conf/serverlist/Android_HW.txt` | `conf/serverlist/Android_XScolla.txt` |
| `LaunchSceneLogic.<LoadServerList>.MoveNext` | `0x3DD0C38` | `0x3C5884C` |
| Числовые строки сохранённого публичного списка | 158 | 14 |
| Адресные слоты с наиболее частым портом | 310 из 316 с `5222` | 22 из 28 с `3341` |

В обоих сохранённых списках нет мира `9999` и loopback-адресов. `OnListItemClick` передаёт `worldID` в `SetSelectServer`. Вариант `IsFreeFlow` выбирает второй адрес из той же строки. Встроенный `assets/ServerList.txt` содержит адрес `127.0.0.1:3341`, который читают отдельные тестовые ветки. Все шесть найденных прямых вызовов `ShowChooseWindow` в каждой ARM64-сборке передают `isTest=false`. Другой вызов `LoadTestServer` идёт из `DebugInfo`. Создание этого интерфейса пропускается при штатном `isEnableDebugMode=0`. [Список Global](https://patch.playperfectworld.com/1799/conf/serverlist/Android_HW.txt), [список RU](https://cdn-pwm.infiplay.com/1781/conf/serverlist/Android_XScolla.txt).

Встроенный `ServerListReview.txt` относится к отдельному режиму и не содержит loopback-адресов. Дополнительный список Global `NewServerList_ZS.txt` даёт `NewServerNode` идентификатор, имя, время открытия и состояние. Поля подключения приходят из основного списка. Параметры `LastIP` и `LastPort` записываются при выборе адреса. Прямых вызовов их чтения в проверенных ARM64-ветках не найдено.

## От выбора мира до игрового TCP

| Шаг | Global RVA | RU RVA |
|---|---:|---:|
| `ServerChooseWindow.OnClickEnterGame` проверяет подресурсы | `0x37DCCA8` | `0x3695BBC` |
| `NormalEnterGame` вызывает `IsAccountAvailabel`, при неготовом аккаунте открывается SDK | `0x37DD19C` | `0x36960B0` |
| `BeginConnectToServer` проверяет выбранный мир и допуск | `0x37DD390` | `0x36962A4` |
| `OnConnectCheckResVersion` при `NONEEDUPDATE` вызывает `DoConnectToServer` | `0x3B5F270` | `0x39F4DE4` |
| `SocketAPI.Connect` вызывает `Socket.Connect` | `0x5A4A87C` | `0x57F6264` |
| Успешное игровое соединение приводит к `LoginData.SendLogin` | `0x3C133FC` | `0x3AA52A4` |

Проверка аккаунта использует имя и результат `GetAccountToken`. Даже после неё обычный режим проверяет ревизию ресурсов. `BillboardNetWork` также использует `SocketAPI`, со своим источником адреса для вспомогательного сервиса. В диагностике нужно различать его трафик и путь `NetManager.ConnectToServer4LoginScene`. [Ранее наблюдавшийся вход до выбора мира](local-lab.md).

Встроенный `UpdateHelper.CheckResVersion` сначала определяет локальную ревизию, затем запрашивает ревизию CDN через `DownloadHelper.GetCDNWWW` (вызов Global `0x4CC5AAC`, RU `0x4C66EEC`). Локальная ревизия используется для сравнения. Проверка содержимого файлов в загруженном каталоге сама по себе не проверяет этот шаг.

## Проверка с отключённой сетью издателя

Оба клиента запущены с сохранёнными предвходовыми кэшами, Global 3715 и RU 3561, в Android Emulator без внешнего маршрута IPv4 или IPv6. Контрольный запрос из Android на локальный `/healthz` дал HTTP 200. После вступительного ролика обе сборки запросили `UpdateResPackage/ResVersion.txt` со своего CDN. В обоих журналах есть `gameResReqBegin`, затем `gameResReqError` и `Cannot connect to destination host`. Игровых TCP-подключений в журнале локального приёмника нет. Для повторения нужно ждать завершения стартового видео или появления события запроса. В обоих APK продолжительность `CG_FIRST.mp4` составляет 129,45 секунды. [Воспроизведение стенда](local-lab.md#воспроизведение).

В контрольном запуске RU с маршрутом только к `cdn-pwm.infiplay.com:443` и исходным TLS получены `gameResReqSuccess` и `gameGetServerListSuccess`. Клиент запрашивал `Android_XScolla.txt`. Службы аккаунтов и игровые адреса в этом опыте не использовались. Это воспроизводит на RU шаги, ранее измеренные на Global.

Доступность маршрута сверялась по базовым веткам ARM64 из этих APK. Выполнение загруженных IFix-замен и косвенные вызовы отдельно не измерены. Официальное руководство RU описывает сетевой вход и выбор мира из списка. [FAQ издателя](https://infiplay.com/forum/thread/view?id=3488&page=1), [руководство первых шагов](https://infiplay.com/forum/thread/view?id=3709&page=1).

## Ранее сохранённые клиенты

У локальных старых APK RU 1.265.1 и Global 1.581.0 в `resources.arsc` задан `conf/serverlist/Android_ZS.txt`. У обоих `isEnableDebugMode=0` и `isEnableUpdate=1`. В оглавлениях обоих APK нет отдельного файла списка миров и четырёх основных пакетов, отсутствующих в свежих каталогах. Оригинальный пакет Windows остаётся недоступен для исследования. Steam по-прежнему показывает статус снятия из магазина. [Уже проверенный способ получения Windows-сборки](clients.md#windows--steam), [карточка Steam](https://store.steampowered.com/app/2715240/).
