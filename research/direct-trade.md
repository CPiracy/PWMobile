# Прямой обмен в Global 17990

Проверены Global AppGallery 1.799.0 (17990), ARM64, и ресурсы ASTC 3715. В меню выбранного игрока найдены взаимодействия, но нет действия, через которое обе роли могли бы выставить предметы или валюту и подтвердить один обмен. Отдельный штатный вход в такой обмен и связанные запросы пока не установлены. [Критерий #57](https://github.com/CPiracy/PWMobile/issues/57)

## Меню другого игрока

В сцене нажатие на портрет выбранной роли вызывает `TargetWindow.OnClickFrame` (`0x37F2A4C`), затем `PopMenuController.ShowTargetMenu` (`0x2DD97C0`). В чате `ChatInfoItem.OnItemClick` (`0x2BBFF80`) сохраняет строку и передаёт `CG_REQ_CHAT_PLAYERINFO` (11926) с GUID автора. При совпадении GUID в `GC_RET_CHAT_PLAYERINFO` (11820) клиент вызывает `OnShowPlayerMsg` (`0x2BC019C`), затем `OnChatItemClick` (`0x2BB33D0`) и `ShowTargetMenu_Chat` (`0x2DD9F14`). Список друзей, заявки и панели группы также используют `ShowTargetMenu`. [Поля ответа](world-chat.md)

Вход из чата проверяет ID, имя, профессию и пол отправителя и исключает собственную роль. Вариант из сцены проверяет, что выбрана другая роль, и учитывает режим сцены. `UpdatePopMenuInfo` (`0x2DDA270`) использует тип меню, мир, статус цели, членство в группе и отряде, а также флаги режима для выбора кнопок. По релокациям ELF и метаданным v31 разрешены 55 мест создания обработчиков в этом методе и ещё 4 в `_TryAddPopMenu_FriendOp` (`0x2DDDF9C`). Они указывают на 46 разных методов. Среди них просмотр роли, чат, друзья, приглашения, дуэль, жесты и предусмотренные событиями подарки. Условия уровня или состава группы для прямого обмена подтвердить не удалось.

`OnClickOpenInteract` открывает `PopMenuEmotionController`. `OnClickMakeInteract` вызывает `InteractController.OnClickMakeInteract` (`0x3710F04`), читает `Tab_CharInteract` и отправляет `CG_REQUEST_INTERACT` (11342) с `inviteeServerID`, `interactType`, `objType` и `isMissionInteract`. `InteractData.OnClickAccept` и `OnClickCancel` отправляют `CG_REPLY_INTERACT` (12849) с `inviteeServerID` и `isAgree`. Это приглашение выполнить действие персонажей.

Для выбора второго персонажа в сцене нужен его объект. Нативный `GC_CREATE_PLAYER_Handler.ExecutePacket` (`0x58BE498`) создаёт его через `ObjManager.NewCharacterObj` → `CreateOtherPlayer`. По умолчанию локальный `enter_scene` посылает `12507` владельцу роли. Видимость для другой роли включается ключом `--game-scene-players`. Мировой чат показывает автора через `GC_CHAT` отдельно от объекта в сцене.

### Соседняя роль в локальной сцене

После `CG_ENTER_SCENE_OK` (10276) стенд с `--game-scene-players` знакомит
роли одного класса и экземпляра сцены. `GC_CREATE_PLAYER` (12507) содержит
`_CHARBASEATTR` с `serverId` и XYZ объекта, экземпляр и класс сцены,
GUID роли и `worldId` в поле 43. В ветке чужого `serverId` нативный
обработчик сверяет `RunningScene` и создаёт `OBJ_PLAYER`. При разрыве связи
или переходе стенд отправляет `GC_DELETE_OBJ` (10528) с `serverId` в поле 1.
Получатель `0x58C3884` вызывает `ObjManager.BeforeObjDelete` и `RemoveObj`.

TCP-тест двух аккаунтов сверяет появление после обоих подтверждений сцены,
позицию роли на момент обнаружения, отсутствие дубликатов, изоляцию класса
и экземпляра, удаление при переходе и разрыве и появление после повторного
входа. Движение уже видимой роли между клиентами остаётся отдельной проверкой
[#11](https://github.com/CPiracy/PWMobile/issues/11).

Для живой проверки #57 войдите двумя аккаунтами в одну обычную сцену и
выберите другого персонажа. Нажмите его портрет в `TargetWindow` и снимите
открытое меню. Если есть действие прямой сделки, сохраните его исходный
пакет и ответ второй роли, затем пакеты изменения предложения и фиксации
обмена. Этих сообщений пока нет в сохранённых данных Global 17990. Если
кнопка отсутствует, приложите кадр и параметры роли и сцены к результату
проверки этой точки входа. [Запуск](../experiments/README.md#видимость-соседней-роли-в-сцене)

### Меню цели в живом Tellus City

В Global 17990 на SwiftShader (`emulator-5582`) роль LabForger уровня 9 выбрала
локального актора `LabTarget5c9d60` уровня 1 в Tellus City, сцена 592,
экземпляр 1. Тап портрета в TargetWindow открыл меню с `Personal Info`,
`Send whisper`, `Add Friends`, `Interaction` и другими действиями. Отдельной
кнопки прямой сделки в этом меню при проверенном состоянии не было.
Доступ на других уровнях, вложенные действия и обмен с принятием второй
стороной остаются открытыми.
[Выбранная цель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/tellus-selected-peer.png) ·
[Меню портрета](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/tellus-target-window-menu.png)

### Меню двух ролей 55-го уровня

11 декабря в Global AppGallery 17990 / ASTC 3715 на Windows две роли
55-го уровня из одной тестовой гильдии подтвердили обычную сцену Tellus
City `592/1`. TCP-роль LabAuctionC отошла на два метра. APK роли
LabAuctionB показал её метку, дистанцию и портрет цели. Портрет открыл
полное контекстное меню. Среди 14 действий были личные сообщения, друзья,
дуэль, приглашения и Interaction. Вложенное Interaction содержало жесты.
Кнопка Trade на общем HUD открыла Market с вкладками Market, Auction и Store.

В выбранном профиле оба живых входа в меню игрока и список обработчиков
`UpdatePopMenuInfo` подтверждают ограничение прямого обмена. При таком
результате предложение, подтверждение и отмена двусторонней сделки
неприменимы к этому маршруту. Контроль HTTP в этой заметке проверяет
отдельную механику локального сервера. [Цель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/windows-20261211-qualified-pair/target.png) · [Меню цели](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/windows-20261211-qualified-pair/menu.png) · [Interaction](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/windows-20261211-qualified-pair/interaction.png) · [Trade](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/windows-20261211-qualified-pair/trade.png) · [Подтверждения сцен](screenshots/direct-trade/windows-20261211-qualified-pair/trace.ndjson) · [#57](https://github.com/CPiracy/PWMobile/issues/57)

## Торговые и почтовые действия

| Действие | Потребитель и данные |
|---|---|
| Personal Stall | `NpcAttr[3788]` указывает на Vanya `[Riverside Market]` с Open Stall в `NpcDialog[1426]`. `P2PSaleUI_SetupMarket.OnPaySuccess` открывает лавку по имени через `10974`. `P2PSaleUI_FloatOnShelfItem.OnPaySuccess` (`0x4708418`) выставляет товар через `10223` с `itemGuid`, `price` и `customCount`. `P2PSaleUI_FloatBuy.OnPaySuccess` (`0x4705E6C`) покупает выставленный лот через `11762` с `marketId`, `customGuid` и `customCount`. Кнопка Contact Seller открывает `BeginPrivateChat` через `0x4703CE4`. Параметры открытия и квоты приходят в `GC_P2PSALE_MINE_INFO` (12599). EN 3715 `StrDictionary[24403]` описывает A1 Lv.79, часы, Dragon Finder и Stall Value именно для этой лавки. |
| Firm | `FirmSell.DoSellClick` (`0x349B31C`) вызывает `StallData.SystemTradeSell` и посылает `CG_SYSTEMTRADE_SELL` (11363) с GUID предмета и количеством. Пакет адресован системной скупке. [Проверка Firm](ui-acceptance.md#другие-входы-к-витринам) |
| Рынок и аукцион | `StallData.Sell` (`0x3CCD368`) выставляет товар через `12773` с `sellguid`, `selltype`, `sellprice` и `sellcount`. `StallData.DoBuy` (`0x3CCCEBC`) посылает `10605` с `stallguid`. `AuctionData.AuctionInfo.Buy_Bid` (`0x3B8E47C`) посылает `12500` с `auctionGuid` и `bidPrice`. Строки EN 3715 `155682`–`155683` со словами `trade request` принадлежат интерфейсу аукциона. |
| Почта | `ReadMailLogic.ExtractAttchment` (`0x30C1AF0`) использует `CG_MAIL_OPERATION` (10210) с типом операции и списком GUID писем. |
| Подарок другу | `CG_RELATFRIEND_SEND_GIFT` (12014) содержит список аккаунтов получателей. GUID стака, состав встречного предложения и ID двусторонней сделки в сообщении отсутствуют. |
| Обмен валют | `UICurrencyExchange.OnExchangeBtnCLick` (`0x3B2F728`) использует `12878` с типами двух валют и суммой для кошелька своей роли. |
| Статус продажи персонажа | `GC_SYNC_ROLE_TRADE_STATUS` (10342) обновляет `LoginData.RoleData.roleTradeStatus` в списке входа (`0x5981044`). `UICommunityEntry.OnClickRoleTradeTx` (`0x3162490`) открывает URL сообщества. В справочнике EN 3715 эти статусы идут под Character Trade (`184176`–`184181`). |

В классическом PW 1.7.6 объявлены отдельные запросы `TradeStart`, `TradeAddGoods`, `TradeSubmit`, `TradeConfirm` и `TradeDiscard`. `StartTrade` переводит роль в `PLAYER_WAITING_TRADE`, а `TradeComplete` проверяет состояние и сверяет итог у участников. Этот цикл задаёт контрольные точки для будущей проверки Mobile. [Пакеты 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cnet/rpcalls.xml#L4339), [начало обмена](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/playertrade.cpp#L327), [завершение](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/playertrade.cpp#L434)

## Воспроизведение проверки

Команды выполняются из корня репозитория и используют ARM64-библиотеку и соответствующий дамп. SHA-256 `libil2cpp.so` — `73e7165c0e4fd4f12fe324f46e025334ab12e031da2e4ce348c70afc8517b6bf`. MD5 тела `ResData/IFix/Assembly-CSharp.patch.bytes` совпал с индексом 3715 (`A86D458B0E097E24B950D0D67C371440`). Имена `PopMenuController` и `TargetWindow` в открытых ссылках этого патча не обнаружены. [Получение дампа](../experiments/README.md#опыт-01-карта-типов-и-методов-из-android-apk)

```sh
native=/path/to/libil2cpp.so
dump=/path/to/dump.cs
python3 experiments/trace_il2cpp_arm64.py "$native" "$dump" \
  0x37F2A4C 0x2BB33D0 0x2DD9F14 0x2DDA270 0x2DDDF9C \
  0x2DE12C8 0x2DE1364 0x3710F04 0x3C04D94 > /tmp/global-player-menu.txt
grep -Ec 'bl[[:space:]]+#0x2de3f24[[:space:]]' /tmp/global-player-menu.txt
grep -E 'PACKETID_(CG|GC)_[A-Z0-9_]*(TRADE|EXCHANG|DEAL|STALL|P2PSALE)' "$dump"
```

У места `0x2DDA924` третий аргумент конструктора делегата загружается через `0x70ED7E8`. `readelf -rW` показывает `R_AARCH64_RELATIVE` на `0x74B99F0`. Индекс метода получается из находящегося там значения `(value & 0x1ffffffe) >> 1` при виде ссылки `value >> 29 == 3`. В таблице методов v31 записи имеют длину 36 байт. Первые два поля задают смещение имени в таблице строк и индекс объявившего типа. Для примера разрешается `PopMenuController.OnClick_ViewOtherPlayerInfo`. Другие вызовы конструктора проверяются так же.

Для проверки транспорта запустите регрессию мирового чата из `experiments/`. Она создаёт две роли с разными аккаунтами, подтверждает обе сцены и проверяет ID авторов в доставленных сообщениях. Эта регрессия прошла на локальном сервере. [Мировой чат Global](world-chat.md)

```sh
cd experiments
uv run --directory ../prototype --locked python -B -m pytest -v \
  tests/game/test_global_game.py::GlobalGameTest::test_world_chat_delivers_author_identity_to_ready_roles_without_peer_account_lock
```

Для контроля интерфейса используйте копию базы, локальный игровой адрес и `--game-world-chat-cooldown 0`. Две роли отправляют различимые сообщения в World. На каждом клиенте нажмите портрет другой роли в доставленной строке и снимите открытое меню. Если стенд показывает объект второй роли в сцене, повторите проверку через портрет выбранной цели. Фиксируйте пакетные ID и ID роли на входе `GameHandler.dispatch`, без содержимого билета или сообщений. При одном APK роль TCP-клиента позволяет проверить меню со стороны APK через World Chat. Такой проход охватывает только этот вход и состояние этих ролей.

### Нажатие на автора в Mesa

Global 17990 на Mesa получил `GC_CHAT` (12560, World) для роли 3 от отдельной локальной роли 4. В World нажали портрет автора. Пассивное наблюдение локального сокета зафиксировало `CG_REQ_CHAT_PLAYERINFO` 11926 длиной 16 байт с заголовком. Меню осталось закрытым на стенде без ответа 11820. После прогона APK вернулся в HUD Etherblade. [Кадр World Chat](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/world-author-pending.png)

### Меню автора World Chat в APK

При повторной проверке на Global 17990 / ASTC 3715 роль LabMint уровня 2 вошла в Etherblade. Активный автор уровня 1 отправил сообщение в World с отдельного локального аккаунта. После подтверждения обеих сцен в открытом APK нажали его портрет.

| Вариант стенда | Клиент и пакетный результат | Кадр |
| --- | --- | --- |
| Исходный | После `CG_REQ_CHAT_PLAYERINFO` 11926 строка осталась в World без открытого меню. | [До исправления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/world-author-pending.png) |
| С ответом автора | `11926 {1:5}` получил `11820 {1:5,4:1,16:1,17:1,18:1}`. Global открыл меню активного автора. | [Строка World](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/world-author-message.png) · [Открытое меню](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/direct-trade/world-author-menu.png) |

В этом меню доступны Personal Info, Copy Name, Send whisper, Add Friends, Blacklist, War Declaration (Wild), Invite, Join Circle, Apply to team, Visit Homestead, Report (Message) и Report (Profile). Действие прямого обмена в меню выбранной пары отсутствует. Статический разбор охватывает общий обработчик контекстных меню. Для проверки входа из сцены требуется, чтобы APK видел объект второй роли. Если штатный запрос прямой сделки подтвердится, отдельный прогон проверит подтверждение, отмену и разрыв связи двумя клиентами. [Пакеты с подтверждениями сцен](screenshots/direct-trade/world-menu-packets.jsonl) · [Матрица приёмки](self-hosted-acceptance.md#сквозные-сценарии)

## Обмен предмета на монеты на локальном сервере

Участник учебного обмена может отменить активное предложение на границе тайм-аута своей копии, даже если другая роль отключилась. Состояние тайм-аута, отмена и квитанция сохраняются вместе. Повтор после перезапуска возвращает ту же отмену, предмет и монеты остаются у исходных владельцев. [Проверка отмены](../prototype/tests/game/test_local_trade.py) · [#57](https://github.com/CPiracy/PWMobile/issues/57)

В существующем `POST /world/action` одна сторона `trade_offer` может предложить одну торговую вещь, а другая — собственные учебные монеты (`{"coins": 4}`). Встречный обмен двух вещей по-прежнему принимает строковые идентификаторы. Второй участник принимает условия или отклоняет предложение. Деньги и вещи остаются у владельцев до принятия. В этот момент сервер проверяет остаток и записывает оба изменения вместе с решением о сделке. Отмена или просрочка оставляют баланс и вещи у их владельцев.

В стендовом HTTP-прогоне две роли начали с пятью монетами. После сделки за четыре монеты и повторного входа у плательщика осталась одна монета и два предмета `tonic`, а у продавца девять монет. Повтор того же подтверждения вернул прежнюю квитанцию. Обратное направление, недостаточный остаток, отмена и недоступность сделки постороннему проверены отдельно. Это доказательство для собственного игрового маршрута. Точка входа Global в [#57](https://github.com/CPiracy/PWMobile/issues/57) остаётся открытой. [HTTP-сценарии](../prototype/tests/game/test_local_trade.py)
