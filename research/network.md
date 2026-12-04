# Первичная карта сетевого взаимодействия

Источники — декларации из `global-metadata.dat` и инструкции из `libil2cpp.so`. Фрейминг проверен статически в RU 1.265.1 ARMv7, Global 1.581.0 ARM64, RU 1.781.3 ARM64 и Global 1.799.0 ARM64. Для последних двух сборок отдельно сверены изменения ID и прямые замены IFix. Запуск до игровой сессии измерен на локальном стенде. [Перечень клиентов](clients.md), [проверка релизных APK](android-release-study.md), [локальный стенд](local-lab.md).

## Идентификаторы сообщений

В старых сборках `MessageID` — перечисление без namespace из `Assembly-CSharp.dll`. Локальный `dump.cs` содержит его начиная со строк 483411 (RU) и 814926 (Global). Направления ниже выведены из имён и пары запрос/ответ. Связь поля ID с обработчиком подтверждена статически для старых сборок, сами пары ещё надо проверить в локальном сеансе.

| Сообщение | Предполагаемое направление | RU 1.265.1 | Global 1.581.0 | RU 1.781.3 | Global 1.799.0 |
|---|---|---:|---:|---:|---:|
| `PACKETID_CG_LOGIN` | Клиент → сервер | 10001 | 10002 | 10002 | 10002 |
| `PACKETID_GC_LOGIN_RET` | Сервер → клиент | 10002 | 10003 | 10003 | 10003 |
| `PACKETID_CG_SELECT_ROLE` | Клиент → сервер | 10006 | 10071 | 11916 | 11271 |
| `PACKETID_GC_SELECT_ROLE_RET` | Сервер → клиент | 10007 | 10042 | 12961 | 12354 |
| `PACKETID_GC_SESSION` | Сервер → клиент | 11168 | 10001 | 10001 | 10001 |
| `PACKETID_GC_ENTER_SCENE` | Сервер → клиент | 10010 | 12497 | 11307 | 10954 |

