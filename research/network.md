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

У `ProtobufPacket.GC_LOGIN_RET` есть признаки полей списка имён и уровней персонажей (`m_isHave_rolenamelist`, `m_isHave_rolelevellist`). Нужно установить номера и типы полей, условия заполнения и реакцию обработчика. Пока возможны и отдельные запросы списка персонажей на другом шаге сеанса.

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