В свежем Global обработчик `GC_LOGIN_RET` строит уже на этом шаге список персонажей. [Поля и переходы Global 1.799.0](#сессия-и-персонажи-в-global-17990).

## Якоря для проверки кода

Указаны RVA, которые сообщает Il2CppDumper для каждой сборки. Для обращения к байтам использовать таблицу сегментов конкретного ELF.

| Объект `Assembly-CSharp.dll` | RU RVA | Global RVA | Что проверить |
|---|---|---|---|
| `Network.NetworkLogic.OnRecvBytes` | `0x133BD48` | `0x28315AC` | В Global эта функция обновляет счётчики принятых байтов. Кадр разбирается в `ProcessPacket` |
| `PacketDispatcher.ReceivePacket` | `0x11F0044` | `0x1C1B1C8` | Регистрацию обработчиков, связь с ID из перечисления и направление |
| `ProtobufPacket.CG_SELECT_ROLE.SerializeToBytes` | `0x1E6E8F0` | `0x53F7F8C` | Вызывает `Serialize` для `roleguid` типа `ulong`. В Global по `0x53F7F54` передаётся `0x08`, затем вызывается `WriteUInt64` по `0x53F7F88`. Это согласуется с тегом 1 для protobuf varint |
| `GC_LOGIN_RET_Handler.ReceivePacket` | `0x363FD1C` | `0x1F2FA0C` | Коды результата, передача состояния и переход к выбору персонажа |

## Транспорт и кадр в старых сборках

| Наблюдение | Проверка по RVA |
|---|---|
| В обеих сборках `ConnectThread` вызывает `SocketAPI.Connect`, который создаёт потоковый TCP-сокет для IPv4 или IPv6 | Global `0x283320C` → `0x28F1DFC`, конструкторы по `0x28F1F18` и `0x28F1F48`. RU `0x133E780` → `0x2B59568`, конструкторы по `0x2B59698` и `0x2B596E0`. Параметры `SocketType.Stream` и `ProtocolType.Tcp` совпадают |
| Первые 4 байта — длина в сетевом порядке, следующие 2 — ID в сетевом порядке. Входящая ветка читает `длина − 6` байт тела и передаёт поток с ID обработчику | Global `ProcessPacket` `0x28326A4`, `NetworkToHostOrder` по `0x2832904` и `0x28329C8`, вычитание 6 по `0x28329F0`. RU `ProcessPacket` `0x133D5DC`, соответствующие инструкции `0x133DA6C`, `0x133DB58`, `0x133DBB8` |
| В исходящей ветке `SendPacket` длина равна размеру тела +14. После длины и ID следует 4-байтовый счётчик, затем тело и CRC32. Многобайтовые поля проходят `HostToNetworkOrder` | Global `SendPacket` `0x2831A94`, прибавление 14 по `0x2831BB4`, счётчик по `0x2831D00`, CRC32 по `0x2831DFC`. RU `SendPacket` `0x133C490`, прибавление 14 по `0x133C5FC`, CRC32 по `0x133C8BC` |
| Для отдельных сообщений есть ветки преобразования тела. В Global во встроенных методах видны проверки IFix, поэтому загруженные обновления могут менять фактически исполненный код | Global `XorEncrypt` по `0x2831DCC`, `XorDecrypt` по `0x2832B2C`, `IsPatched` в `OnRecvBytes` по `0x28315EC` |

Этот формат начала кадра отличается от `CompactUINT(type), CompactUINT(size)` классического PW и даёт прямой критерий для сравнения с другими мобильными сборками. [Классический кадр](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/share/io/protocol.h#L534).

## Список миров и допуск к игре в свежих сборках

| Участок | RU 1.781.3 | Global 1.799.0 |
|---|---|---|
| `PlatformHelper.GetServerListPath` | `0x394F748`, Android DEX `getServerListPath` → `conf/serverlist/Android_XScolla.txt` | `0x3AB56E8`, DEX → `conf/serverlist/Android_HW.txt` |
| `LaunchSceneLogic.<LoadServerList>.MoveNext` | `0x3C5884C`, `GetCDNWWW` по `0x3C58E80` | `0x3DD0C38`, `GetCDNWWW` по `0x3DD1328` |
| Проверка аккаунта из `ServerChooseWindow.NormalEnterGame` | `0x36960B0` | `0x37DD19C` |
| `ServerChooseWindow.BeginConnectToServer` | `0x36962A4` | `0x37DD390` |

Загруженный текст списка передаётся `LoginData.InitServerList`. Ветка `streamingAssetsPath + /ServerList.txt` выбирается, когда возвращается версионный путь с группой `0`. В обоих продакшен-APK установлен путь к публичному списку. RU и Global поставляются с IFix-патчами. В Global рабочий URL списка дополнительно подтверждён локальным прогоном. Окно SDK и просмотр загруженного списка доступны до игрового соединения. [Публичные списки и контрольные запуски](local-lab.md).

## Сессия и персонажи в Global 1.799.0

| Этап | Подтверждённая ветка ARM64 |
|---|---|
| Игровая сессия | `GC_SESSION` 10001 вызывает `NetworkLogic.ExecConnectCB` по `0x5926D50`. Успешный `ServerChooseWindow.ServerConnectResult` вызывает `LoginData.SendLogin` по `0x37DDF94`. |
| Список персонажей | `GC_LOGIN_RET` 10003 передаётся в `LoginData.OnUserLogin` по `0x58EB380`. При `result=0` клиент очищает и заполняет `listRoleData`. `ServerChooseWindow.LoginResult` проверяет число ролей по `0x37DE6D0` и открывает список по `0x37DE7A8`. Для пустого списка предусмотрено создание роли. |
| Создание персонажа | `LoginController.DoCreateRole` отправляет `CG_CREATE_ROLE` 10004 по `0x3723CFC`. Успешная ветка `GC_CREATE_ROLE_RET` 10005 вызывает `GameManager.OnRoleEnterGame` по `0x58BF7AC`. |
| Выбор персонажа | `CG_SELECT_ROLE` 11271 сериализует `roleguid` как `uint64` в поле 1. `GC_SELECT_ROLE_RET` 12354 возвращает `result` в поле 1 и `playerGuid` в поле 2. При успехе `OnSelectRoleResult` вызывает `GameManager.OnRoleEnterGame` по `0x3C165B8`. |
| Сцена и объект игрока | `GC_ENTER_SCENE` 10954 вызывает `GameManager.EnterGameScene` по `0x58CFAA8`. `GC_CREATE_PLAYER` 12507 обрабатывается в `0x58BBF70`. `CG_ENTER_SCENE_OK` 10276 регистрируется отдельно. У него несколько веток отправки. [Загрузка и готовность сцены](android-release-study.md#что-считать-готовностью-сцены) |

В `GC_LOGIN_RET.Serialize` по `0x40C77C0` поле 1 содержит `result`. Поля 6–10 содержат соответственно `roleguidlist`, `rolenamelist`, `roleprofessionlist`, `rolelevellist` и `rolesexlist`. GUID записывается непакованным `uint64`, имя строкой, профессия, уровень и пол целочисленными varint. В `OnUserLogin` цикл ограничен длиной `roleguidlist` по `0x3C15B54`. Другие списки, в том числе списки внешности, читаются по тому же индексу. Полный минимальный ответ для отображения роли требует клиентской проверки.

В изолированной тестовой копии Global измерен обмен `GC_SESSION` → `CG_LOGIN` → `GC_LOGIN_RET`. Затем интерфейс создания отправил `CG_CREATE_ROLE`, после чего клиент обработал `GC_CREATE_ROLE_RET`. Сервер прочитал имя и ID из SQLite под сессией того же локального аккаунта. Назначение экземпляра сцены, появление управляемого объекта и движение остаются открытыми задачами локальной проверки. [Штатный вход в Etherblade](global-runtime.md#контроль-игрового-соединения), [локальный контроль](client-entry.md#тестовый-запуск-без-ответа-wpsdk).

В Global 1.799.0 `NetworkLogic.SendPacket` по `0x4DC9B60` записывает длину, ID, порядковый номер, CRC32 и тело. Для `CG_LOGIN` подтверждены 14-байтный заголовок, CRC32 по байтам тела и строка `accountname` в поле 6. Приветствие и ответ входа от сервера пришли с шестибайтным заголовком и обычным protobuf. Тело `CG_CREATE_ROLE` прочитано после XOR с десятичной ASCII-строкой поля `session` из `GC_SESSION`. Выбор этой ветки виден в `IsCryptoPacket` (`0x4DC9E9C`) и `_Xor` (`0x5A4AE2C`).

В обратном направлении `NetworkLogic.ProcessPacket` (`0x4DCA7C8`) вызывает `ReceiveXorCrypto.XorDecrypt` (`0x5A4B188`). Конструктор `ReceiveXorCrypto` на `0x5A4B228` получает постоянную строку из метаданных исходного APK. Проверочный скрипт читает её из локального оригинала. Отправка `GC_ENTER_SCENE` с исходящей маской клиента воспроизвела класс 0. С маской, которую ожидает входящий обработчик APK, тот же клиент получил класс 11 и подтвердил вход в сцену.

Для `GC_LOGIN_RET` поля 21 и 22 содержат по одному вложенному сообщению на роль. `LoginData.OnUserLogin` читает их по индексу роли (`0x3C15DEC` и `0x3C15FE4`). Без них реальный APK выбросил `ArgumentOutOfRangeException` при первом непустом списке. Поле 21 содержит `nierenlist` с повторяющимися значениями под тегом 1. Поле 22 допускает пустой `_CURFASHIONINFO` для роли без выбранных костюмов. Основные пол, профессия и облик идут в полях 8–15. `CG_CREATE_ROLE` передаёт `NieRenValue` с тегом 7 (`0x40E47F0`), ответ возвращает список с тегом 10 (`0x40E5BF0`), игровой объект получает его с тегом 44 (`0x40FBABC`).

После входа в сцену клиент ожидает `XX_REQUEST_HEARTBEAT` (1) от сервера. Поле 1 содержит серверное время в секундах. `XX_REQUEST_HEARTBEAT_Handler` по `0x59BB87C` читает время, возвращает пустой `XX_RESPONSE_HEARTBEAT` (2) и сбрасывает счётчик соединения по `0x59BB93C`. Если запросы отсутствуют, `Obj_MainPlayer.CheckConnectState` (`0x55487D0`) после трёх десятисекундных интервалов инициирует разрыв. Стенд посылает запрос каждые пять секунд. Обоим heartbeat соответствует шестибайтный серверный заголовок без преобразования тела.

Локальная конфигурация сцены посылает `GC_SYNC_GAMECONFIG` (12035) с полем `OpenZhibo` (587) равным 0. `GC_SYNC_GAMECONFIG_Handler` читает флаг по `0x5952614–0x595264C`. Это отключает панель трансляций, в которой без расписания вызов `UpdateCotBroadcastBtn` пытался читать дату со значением `-1`.

### Поля внешности

При входе `GC_CREATE_PLAYER_Handler` копирует три ID превращений в параметры модели без проверки присутствия поля. Если ID обычного превращения равен 0, `Obj_Char.InitModel` выбирает ветку превращения, ищет запись 0 и доходит до выхода из метода до загрузки штатного тела. С тремя ID `-1` тот же APK отрисовал обычную модель того же персонажа на Etherblade.

| Поле | Подтверждение в Global 17990 | Значение для обычной роли |
|---|---|---|
| `GC_CREATE_PLAYER` 21, 45, 46 | Теги в сериализаторе `0x40FB1D8`, `0x40FBB78`, `0x40FBBD8`. Перенос значений в `Obj_Init_Data` виден на `0x58BC860` и `0x58BCB84–0x58BCBA4`. Первый выбор ветки модели происходит на `0x54F05D8–0x54F0600` | `-1` для обычного превращения, умения и эффекта |
| `CG_CREATE_ROLE` 4, 5, 6 | `LoginController.DoCreateRole` записывает 1 для начальных волос, лица и тела на `0x3723BE4`, `0x3723C00`, `0x3723C1C`. В `GlobeVar..cctor` на `0x55E4764` заданы базовые значения волос и лица | Для сочетания `1/1/1` сервер выдаёт `77/71/-1` в ответе создания, списке ролей и объекте игрока. При теле `-1` модель выбирает клиент. Явные варианты внешности передаются из сохранённой роли |
| `GC_LOGIN_RET` 13, `GC_CREATE_PLAYER` 12 | `GetModelID` на `0x54F1D4C–0x54F1D54` обрабатывает `-2` как отсутствие модели предмета. Запись 0 в `ItemVisual_JD` у проверенной профессии указывает на модель головы тигра | `-2` для роли без оружия |

Таблицы `ItemVisual_JD`, `AvatarModel_JD` и `CharModel_JD` в ревизии 3715 подтверждают базовые ссылки в проверенной профессии.

Для повторной сверки использовать ARM64 ELF и соответствующий дамп Global 17990.

```sh
python experiments/trace_il2cpp_arm64.py libil2cpp.so dump.cs \
  0x5926C54 0x37DDE90 0x58EB220 0x3C15898 0x40C77C0 0x40E721C 0x58CF284
```

### Поля сообщений для первого входа

Номера подтверждены по тегам в сериализаторах ARM64 и смещениям полей из дампа 17990. В таблице переменная длина целых обозначена как `varint`. Строки и вложенные сообщения имеют префикс длины. Для координат используется тип `float32`. [Кодирование Protocol Buffers](https://protobuf.dev/programming-guides/encoding/#structure).

| Сообщение | RVA сериализатора | Выбранные поля по номерам |
|---|---|---|
| `GC_SESSION` 10001 | `0x45FD2D8` | `1 session`, `2 realworldid`, `3 isNostalgicSvr`, `4 ansi_time`, все `varint` |
| `CG_LOGIN` 10002 | `0x40C0CA0` | `6 accountname` и `7 token` как строки UTF-8. Локальный тестовый идентификатор получен в поле 6 |
| `CG_CREATE_ROLE` 10004 | `0x40E4614` | `1 name` UTF-8. `2 sex`, `3 profession`, `4 defaulthairvisual`, `5 defaultfacevisual`, `6 defaultbodyvisual` как `varint` |
| `GC_CREATE_ROLE_RET` 10005 | `0x40E5994` | `1 createresult`, `2 name` UTF-8, `3 sex`, `4 profession`, `5 guid`, `6 hairvisual`, `7 facevisual`, `8 bodyvisual`. Целые как `varint`, GUID типа `uint64` |
| `GC_ENTER_SCENE` 10954 | `0x40EA35C` | `1 sceneclass`, `2 sceneinst`, `3 sceneinstcount`, `4 sceneactivation` (повторяемое непакованное), `5 mainplayerserverid` как `varint`. `6 posX`, `7 posY`, `8 posZ` как `float32` |
| `GC_CREATE_PLAYER` 12507 | `0x40FAAFC` | `1 charBaseAttr` с префиксом длины. `2 sceneInst`, `3 sceneClass`, `4 guid`, `5 curProfession`, `11 bodyVisual`, `12 weaponVisual`, `13 faceVisual`, `29 hairVisual` как `varint` |
| `_CHARBASEATTR` | `0x40EF3D4` | `1 serverId` и `2 dataId` как `varint`. `3 posX`, `4 posY`, `5 posZ` как `float32` |
| `CG_MOVE` 13032 | `0x4125330` | `1 posx`, `2 posy`, `3 posz` как `float32`. `4 ismoving`, `5 exState`, `6 serialid` как `varint` |

Таблица описывает сериализацию отдельных полей. Допустимые значения, достаточный набор полей и порядок обмена проверяются при входе APK. [Критерии первого входа](client-entry.md#контроль-первого-входа-в-etherblade).

## Окно характеристик

| Сообщение | Что подтвердили |
|---|---|
| `CG_ASK_SELFROLEVIEWINFO` (12356) | При открытии `Stats` локальный APK дважды прислал кадр длиной 14 байт без тела |
| `GC_RET_SELFROLEVIEWINFO` (10333) | Обработчик `0x591CE28` передаёт объект в `RoleInfoLogic.UpdateRoleInfo2` на `0x591CFA4`. Сериализатор `0x41ED000` пишет `_ROLEVIEWINFO` под тегом 1. Локальный игровой сервер пока не отвечает на запрос |
| `GC_SYN_ATTR` (12432) | Обработчик `0x598D91C` принимает изменения состояния во время сессии. В сериализаторе `0x41B57FC` теги 1, 2, 3, 5, 6 и 9 соответствуют ID объекта, текущим HP и MP, пределам HP и MP и текущему опыту. Этот пакет пока отсутствует в локальной игровой сессии |

Названия части строк проходят отдельно через `StrDictionary.GetClientDictionaryString` из `RoleInfoLogic.GetCombatDetailAttrNameAndValue` (`0x33FC340`) и `GetOtherAttrNameAndValue` (`0x33FE1E8`). [Наблюдения в APK](ui-acceptance.md).

В штатном сеансе EN 3715 за двумя запросами 12356 в кадрах по 14 байт последовал серверный кадр 10333 длиной 1 101 байт через 195 мс. Разбор вложенного сообщения согласуется с тегами сериализатора `_ROLEVIEWINFO` на `0x41D8DB8` и снятым окном Stats.

| Теги `_ROLEVIEWINFO` | Поля | Наблюдавшиеся значения |
|---|---|---|
| 2, 3 | Профессия, уровень | 4, 2 |
| 6, 7 и 8, 9 | Текущие и максимальные HP и MP | 326/384, 355/355 |
| 12 | Текущий опыт | 99 |
| 13–16 | STR, AGI, VIT, SPI | 2, 0, 2, 0 |

## NPC и задания в Global 1.799.0

| Входящее сообщение | ID | Нативная цепочка |
|---|---:|---|
| `GC_CREATE_NPC` | 10870 | `GC_CREATE_NPC_Handler.ReceivePacket` по `0x58BB680` вызывает `ObjManager.NewCharacterObj` по `0x58BBCD4` |
| `GC_MISSION_STATE` | 11827 | `GC_MISSION_STATE_Handler.ReceivePacket` по `0x58F0078` передаёт `m_nMisID`, `m_nTargetIndex` и `m_State` в `MissionManager.SetMisTargetState` |
| `GC_MISSION_SYNC_LIST` | 11306 | `GC_MISSION_SYNC_LIST_Handler.ReceivePacket` по `0x58F01F4` вызывает `MissionManager.SyncMisList` |

Так клиент создаёт NPC и применяет присланные изменения квестов. Эти точки задают наблюдаемые эффекты для прототипа и границу между клиентскими таблицами и состоянием мира.

## Границы наблюдений

- Точные идентификаторы `GNET`, `ActiveIO`, `OctetsStream` и `CompactUINT` в проверенных дампах не найдены. Старые APK содержат нативные плагины, поэтому сравнение реализации и форматов продолжается по конкретным вызовам и байтовым примерам.
- `Protocol::Decode` классического PW использует CompactUINT для типа и длины. Например, классический `SelectRole` зарегистрирован под ID 70. Сходство назначения сообщения само по себе совместимость не устанавливает. [Классический кадр](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/share/io/protocol.h#L534), [классический SelectRole](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cnet/rpcalls.xml#L1379).
- В официальном сеансе Global подтверждены гостевой вход, создание персонажа и переход в мир. Точный порядок игрового обмена свежей сборки ещё предстоит установить. Статическая сверка свежих APK показывает несколько контекстов отправки подтверждения входа в сцену. [Официальный прогон](global-runtime.md), [готовность сцены](android-release-study.md#что-считать-готовностью-сцены).
