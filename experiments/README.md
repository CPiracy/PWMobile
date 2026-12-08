# Воспроизводимые проверки клиентов

[Инвентаризация игровых таблиц, интерфейса и сообщений Global APK](../research/apk-content-inventory.md) описывает запуск `inspect_apk_content.py` и `audit_content_labels.py`, исходные данные и формат результата.

[Диагностический APK PWMobile](diagnostic_android/README.md) проверяет ответ собственного локального API с Android.

## Локальный сервер Global

В корне свежего клона нужны Python 3.11+, оригинальный APK Global AppGallery 1.799.0 (17990), соответствующий локальный `dump.cs` и зеркало ASTC 3715 с тремя пакетами `UpdateResPackage`, `SubResPackage` и `PufResPackage`. Для подготовки профилей используется `UnityPy==1.25.2`. Сам игровой процесс запускается на стандартной библиотеке Python. APK, кэш, база, сертификаты и производные локальные файлы хранятся вне отслеживаемых файлов Git. [Получение дампа](#опыт-01-карта-типов-и-методов-из-android-apk), [формат зеркала](../research/cdn-resources.md).

Укажите свои пути к оригинальным материалам и локальным TLS-ключам. Команды запускаются из корня клона в Linux или WSL. Генератор записывает пути в формате системы, из которой его вызвали.

```sh
apk=/path/to/Global-AppGallery-C102114333.apk
dump=/path/to/dump.cs
assets=/path/to/ASTC-3715
world_cert=/path/to/world-chain.pem
world_key=/path/to/world.key
lab="$PWD/out/global"
mkdir -p "$lab"
python3 -B experiments/prepare_global_scenes.py \
  --apk "$apk" --dump "$dump" --resources "$assets" --out "$lab/scenes"
python3 -B experiments/inspect_global_receive_mask.py \
  --apk "$apk" --output "$lab/client-receive-mask.bin"
python3 -B experiments/local_world.py \
  --state "$lab/world.sqlite3" --allow-registration --port 8061 \
  --tls-cert "$world_cert" --tls-key "$world_key" \
  --game-port 3345 --game-send-mask-file "$lab/client-receive-mask.bin" \
  --game-scene "$lab/scenes/11.json" --game-extra-scene "$lab/scenes/12.json" \
  --game-world-chat-cooldown 0
```

Профили собираются из `SceneClass_JD`, `DarkShadowCopyscene_JD`, реестра проверенных входов и оригинальных файлов POLE. Обычно сервер рассчитывает высоту из сетки. Профиль Archosaur City использует координаты из живого прогона, поскольку таблица сцены указывает на другой слой. Скорость 4,0 и профиль внешности `4:0 → 2` относятся к лабораторному персонажу. Возврат в Etherblade из подготовленных экземпляров служит маршрутом стенда. [Расчёт точки](../research/map-destinations.md#расчёт-точки-из-pole), [первый игровой вход](../research/client-entry.md#постоянный-локальный-вход).

Укажите игровой порт 3345 и ID мира 9999 в локальном списке миров для изолированного APK. Используйте [подготовку сертификата](../research/global-https-and-gameplay-data.md#подключение-релизного-global) и [раздачу кэша из репозитория](../research/cdn-resources.md#локальная-раздача). Локальный API выдаёт сессию и одноразовый билет через `POST /accounts`, `POST /session` и `POST /game/tickets`. Для входа используйте существующий диагностический маршрут APK. [Контракт локального API](../research/local-prototype.md#регистрация-и-вход).

Для прокачки новых ролей передайте профиль профессий и пола через `--game-starting-stats` и правила уровня через `--game-progression`. [Формат начальных характеристик и порогов](../research/progression.md)

Для раннего автоматического повышения по наблюдениям Conquest 17990 передайте
`--game-progression experiments/progression_profiles/global-17990-jd-conquest-early.json`.
Профиль задаёт переход Blademaster 1 → 2 и Blade Soul 1 → 2 → 3.
Профиль стартовых характеристик задаётся отдельно. [Источники и проверка](../research/progression.md#раннее-автоматическое-повышение-в-локальном-global)

Для заданий передайте `--game-quest` с одним объектом или массивом объектов. В объекте задаются `scene_class`, `mission_id`, область NPC `npc`, область цели `action` и необязательные награды `experience`, `items` и `silver`. Для профиля Global берите `silver` из `MisBonus.Money`. Сдача зачисляет серебро в общий с торговлей кошелёк. По умолчанию каждое следующее задание требует сдачи предыдущего в массиве. В `prerequisite_id` можно указать ID любого задания выше в массиве. Значение `null` открывает самостоятельную ветку. Для сдачи у другого NPC укажите `turn_in_npc` той же формы, а класс сцены каждой точки при необходимости задайте в её `scene_class`. [Профиль и проверка цепочки](../research/quest-runtime.md#цепочка-заданий-105--254)

Чтобы разрешить отмену обычного задания до сдачи, задайте `"can_abandon": true` в его профиле. Для Global используйте это поле при положительном `MisBase.IsCanAbandon`. По умолчанию отмена выключена. [Контракт отмены и TCP-тест](../research/quest-runtime.md#отмена-обычного-задания)

Для подтверждённого автоматического перехода задайте `auto_accept_next` в сдаваемом задании и укажите его как `prerequisite_id` следующего задания. Если у следующего задания в ресурсах отсутствует NPC принятия, передайте `npc: null` и задайте `turn_in_npc`. Для цели, засчитываемой при принятии, используйте `action: {"complete_on_accept": true}`. [Переход Horse Merchant → Guard’s Worries](../research/quest-runtime.md#переход-от-horse-merchant-916-к-guards-worries-257)

Стартовое задание новой роли с автоматическим принятием задаётся списком `start_professions` в профиле. Укажите `npc: null`, `turn_in_npc` и `prerequisite_id: null`. Сервер создаёт задание вместе с ролью и публикует принятие перед назначением стартовой сцены. Повторный вход восстанавливает его из списка заданий. [Начало Blade Soul](../research/quest-runtime.md#автоматическое-начало-blade-soul)

Для цели с отсчётом добавьте `action: {"countdown_seconds": N}`, где `N` взято из записи `MisTimer`. Сервер сохраняет срок при принятии, обновляет остаток при входе и автоматически завершает цель после отсчёта.

Чтобы взять фиксированную награду из Global JD, подготовьте обычный JSON `--game-quest` с координатами, NPC и целями. Уберите поля `experience`, `silver`, `items` и `title_id` из исходных записей. С подходящими APK и `dump.cs` запустите:

```sh
python3 experiments/build_global_quest_reward_profile.py \
  --apk /path/to/Global.apk --schema /path/to/dump.cs \
  --quest-profile quest-route.json > quest-with-rewards.json
```

Добавьте `--include-system-titles`, чтобы записать постоянные системные титулы в `title_id`. Для уже настроенного маршрута укажите `"title_id": 114` в задании 321 и `"title_id": 150` в задании 945. Титул выдаётся при первой успешной сдаче. [Источники и проверка](../research/quest-runtime.md#титулы-за-задания-321-и-945)

Передайте `quest-with-rewards.json` в `--game-quest`. Генератор связывает `MisBase.BonusID` с `MisBonus` и переносит EXP, серебро, положительный `SkillSoul` и фиксированные пары предметов. В готовом профиле награда `skill_soul` увеличивает сохранённый баланс роли при сдаче. Генератор отклоняет записи с выбором предмета, классовым предметом или случайной наградой. Для выдачи предметов добавьте их ID в каталог `--game-bag`. [Сверка Clues](../research/quest-runtime.md#от-guards-worries-257-к-clues-224)

Для наземного квестового входа Global AppGallery 17990 запустите тот же генератор в режиме `--copy-scene-mission`.

```sh
python3 experiments/build_global_quest_reward_profile.py \
  --apk /path/to/Global.apk --schema /path/to/dump.cs \
  --copy-scene-mission 713 --scene-resources /path/to/global-astc-cdn > copy-entry.json
```

Добавьте объект `mission` после его `prerequisite_id` в цепочке `--game-quest`. Передайте `destination_scene` отдельным файлом в `--game-extra-scene`. Сверьте указанный `source_scene` с профилем исходной карты. Если статический экземпляр NPC ещё отсутствует, добавьте его по `source_npc`, заменив `scene_npc_id` на свободный для стенда `server_id`. Профиль роли, предшествующее состояние задания и следующее действие после прибытия задаёт сценарий лаборатории. [Источники и границы импорта](../research/quest-runtime.md#табличный-импорт-входа)

Для выхода по `Leave` из копии 713 задайте `destination_scene.exit_to = 11` и добавьте наблюдённую точку `return_position` в `mission.action.copy_scene`. Генератор импортирует вход по таблицам, а координаты выхода взяты из исходной трассы. [Точка выхода и пакеты](../research/quest-runtime.md#квестовый-вход-в-etherblade-185)

Для сюжетного перехода задайте в `action.copy_scene` массив `events` в порядке прохождения и `return_position` на проверенной поверхности исходной карты. Каждый этап принимает один ответ клиента: `{"story": 293}` ждёт завершения диалога, `{"cutscene": 570}` ждёт завершения ролика, `{"trigger": [1, 611]}` ждёт тип и ID триггера. Поле `npcs` перечисляет видимые в этой фазе `server_id` из профиля копии. В профиле копии укажите `exit_to` и наблюдаемое значение `environment_id`, включая `-1` для стандартной среды.

Сервер переводит роль в копию при принятии задания. Перезапуск сохраняет текущую фазу, а последнее событие одновременно отмечает выполнение и сохраняет точку возврата. Для сдачи у цели без NPC укажите в `turn_in_npc` координаты и радиус.

Для подтверждённого клиентского действия без NPC принятия укажите `npc: null`, явное `prerequisite_id` и `client_accept` с `logic_id`, `min_level` и `profession`. Приём использует 11257 в заданной сцене после сдачи предшественника. Цель задаётся координатами, радиусом и `action.requires_interaction: true`, а выполнение подтверждает 12040. Добавьте профиль 5605 после 5604 в цепочке `--game-quest`. [Aura of Artifact](../research/quest-runtime.md#aura-of-artifact-после-earthguard-chief)

Если в исходном входе в копию роль сразу садится на временного маунта, задайте в `action.copy_scene.transient_mount` идентификаторы `mount_id`, `fashion_id`, `impact_id` и `buff_id`, срок клиентской записи `fashion_lifetime_seconds`, проверенные координаты `position`, угол `facing` в радианах и событие запуска поездки `notice_event`. Сервер применяет позу при назначении сцены и снимает эффект и временный облик при выходе. Коллекция роли хранит только полученные на постоянной основе облики.

Для авторского боевого сценария добавьте `--game-combat` с массивами `attacks` и `targets`. Сцена и ID экземпляра в `targets` берутся из `--game-scene` или `--game-extra-scene`. Доступ к удару можно ограничить активной миссией через `requires_mission`. Поле `experience` в цели задаёт награду за её гибель, по умолчанию ноль. Миссия с `action.loot` увеличивает свой счётчик при победе над указанным шаблоном NPC. [Формат и контрольный маршрут](../research/quest-runtime.md#локальный-боевой-сценарий-321)

В эффекте дополнительного умения `skill_bar.attack_skills` можно указать `mana_cost`. По умолчанию расход равен нулю. Сервер проверяет доступные MP и списывает расход один раз за принятое применение, даже если умение задевает несколько целей. Отклонённый удар сохраняет прежние MP, HP цели и таймер.

### Назначение известного умения на панель

Чтобы проверить назначение уже известного умения, добавьте `skill_bar` к существующему `--game-combat`. `profession` связывает запись с профессией из `attacks`. В `known_skills` укажите `SkillExId` обычных умений наземной формы, которые лабораторная роль уже знает. `editable_slots` перечисляет доступные для этой пробы позиции с индексами от 1 до 13.

```json
{"skill_bar": [{"profession": 4, "known_skills": [41101], "editable_slots": [1]}]}
```

В Global 17990 `SkillClass_JD[409]` относится к Blademaster (`4`) и связывает обычную форму с `SkillXmlBase_JD[411]` (`Tiger Maw`). В записи `UnlockLayer=0`, `UnlockMisId=-1` и `UnlockItemId=-1`. `SkillTools.GetSkillExID` кодирует первый ранг как `411 * 100 + 1`. Лабораторный профиль передаёт этот известный ранг в `11754` при входе. Штатные условия и момент получения умения остаются предметом #3. [Приёмка обучения](https://github.com/CPiracy/PWMobile/issues/3)

Обычная установка вызывает `10579` с индексом в поле 1 и `SkillExId` в поле 2. Сервер сохраняет заполнение пустой разрешённой позиции и отправляет все 28 позиций через `12914`. В списке поле 1 повторяется в порядке позиций, а `-1` обозначает пустую позицию. Перед применением списка клиент заново очищает панель. Слот 0 содержит базовый удар, когда он доступен. Тот же снимок восстанавливается после повторного входа. У классического PW 1.7.6 изученные умения синхронизируются при входе через `_skill.StorePartial`. Положение на панели здесь определяется контрактом Global. [Классическая синхронизация](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player_dispatcher.cpp#L1336)

TCP-тест проверяет назначение, отклонение неизвестного умения и закрытой позиции, сохранение в SQLite и повторный вход. Перенос, снятие, сброс и визуальное действие панели в APK входят в следующие проверки #50. [Приёмка панели](https://github.com/CPiracy/PWMobile/issues/50)

### Личный Depot через Bank Clerk

Добавьте `--game-depot-slots 25` к запуску с `--game-bag`, `--game-bag-data`
и сценой с NPC, у которого в `NpcAttr` указан диалог Depot. В каталоге
таблиц нужны `NpcAttr_JD.txt` и `NpcDialog_JD.txt`. Для контрольного прогона
используйте Bank Clerk (`NpcAttr[3419]`) в Archosaur City (6). Поставьте роль
в радиусе 2 от NPC и выдайте ей Healing Pill ×4 из каталога сумки.
`Open the Depot` в диалоге открывает экран для ручного переноса.
Ёмкость можно уменьшить для локальной проверки заполненного склада.
[Позиции, протокол и шаги живого прогона](../research/inventory.md#вход-в-ручной-depot-через-bank-clerk)

### Общий склад локального аккаунта

Добавьте `--game-account-storage-slots 8` к запуску с собственным профилем `--game-bag`. Для проверки подойдёт JSON `{"slots":4,"items":{"71001":{"max_stack":10,"bound":false}}}`. Выдайте предмет тестовой роли вызовом `GlobalGameServer.grant_item`.

С токеном из `POST /session` запросите `GET /characters/{id}/account-storage`. Ответ содержит `bag` выбранной роли и `storage` её аккаунта. Для каждого контейнера указаны `capacity` и массив занятых ячеек `items` с полями `slot`, `guid`, `item_id`, `bound` и `quantity`.

Отправьте `POST` на тот же адрес с JSON `{"action":"deposit","guid":1}`, подставив GUID из сумки. Для снятия используйте `"action":"withdraw"` и ID нужной роли того же аккаунта. Сервер переносит весь непривязанный стак в первую свободную ячейку и возвращает состояние обоих контейнеров. Пустой исходный слот, неподходящий стак и заполненный приёмник дают `409`. Личный Depot учитывается по роли. Этот сценарий проверен через локальный HTTP API. [Тесты](test_global_game.py) · [Тикет #48](https://github.com/CPiracy/PWMobile/issues/48)

#### Чтение сумки с фильтром восстановления

Для роли из профиля `--game-bag` запросите `GET /characters/{id}/inventory` с токеном её аккаунта. Ответ содержит ёмкость основной сумки и занятые ячейки с сохранёнными `slot`, `guid`, `item_id`, `bound` и `quantity`. Параметр `restore=hp`, `restore=mp` или `restore=vigor` выбирает стаки по соответствующему эффекту профиля. При отсутствии подходящих предметов `items` пуст. Общий склад для этого маршрута не требуется. [HTTP-проверка](test_global_game.py)

### Снимок Knapsack с подготовленным предметом

Добавьте `--game-knapsack-catalog /path/to/row-identifiers.tsv.gz` к `--game-bag`. Используйте каталог, созданный `inspect_apk_content.py` из Global APK, и профиль с исходной ёмкостью Bag от 40 ячеек. Стенд читает список `KitBagItem` варианта JD и проверяет, что подготовленные предметы присутствуют также в профиле сумки.

На отдельной копии базы выдайте роли `5000` Lv.1 Crimson Stone через `GlobalGameServer.grant_item`. После первого запуска с каталогом остановите сервер. Перенесите уже выданный стак с его GUID, привязкой и количеством из `global_bag` в логический слот 0 таблицы `global_kitbag` одной SQLite-транзакцией. Ниже `:role` и `:guid` — параметры именно подготовленной роли и её стака.

```sql
BEGIN IMMEDIATE;
INSERT INTO global_kitbag (guid, character_id, slot, item_id, bound, quantity)
SELECT guid, character_id, 0, item_id, bound, quantity FROM global_bag
WHERE character_id = :role AND guid = :guid AND item_id = 5000;
DELETE FROM global_bag WHERE character_id = :role AND guid = :guid AND item_id = 5000
  AND EXISTS (SELECT 1 FROM global_kitbag WHERE character_id = :role AND guid = :guid);
COMMIT;
```

После нового запуска выберите роль и подтвердите сцену. `12035` передаёт `OpenKitBag` в поле 1946 (сериализатор `0x42DB3E0–0x42DB448`). Два `11606` задают обычную ёмкость (`packtype=0`) и 40 ячеек Knapsack (`packtype=9`). Клиент хранит их в одном массиве `BackPack`, поэтому снимок обоих отсеков идёт через `10408` с `packtype=0`. Индекс Knapsack равен ёмкости обычной Bag плюс номер слота Knapsack. У роли с Bag на 60 ячеек первый слот Knapsack имеет индекс 60. Это следует из `ItemPack.AddContainerSize` (`0x4E1D168`) и `ItemTool.ItemFilterKitBagItem` (`0x4E20C64`).

TCP-проверка сверяет ёмкости, индекс, GUID, привязку и количество после перезапуска и отказы обычных Use и Merge. При смене роли с увеличением Bag `11606/0` сначала вставляет новые обычные ячейки у прежней границы и смещает хвост Knapsack. Тест воспроизводит эту вставку и сверяет оба отсека после смены роли и возврата. Снимок доступен только с включённым профилем.

Для проверки автоматического размещения используйте этот каталог вместе с `--game-bag-data` и разместите на стенде личные дропы Lv.1 Crimson Stone (5000) и Healing Pill (6000) через `GlobalGameServer.spawn_bag_drop`. После входа подберите их в пределах обычной дистанции. При достаточном месте весь допущенный дроп из `KitBagItem` поступит в Knapsack. Healing Pill поступит в Bag. [Пакеты, транзакция и границы проверки](../research/inventory-ground-items.md#подбор-в-knapsack)

### Одно учебное усиление предмета

В свой JSON-профиль `--game-bag` добавьте правило `refinement`. Предмет должен быть привязанным и храниться по одному экземпляру в стаке. Материал выбирается отдельным ID из того же каталога.

```json
{
  "slots": 6,
  "items": {
    "76121": {"max_stack": 1, "bound": true},
    "76122": {"max_stack": 1, "bound": true}
  },
  "refinement": {"item_id": 76121, "material_id": 76122, "material_quantity": 2, "min_level": 2}
}
```

Для роли-владельца снимок `GET /characters/{id}/inventory` показывает GUID вещи в Bag. На маршруте `GET /characters/{id}/refinement/{guid}` ответ содержит `guid`, `item_id` и `level`. Для первого усиления отправьте `POST` на тот же маршрут с пустым JSON-объектом. Сервер расходует заданное количество материала из обычной Bag и сохраняет уровень 1 по GUID вещи. Повтор возвращает тот же уровень. Состояние доступно в обычной сумке и в экипировке.

Игровой TCP отправляет уровень только для усиленного экземпляра в `10408`, после записи и при восстановлении слота в Bag или EquipPack. Во вложенном `_ITEM` это необязательное поле 14 типа `int32` с varint-ключом `0x70`. Сохранённое наблюдение того же экземпляра до и после усиления подтверждает отсутствие поля до операции и значение 1 после неё. [Исходное наблюдение](../research/ui-acceptance.md#первое-refining-у-yasen-в-исходном-etherblade) · [Синтетическая проверка схемы](protocol/global_17990_payloads.json)

Чтобы включить `10180` на TCP-стенде, добавьте в `refinement` шаблон NPC `npc_data_id` и целый радиус `npc_radius`. Для авторского первого Refine у Yasen это `5825` и `2`. После подхода к NPC обычный запрос указывает GUID оружия, его контейнер и GUID стака материала из Bag. При успехе сервер отправляет `10171` и обновления обоих слотов через `10408` после записи. Повтор запроса сохраняет прежний уровень и остаток материала.

Это уровень «Стенд» для авторского перехода 0 → 1. Для исходного допуска, стоимости и характеристик, неуспеха, защиты от потери уровня, переноса уровня между вещами и автоматического режима нужна отдельная приёмка. [Тесты HTTP и TCP](test_global_game.py) · [#80](https://github.com/CPiracy/PWMobile/issues/80)

### Посадка на AirBus

Соберите профиль из `AirLine` в APK и сохранённых EN/JD таблиц `ClientNpc` и
`NpcAttr`. Аргумент `--boarding` связывает линию и NPC по проверенному действию
клиента. Для посадки у Arne используйте линию 4 и `ClientNpc[3106]`.

```bash
python3 experiments/build_global_airbus_profile.py --apk "$apk" --schema "$dump" \
  --tables "$tables" --boarding 4 3106 > "$lab/airbus.json"
```

Передайте файл через `--game-airbus "$lab/airbus.json"`. Для Arne нужны сцена
592 и профиль заданий с миссией 5635 и хотя бы одной миссией допуска линии,
например 5637. У роли должна быть принята 5635 и сдана 5637. Проверка охватывает
только начало маршрута. [Контракт и границы](../research/ui-acceptance.md#посадка-у-arne-в-tellus-city)

Для проверки сумки подайте профиль через `--game-bag`. Для чтения стака, допуска и восстановления HP или MP из сохранённых данных добавьте `--game-bag-data /path/to/ResData/EN/Table`. Предмет из каталога выдаётся вызовом `GlobalGameServer.grant_item` из кода стенда. [Формат и прогон сумки](../research/inventory.md)

### Combine в обычной Bag

Экспортируйте нужную формулу из Global APK с `UnityPy` и совпадающим дампом IL2CPP.

```bash
python3 experiments/prepare_global_item_combine.py --apk "$global_apk" \
  --dump "$global_dump" --formula 12 --output "$lab/combine.json"
```

Добавьте `--game-item-combine "$lab/combine.json"` к `--game-bag` и `--game-bag-data "$global_tables"`. Для рецепта 12 включите 5000 и 5001 в профиль сумки. Задайте у 5000 `"bound": true` и выдайте три экземпляра через `GlobalGameServer.grant_item`. В подсказке предмета нажмите Combine, оставьте `Non-bound only` выключенным и подтвердите одну операцию. [Пакеты и критерии проверки](../research/inventory.md#combine-в-обычной-bag)

### Постоянные облики маунтов

Экспортируйте массивы цветов из совпадающих Global APK, дампа IL2CPP и текстовых таблиц JD.

```bash
python3 experiments/build_global_mount_skin_profile.py \
  --apk "$global_apk" --schema "$global_dump" --tables "$global_tables" \
  --base-id 91 > "$lab/mount-skins.json"
```

Для прогона добавьте `--game-mount-skins "$lab/mount-skins.json"` к `--game-bag-data "$global_tables"` и включите в каталог `--game-bag` один из предметов 20136 Gale: Amber, 20138 Gale: Yellow или 20140 Gale: Plain. Выдайте предмет новой роли через `GlobalGameServer.grant_item`, закройте предложение Quick Use и примените предмет в Bag. Проверьте облик в Skins → Mount после повторного входа. Для Amber также сверяйте выбор автоматического маунта, CurMountID и Charisma. При использовании старого JSON, содержащего только списки цветов, сформируйте профиль заново с приведённой выше командой для Amber. [Поля Global и результаты сверки Amber](../research/inventory.md#gale-amber-20136-в-исходном-global)

Для ручной посадки на Gale добавьте `"mount_min_level": 3` в JSON `--game-scene` Etherblade или Tellus City. Используйте роль уровня 3 или выше с уже применённым Amber и сохранённым `AutoMountFlag=14`. Для проверки соседа запустите сервер с `--game-scene-players` и войдите вторым аккаунтом в тот же экземпляр. После посадки переподключите владельца и проверьте состояние верхом, затем спешьтесь и повторите вход пешком. [Посадка, спешивание и пакеты](../research/inventory.md#ручная-посадка-на-gale-и-спешивание)

Для проверки почты подайте через `--game-mail` JSON-массив системных писем на уже созданные роли. Вложения выдаются из каталога сумки, серебро зачисляется в общий кошелёк. [Формат профиля и сценарий](../research/mail.md#системное-письмо-на-стенде)

Для лабораторной проверки Riverside Market передайте `--game-market` с профилем торговца, квот, часов и выбранных товаров Global. [Профиль из APK и сквозной сценарий](../research/riverside-market.md#как-повторить-на-стенде)

### Видимость соседней роли в сцене

Добавьте `--game-scene-players` и используйте профиль сцены с моделями для
выбранных профессий и полов. Войдите в этот же экземпляр двумя локальными
аккаунтами. После подтверждения сцены каждый клиент получит объект другой
роли. Стенд удаляет его из видимых объектов при разрыве или переходе.
[Проверка портрета второй роли](../research/direct-trade.md#соседняя-роль-в-локальной-сцене)

### Сбор овощей и изготовление Grass Dew

#### Живой прогон Global 17990

В Celestial Vale (93) использована отдельная роль уровня 17 со стартовыми 20 AP,
2500 серебра, 3 вклада и одним Vegetable Bud. Гостевой Android использовал
SwiftShader (`emulator-5582`). Кадры подтверждают интерфейс и действия ремесла.

| Действие | Результат |
| --- | --- |
| Перейти к сбору без ранга | Клиент показывает `Requires 1 level Gather`, в меню Gathering указан `Not Learned`. [Допуск](../research/screenshots/craft/labforger-gather-rank-required.png) · [Ранг](../research/screenshots/craft/labforger-gathering-unlearned.png) |
| Нажать Learn у Gathering и Cooking | Два запроса `12358` перевели ранги с 0 на 1. Каждый списал 1000 серебра и 1 вклад, итог 500 серебра и 1 вклад. [Ранг Cooking](../research/screenshots/craft/labforger-cooking-learned.png) |
| Собрать Vegetable Bud | Штатный запрос `12377` выдал 10 предметов и списал 10 AP. Точка исчезла, в мешке стало 11 овощей. [Сбор](../research/screenshots/craft/labforger-gathered.png) |
| Дважды приготовить Grass Dew | Два запроса `12125` выдали по 50 Grass Dew. В SQLite и сумке остался один овощ, появился стак из 100 порций, AP уменьшились с 10 до 0. [Сумка](../research/screenshots/craft/labforger-grass-dew.png) |
| Применить один AP Potion (S) | Штатный запрос `10894` уменьшил стак с 2 до 1 и повысил AP с 0 до 50. SQLite и окно Cooking показали 50 AP. [Описание](../research/screenshots/craft/labforger-ap-potion.png) · [Новый баланс](../research/screenshots/craft/labforger-ap-potion-applied.png) |

Экран с одним овощем из пяти показывает нехватку материала. Нажатие Craft
не изменило состояние SQLite. Сохранение после перезапуска, отказы и лимиты
проверены в автоматическом тесте TCP. Для всей группы остаются получение
вклада через штатную игровую награду, правила суточного сброса,
восстановление точки, побочные результаты и Elixirs.

#### Обычное изготовление Healing Pill в APK

В отдельной копии Celestial Vale (93) роль LabPotion уровня 17 стартовала
с 2000 серебра, 20 AP, Alchemy 0 и двумя выданными стендом предметами
Contribution. Одна Healing Pill в сумке открыла `Source → Alchemy`.
Штатный сбор `GatherScenePos[4]` дал 10 Hoelen за 10 AP. Кнопка Craft
была недоступна на ранге 0.
[Допуск к рецепту](../research/screenshots/craft/labpotion-alchemy-rank-zero.png)

`Use` из Bag расходовал одну единицу Contribution (707) и поднял баланс
с 0 до 1. `Learn` списал 1000 серебра и этот же вклад, а `10724` установил
Alchemy 1. Кнопка Craft стала доступна.
[Предмет](../research/screenshots/craft/labpotion-contribution-tooltip.png) ·
[Баланс до обучения](../research/screenshots/craft/labpotion-contribution-balance.png) ·
[Новый ранг](../research/screenshots/craft/labpotion-alchemy-learned.png)

Один `12125` расходовал пять Hoelen и пять AP по `LifeSkillMaking[6000]`.
В сумке и SQLite стало шесть Healing Pill вместо одной и осталось пять
Hoelen. Счётчик Make увеличился с 0 до 1, AP изменились с 10 до 5.
[Сумка](../research/screenshots/craft/labpotion-healing-pill-bag.png)

После остановки локального процесса и нового входа в APK сохранённая копия
показала Alchemy 1, 5 AP, 1000 серебра, 6 Healing Pill и 5 Hoelen. Пакеты
`12331` и `12432` восстановили ранги, счётчики и остаток AP, SQLite
подтвердила 1/1 для Gather и Make.
[Кадр Alchemy](../research/screenshots/craft/labpotion-alchemy-reentry.png) ·
[Сумка при входе](../research/screenshots/inventory/labpotion-bag-reentry.png)

Соберите профиль из APK и оригинальных таблиц CDN. В Global 17990 подходят `Gather_JD.txt` и `LifeSkillMaking_JD.txt` из `UpdateResPackage/ResData/GER/Table`. Положение, требования и расход берутся из APK, количества продукта берутся из CDN. Начальные значения роли задаёт стенд.

```sh
python3 -B experiments/build_global_craft_profile.py \
  --apk "$apk" --schema "$dump" --craft-tables "$craft_tables" \
  --position-id 7 --point-index 0 --recipe-id 6200 \
  --starting-vigor 20 --min-role-level 17 --gather-level 1 --cooking-level 1 \
  --gather-limit 1 --make-limit 2 > "$lab/craft.json"
```

Передайте `--game-craft craft.json` вместе с `--game-bag` и сценой `93` Celestial Vale в `--game-scene` или `--game-extra-scene`. Каталог сумки включает обычный предмет `7100` и привязанный `6200`, оба с размером стака `9999` по `CommonItem_JD`. Для лабораторной роли нужны характеристики, здоровье и уровень от 17. Ранги навыков и начальный Vigor задаются профилем роли, а списания сохраняются в SQLite.

```json
{
  "starting_vigor": 20,
  "min_role_level": 17,
  "gather_level": 1,
  "cooking_level": 1,
  "gather_limit": 1,
  "make_limit": 2,
  "source": {
    "scene_class": 93, "pos_id": 7, "index": 0, "position": [118, 273, 303], "radius": 3,
    "item_id": 7100, "quantity": 10, "vigor": 10, "skill_level": 1
  },
  "recipe": {
    "item_id": 6200, "quantity": 50, "material_id": 7100, "material_quantity": 5,
    "vigor": 5, "skill_level": 1
  }
}
```

`GatherScenePos_JD[7]` из APK Global AppGallery 17990 связывает `Gather[301]` с Celestial Vale. Положение имеет `IsFly=1`, которое клиент применяет в `CreateAutoPath`. Нативный `GatherFinish` отправляет `12377` с `posid` и `index` после клиентской анимации. Обычная точка из `Gather_JD[301]` выдаёт десять овощей за десять Vigor. `LifeSkillMaking_JD[6200]` расходует пять овощей и пять Vigor за 50 Grass Dew. Для каждого цикла `ReqLifeSkillMake` отправляет `12125` с `productid`, `materialid` и `count=1`. Vigor обновляет атрибут 50 в `12432`, а исчезновение точки передаёт `10161`.

Добавьте `--rich-gather-point`, чтобы выбранная точка стенда всегда появлялась как rich. Генератор записывает `source.rich=true` и берёт `source.quantity` из `Gather_JD.RichProNum`. Для строки `301` это 20 Vegetable Bud за те же 10 Vigor. В `12143` поле 1 содержит `posid`, а повторяемые поля 2 (`isRich`) и 3 (`state`) относятся к одним и тем же индексам. Обработчик клиента `0x58BFB34` передаёт `isRich[index]` в `GatherItem.InitData` (`0x3B5BC78`), который выбирает модель и масштаб точки. Прототип проверяет тот же запрос `12377` и сохраняет выдачу, расход Vigor, счётчик и исчерпание вместе. Выбор точки по `RichChance`, побочные продукты и восстановление остаются открытыми.

В PW 1.7.6 `gmatter_mine_imp::MessageHandler` проверяет расстояние и блокировку, разыгрывает успех сбора на сервере и при успехе передаёт количество из `_produce_amount`. В Mobile вид rich передаётся при появлении точки и влияет на отображение до запроса сбора. [Допуск в классике](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/matter.cpp#L266-L323) · [Результат сбора](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/matter.cpp#L403-L438)

Для прогона APK задайте положительные `gather_limit` и `make_limit`. Они передаются в полях 326 и 327 пакета `12035`. APK сравнивает счётчики роли с этими пределами в `CheckGatherCondition` (`0x3B5C85C`) и `CheckLifeSkillMakeCondition` (`0x55493A4`). Сервер проверяет эти же пределы до списания Vigor и материалов. `12331` возвращает сохранённые счётчики после входа, а `12062` — после действия. Числа в примере заданы для стенда. Счётчики относятся к роли и сохраняются в SQLite без суточного сброса. Для профилей автоматической проверки эти поля необязательны.

Для проверки восстановления Vigor добавьте `--include-ap-caps` при создании профиля ремесла и выберите привязанные предметы `705` и `706` в профиле сумки с `--game-bag-data`. Генератор берёт предел AP для каждого уровня из `LevelUp_JD.Stamina`. `UsableItem_JD` задаёт для обоих предметов операцию `ScriptId=283` с `ConsumeFlag=1`, без задержки, с `UseParamA` 50 и 100 соответственно. Обычный запрос использования предмета `10894` передаёт количество. Если выбранное количество выводит AP за предел, `OnCommonItemNumberChose` (`0x36D8DC8`) показывает сообщение `StrDictionary_JD[152472]` и уменьшает число до доступного. Стенд отклоняет пришедший запрос целиком, если его количество вывело бы AP за предел, а допустимое использование сохраняет остаток предметов и новый AP одной транзакцией. `12432` передаёт новый AP в поле 50.

Для пополнения Contribution включите повышение рангов в профиле ремесла и выберите, например, привязанный `707` или `858` в сумке с `--game-bag-data`. Выдайте предмет роли через `GlobalGameServer.grant_item` и примените его обычным запросом `10894`. Таблица `UsableItem_JD` задаёт `ScriptId=232`, `ConsumeFlag=1` и число единиц вклада за предмет в `UseParamA`. `CommonItem_JD` задаёт допуск по уровню и возможность применения нескольких предметов за раз в `IsCanBatchUse`. `10408` передаёт остаток стака, а `12432` передаёт новый баланс в поле 32. Вклад и остаток сохраняются одной транзакцией. Повышение ранга расходует этот же баланс.

Для сценария повышения запустите генератор с `--gather-level 0 --cooking-level 0 --starting-contribution 3`. Он добавит в профиль ранги из `LifeSkillLevelUp_JD`. Первые строки объекта `rank_up` выглядят так.

```json
{
  "starting_contribution": 3,
  "rows": {
    "2001": {"player_level": 17, "contribution": 1, "silver": 1000},
    "2002": {"player_level": 17, "contribution": 2, "silver": 1500},
    "11001": {"player_level": 17, "contribution": 1, "silver": 1000},
    "11002": {"player_level": 17, "contribution": 2, "silver": 1500}
  }
}
```

`starting_contribution` задаёт тестовый вклад роли. Серебро берётся из общего кошелька, который пополняется экономикой стенда. Из `LifeSkillLevelUp_JD` берётся строка `2001 + текущий ранг` для Gathering или `11001 + текущий ранг` для Cooking. Кнопки APK вызывают подтверждение серебра в исходном мире и отправляют `12358` с типом навыка `2` или `11`. Успешный ответ `10724` содержит новый ранг и остаток вклада, а `12432` публикует новый баланс серебра. При входе `12331` выдаёт сохранённые ранги, а `12432` передаёт вклад в поле 32. В лаборатории ранг, вклад и серебро фиксируются одной транзакцией.

В `PlayerData` APK новый массив рангов заполнен нулями, после входа его заполняет `12331`. Профиль позволяет задать начальные значения для проверки. `PengRenLogic.InitUI` по `0x309E910` отображает нулевой ранг Cooking через `StrDictionary_JD[17682]` с подписью `Not Learned` в EN ASTC 3715.

`PengRenLogic.InitObjList` по `0x309F5C8` строит список Cooking из локальной таблицы `LifeSkillMaking`, отбирая `BelongTypeID=11` и нужную подкатегорию. `LifeSkillMaking_JD[6200]` находится в подкатегории `2` и требует `NeedSkillLevel=1`. `PengRenLogic.OnClickMakeDrug` по `0x309EF30` проверяет ранг Cooking у выбранной строки. Статус изучения для этого рецепта определяется рангом навыка.

Сбор, изготовление, повышение, исчерпание лабораторного лимита и восстановление Vigor предметами проверены автоматическими TCP-тестами. Точка исчерпывается для всей сцены и экземпляра и остаётся исчерпанной после перезапуска. Открыты живой сценарий APK, фактическое первое серверное значение рангов новой роли, начисление вклада гильдии и Vigor за события, исходные значения суточных лимитов и правила их сброса, повторное появление точки, богатый сбор и побочные продукты.

PW 1.7.6 проверяет инструмент до начала сбора и завершает собственную серверную сессию успехом или отменой. При изготовлении классика проверяет деньги, свободный слот и материалы перед списанием, а клиенту отправляет отдельное обновление результата. Эти обработчики задают случаи для сравнения, а количества, условия допуска и расходы Mobile берутся из Global. [Сбор PW 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/actsession.cpp#L1051), [изготовление PW 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L13549)

#### Отказ записи второй стопки ингредиентов

TCP-тест Grass Dew начинает с двух стопок Vegetable Bud. Когда SQLite пропускает обновление остатка второй стопки или удаление второй стопки целиком, ранее исчезала только первая стопка из двух овощей, но сервер выдавал 50 Grass Dew и расходовал 5 AP.

Теперь списание использует штатный обработчик стопок. При отказе восстанавливаются исходные GUID и количества, сохраняются 20 AP и нулевой счётчик Make. После рестарта штатный запрос `12125` расходует ровно 5 овощей и 5 AP, добавляет 50 привязанных Grass Dew и переводит Make в 1. [TCP-тест](test_global_game.py) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

### Сбор Hoelen и изготовление Healing Pill

Для отдельного профиля обычной алхимии передайте генератору `--position-id 4 --point-index 0 --recipe-id 6000 --gather-level 1 --cooking-level 0 --potion-level 0 --starting-contribution 1`. Остальные параметры берутся из примера выше. Точка сбора находится в `(256, 300, 280)` в Celestial Vale. Для входа рядом с ней подходит `(256, 300.36, 280)` на базовой поверхности `yw_xinshoucun.poles`. Добавьте в профиль сумки обычный `7000` Hoelen и привязанный `6000` Healing Pill. Для начального повышения роли уровня 17 понадобится 1000 серебра.

Из `GatherScenePos_JD[4]` и `Gather_JD[201]` берутся место точки и выдача десяти Hoelen за десять Vigor. `LifeSkillMaking_JD[6000]` из GER ASTC 3715 требует первый ранг алхимии, пять Hoelen и пять Vigor за пять Healing Pill. Генератор записывает `recipe.skill_type=12` из `BelongTypeID` и выбирает стоимости повышения из `LifeSkillLevelUp`. Клиент запрашивает повышение типом `12` в `12358`, а при входе получает ранг в поле 3 пакета `12331`. Обычные зелья идут через тот же `12125` и общий с Cooking счётчик Make. Автоматический TCP-тест проверяет отказ на ранге 0, повышение, изготовление, предел счётчика и состояние после перезапуска.

Для проверки побочного продукта добавьте `--include-recipe-byproduct` в генератор и обычный `7300` Nutritious Fluid в профиль сумки. Для `6000` поля `ConconmitantID`, `ConcomitantNum` и `ConcomitantChance` содержат `7300`, `1` и `0.5`. Генератор сверяет ID с `Tab_LifeSkillMaking` из APK. Клиентская таблица содержит ID без количества и шанса. Для одного запроса `12125` (`productid=6000`, `materialid=7000`, `count=1`) стенд интерпретирует `0.5` как долю 1/2 и сравнивает её с одной случайной величиной. Изменения сумки передаются в `10408`, Vigor в поле 50 `12432`, счётчик Make в поле 2 `12062` при типе 1. SQLite сохраняет расход, счётчик и оба результата вместе.

6 декабря 2026 года LabByproduct уровня 17 на Global AppGallery 17990 / ASTC 3715 выполнил одну штатную операцию Craft. Ветка стенда получила контрольное значение 0.25 при лабораторной интерпретации 0.5. AP снизился с 10 до 5, Hoelen с 10 до 5, Healing Pill вырос с 1 до 6, Nutritious Fluid появился в количестве 1. SQLite подтвердила состояние и Make=1. Масштаб исходной вероятности остаётся открытым. [До изготовления](../research/screenshots/craft/labbyproduct-make.png) · [Результат в Bag](../research/screenshots/craft/labbyproduct-fluid.png) · [Приёмка #166](https://github.com/CPiracy/PWMobile/issues/166)

Если выпавший побочный продукт не помещается, стенд отменяет всё изготовление. TCP проверяет этот отказ, успешное изготовление после освобождения слота, промах и повторный вход. В PW 1.7.6 `ProduceItem` проверяет свободный слот и материалы, передаёт `produce_once` и выбрасывает остаток результата, который не поместился. Для Global остаются открытыми масштаб шанса, реакция на нехватку места, порядок розыгрыша при нескольких циклах и проверка выдачи в APK. [Изготовление PW 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L14363-L14617)

### Каталог пополнения

Для локальной проверки экрана добавьте `--game-recharge-catalog` к игровому серверу. После подтверждения входа `12229` включает `openrecharge`. На запрос видимости `10792` сервер отвечает `10289`, а APK строит каталог по `RechargeNew`. Без флага экран закрыт. В сценарий входит просмотр каталога. Подтверждение и зачисление через локального провайдера остаются в [#19](https://github.com/CPiracy/PWMobile/issues/19).

#### Локальные тестовые ваучеры

Добавьте `--game-vouchers /path/to/lab-vouchers.json` к игровому серверу. Файл содержит одноразовые коды и суммы в связанной тестовой валюте.

```json
{"LAB-CREDIT-25": 25, "LAB-CREDIT-40": 40}
```

Для роли текущего аккаунта отправьте `POST /characters/{id}/wallet/vouchers` с действующим токеном и телом `{"code":"LAB-CREDIT-25"}`. Ответ содержит ID роли, валюту, сумму и баланс на момент начисления. Активная роль получает обновление кошелька. Повтор для той же роли возвращает сохранённую квитанцию без повторного начисления. Использованный другой ролью код возвращает `404`. При переполнении кошелька код остаётся доступен.

Коды регистрозависимы. В базе хранятся их хэши и квитанции. Чтобы снять все предложения и сохранить возможность повторить запрос квитанции, передайте файл с `{}`. Без параметра маршрут отключён. Это собственный способ тестового начисления через локальный HTTP API. Приёмка экрана и оплата через магазин остаются в [#19](https://github.com/CPiracy/PWMobile/issues/19). [Тесты](test_global_game.py)

### Место на диске для стенда

Перед созданием AVD, распаковкой ресурсов или длинным прогоном проверьте том вывода и системный том Windows. Укажите ожидаемый пиковый объём новых файлов плюс 5 ГиБ резерва. Например, для 20 ГиБ рабочих файлов проверьте запас 25 ГиБ.

```sh
python3 -B experiments/check_lab_space.py --path "$lab" --min-free-gib 25
```

При съёмке карт скрипт проверяет резерв перед началом серии, а общий захват PNG повторяет проверку перед каждым кадром. При остатке меньше 5 ГиБ захват прекращается. На WSL ориентируйтесь также на системный диск Windows, на котором растёт виртуальный диск.

Используйте общий SDK и подготовленный базовый кэш. После проверки перенесите в репозиторий только нужные для воспроизведения материалы и снимки приёмки. Удалите промежуточные образы и временные копии прогона после проверки, что их можно воссоздать из сохранённых входов и что они больше не используются.

### Windows Android Emulator

Локальный сервер можно оставить в WSL, а Android запускать на Windows. После первой инициализации APK базовый AVD сохраняет проверенный кэш. [Подготовка, повторный запуск и проверка рендера](../research/windows-android-pilot.md).

### Испытания точек прибытия

Для отдельного стенда замените команду запуска сервера на `run_global_map_lab.py` с теми же аргументами и добавьте `--map-profiles "$lab/scenes" --map-request "$lab/transfer.json"`. После входа роли оператор может назначить сцену через локальный файл. Подставьте имя созданного аккаунта и ID его персонажа.

```sh
printf '%s\n' '{"account_id":"map-review","role_id":1,"scene_class":3553}' > "$lab/transfer.next"
mv "$lab/transfer.next" "$lab/transfer.json"
```

Сверьте в серверном журнале `map_test_result` и `game_scene_acknowledged`. Перенос работает для активной роли её владельца и использует обычную валидацию профиля и POLE. [Приёмка карт и кадров](../research/map-acceptance.md).

Для съёмки входа, движения и ракурсов на копии базы используйте `capture_global_map_views.py`. Выберите тестовый ADB serial, убедитесь, что персонаж в игровом мире и активна камера 2.5D. Стенд пишет JSON-журнал сервера в файл, указанный через `--server-log`.

Для съёмки нужен Pillow 10.1+. Инструмент сохраняет исходные PNG для автоматического сравнения. Копии в каталоге `review/` подписаны снизу рендерером GLES из Android. Подпись указывает фактическое ADB-имя эмулятора. Для физического устройства указывается Android device. Полная строка GLES доступна в метаданных подписанного PNG и в JSON сцены. Если Android не сообщает рендерер, подпись показывает `GLES · unknown`. [Пример из Etherblade](../research/screenshots/bugs/etherblade-terrain-122/mesa-gles-sample.png). Одиночный кадр без перемещения персонажа снимает следующая команда.

```sh
python3 -B experiments/capture_android_frame.py --serial emulator-5554 --out "$lab/etherblade.png"
```

Для серии сцен передайте их классы в порядке посещения.

```sh
python3 -B experiments/capture_global_map_views.py 618 451 457 \
  --account map-review --role 1 --serial emulator-5554 --look-around \
  --server-log "$lab/world.log" --request "$lab/transfer.json" --out "$lab/map-frames"
```

На каждую сцену сохраняются кадры и JSON с назначением, принятыми и отклонёнными позициями. В `walk_probes` каждый кадр прохода связан с фактической стартовой позицией, последней принятой позицией и числами принятых и отклонённых шагов за время этого прохода. `null` в `last_saved_position` означает, что во время прохода сохранённой позиции не было. Выход за границу площадки сверяйте по координатам и кадру. [Примеры кадров](../research/map-visual-rechecks.md).

#### Быстрая серия отрисовки

Войдите на тестовую роль один раз и проверьте фактический рендерер через `GpuAstcArrayControl`. Затем передайте подготовленные классы одним вызовом. Сервер назначает каждую следующую сцену через локальный файл, а скрипт ждёт подтверждение APK и снимает кадры. Передача происходит в текущем игровом соединении.

```sh
time python3 -B experiments/capture_global_map_views.py 5 43 93 668 3505 3553 11 \
  --account map-review --role 1 --serial emulator-5554 \
  --server-log "$lab/world.log" --request "$lab/transfer.json" --out "$lab/map-batch" \
  --sample-at 5 --settle-seconds 15 --walk-count 0
```

Перечислите классы с подготовленными профилями и начните с класса, отличного от текущего. Этот проход показывает загрузку назначения и окружение в точке. Для пустого или спорного кадра снимите повтор с более длинным интервалом, например `--sample-at 5 15 --settle-seconds 28`. В приёмке движения и штатных маршрутов используйте проход с координатами, вход и выход через игровое действие. [Кадры и замер пакетного прохода](../research/map-acceptance.md#пакетный-прогон-без-повторного-входа).

#### Точки в уже загруженной сцене

Сгруппируйте проверяемые точки по классу. Загрузите нужный класс в APK один раз и передайте файл со списком XYZ. Стенд проверяет активную роль, класс и поверхность POLE. Точную высоту сервер берёт из ресурса карты. Результат с неоднозначным слоем или положением вне сетки сохраняется как отказ, после чего прогон идёт к следующей точке. По завершении списка команда возвращает код 1, если были отклонённые точки или APK не подтвердил координаты к моменту кадра.

```sh
time python3 -B experiments/capture_global_map_views.py 11 \
  --account map-review --role 1 --serial emulator-5554 \
  --server-log "$lab/world.log" --request "$lab/transfer.json" --out "$lab/etherblade-points" \
  --points research/screenshots/map-acceptance/same-scene-points/etherblade-points.json \
  --settle-seconds 5 --sample-at 2 --walk-count 0
```

Кадр снимается после отправки точки сервером в то же соединение. Запись содержит исходный XYZ, координаты с высотой POLE, номер экземпляра и позицию из сообщения APK, полученного до кадра. Для контрольных точек добавьте `--walk-count 1` и проверьте координаты, вернувшиеся из APK. Для места с неполным окружением сделайте поздний кадр. [Замер и снимки](../research/map-acceptance.md#точки-в-уже-загруженной-сцене).

#### Выход из экземпляра

Для проверки выхода из экземпляра укажите оба параметра `--expect-exit-to` и `--expect-exit-position`, например `--expect-exit-to 11 --expect-exit-position 206.42 323.463 201.0` для лабораторных 3504 и 3505. Скрипт нажимает `Leave → Confirm` в APK и проверяет последовательность перехода, назначения и подтверждения от той же роли. В отчёт входят кадры диалога и прибытия. Эта команда рассчитана на расположение кнопок Abyssal Realm в ландшафтном режиме 960×540 и пропорциональных разрешениях.

### Обновление галереи карт

Генератор объединяет журналы и скриншоты из `research/`, файл `destinations.csv` из аудита и оригинальную таблицу `SceneClass_JD.txt` из English Update. Он проверяет наличие каждого файла, включённого в галерею. [Аудит точек](../research/map-destinations.md#воспроизведение-аудита), [галерея](../research/map-gallery.md).

```sh
python3 -B experiments/build_map_gallery.py --research research \
  --audit /path/to/destinations.csv --scene-table /path/to/SceneClass_JD.txt \
  --output out/map-gallery
```

### Инвентарь и проверка мешей

Для исходного Global AppGallery 17990 и каталога ASTC 3715 используйте `UnityPy==1.25.2`. Команда сверяет пакеты с индексами CDN и сопоставляет точные ключи мешей с тестами. [Результаты и скриншоты](../research/map-mesh-acceptance.md).

```sh
python3 -B experiments/inspect_map_meshes.py --apk "$apk" --resources "$assets" \
  --coverage research/map-coverage.tsv --cases research/map-mesh-cases.tsv --out "$lab/meshes"
```

Чтобы повторить измерение края Bottom Plane, укажите оригинальный `fb_ronghuoxin_single.data` из Puffer и X/Z проверенного шага. Команда возвращает все пересечения выбранных коллайдеров по высоте. [Положение и отказ](../research/map-visual-rechecks.md#bottom-plane-451).

```sh
python3 -B experiments/probe_mesh_surfaces.py /path/to/fb_ronghuoxin_single.data \
  --scene BuildPlayer-fb_ronghuoxin_Single --object "^Scene$" \
  --xz 146.30880737 290.40328979 --xz 145.99101766 290.03176880 --xz 145.83212280 289.84600830
```

Для клумбы Abyssal Realm используйте исходный `fb_hongmengjing_single.data` из Sub. Ключ `--object-id` выбирает нужную копию объекта, а `MeshFilter` учитывает подмеш и корневой `Transform` статического батча.

```sh
python3 -B experiments/probe_mesh_surfaces.py /path/to/fb_hongmengjing_single.data \
  --scene BuildPlayer-fb_hongmengjing_Single --component MeshFilter --object-id 2510 \
  --xz 63.31 76.96 --xz 61.8 75.4 --xz 64.8 78.5
```

### Статическая витрина Mall

Соберите профили из сохранённого каталога Global `ResData/EN/Table`. Товар
`YuanBaoShop[3213]` выдаёт Inheritance Stone за 6 YuanBao. Клиент читает
витрину из своих ресурсов. Начальный YuanBao задаётся локально на роль.

```bash
python3 experiments/build_global_mall_profile.py \
  --item-tables "$global_tables" --goods-id 3213 \
  --starting-yuanbao 30 --bag-slots 20 > "$lab/mall-profiles.json"
jq .mall "$lab/mall-profiles.json" > "$lab/mall.json"
jq .backpack_selection "$lab/mall-profiles.json" > "$lab/mall-bag.json"
```

Добавьте к команде запуска игрового сервера `--game-mall "$lab/mall.json"
--game-bag "$lab/mall-bag.json" --game-bag-data "$global_tables"`. В
существующем профиле сумки добавьте `items` из `backpack_selection` к
текущему списку предметов. В копии базы с новой ролью ожидаются 30 YuanBao
до покупки, 24 после покупки и один предмет 2028 в сумке. После повторного
входа сравните баланс и количество. [Границы сценария на стенде](../research/ui-acceptance.md#обычная-витрина-mall)


### Получение первой награды Activeness

Добавьте в профиль сцены NPC с `data_id=1007`, `level=28` и `force=3`.
Укажите его `server_id` в боевом профиле стенда и используйте роль
15 уровня или выше. В каталоге сумки нужен предмет 802 с привязкой
и размером стака из `CommonItem`. Вариант для `--game-bag-data`
использует `"items": {"802": {"bound": true}}`.

Сохраните профиль награды и передайте его через
`--game-activeness "$lab/activeness.json"`.

```json
{
  "day_start_hour_utc": 16,
  "minimum_level": 15,
  "defeat": {"npc_data_id": 1007, "activity_id": 20, "points": 20, "limit": 1},
  "reward": {"award_index": 0, "required_points": 20, "item_id": 802, "quantity": 1}
}
```

В примере игровой день начинается в 16:00 UTC. Для проверки победите
авторскую боевую цель, откройте Event и запросите первую награду.
Локальный протокол выдаёт один предмет 802 и сохраняет отметку получения.
[Пакеты и границы сценария](../research/ui-acceptance.md#первая-награда-activeness)

Чтобы добавить второй порог в авторский профиль, включите в каталог сумки предмет 2000 и настройте боевой сценарий с доступными 40 очками. Существующий `reward` задаёт первый порог. Поле `additional_rewards` добавляет независимые выдачи поверх него.

```json
"additional_rewards": [
  {"claim_id": 1, "award_index": 1, "required_points": 40, "item_id": 2000, "quantity": 1}
]
```

`claim_id` передаётся в теге 1 запроса `11174` и определяет, какая выдача уже получена. `award_index` задаёт бит отметки в `12695`. Идентификаторы запросов и номера битов должны быть уникальны каждый в своём наборе. После выдачи очки сохраняются, а отметка восстанавливается после повторного входа по текущему номеру бита. Пример использует порог и предмет из `ActivenessShop[1]` для авторского игрового сценария.

### Обмен Hero’s Order

Соберите профиль из тех же таблиц Global. Первая строка `ExchangeShop`
выдаёт Lv.1 Dark Sigil за 10 Hero’s Order на роли от 30 уровня.

```bash
python3 experiments/build_global_exchange_profile.py \
  --item-tables "$global_tables" --starting-glory-coins 530 \
  --day-start-hour-utc 16 --bag-slots 20 > "$lab/exchange-profiles.json"
jq .exchange "$lab/exchange-profiles.json" > "$lab/exchange.json"
jq .backpack_selection "$lab/exchange-profiles.json" > "$lab/exchange-bag.json"
```

Передайте `--game-exchange "$lab/exchange.json"` и добавьте предметы из
`backpack_selection` к используемому профилю сумки или передайте
`--game-bag "$lab/exchange-bag.json" --game-bag-data "$global_tables"`.
Параметр `--day-start-hour-utc` задаёт час сброса для локального мира.
В примере 16:00 UTC соответствует полуночи UTC+8. Серверное правило
оригинального обмена известно с точностью до суточной периодичности.
[Пакеты и проверка](../research/ui-acceptance.md#обмен-heros-order)


### Историческая витрина Token Exchange

Соберите профиль события 147 из сохранённых таблиц Global.

```bash
python3 experiments/build_global_token_shop_profile.py \
  --item-tables "$global_tables" --starting-yuanbao 2500 --bag-slots 20 > "$lab/token-profiles.json"
jq .token_shop "$lab/token-profiles.json" > "$lab/token-shop.json"
jq .backpack_selection "$lab/token-profiles.json" > "$lab/token-bag.json"
```

Передайте `--game-token-shop "$lab/token-shop.json" --game-bag "$lab/token-bag.json"
--game-bag-data "$global_tables"`. В совмещённом профиле используйте одно
начальное значение YuanBao и добавьте предметы из `backpack_selection` к
профилю сумки. Даты берутся из оригинального периода 25 ноября — 1 декабря
2026 года в UTC+8. В протокольном тесте серверные часы находятся внутри
этого окна. [Пакеты и условия](../research/ui-acceptance.md#историческая-витрина-token-exchange)


### Суточный лимит локального магазина NPC

В собственном JSON-профиле `--game-shop` можно добавить к предложению
`"daily_limit": 3`. Это число единиц, которые одна роль может купить
у этого предложения за сутки UTC. Например, покупка двух единиц оставляет
одну до полуночи. Счётчик хранится в базе вместе с сумкой и кошельком.
Для предложений без параметра суточный лимит отсутствует. [TCP-тест](test_global_game.py)

### Повтор покупки у Forger в Global APK

Используйте копию локальной базы с ролью Blade Soul в Tellus City, балансом 100 серебра в таблице кошелька и без River Journey в сумке. Запустите оригинальный профиль Forger на изолированном Android, запишите смещение журнала перед входом, откройте нужную роль и выберите Forger, чтобы появилась кнопка Speak. Координаты кнопки задаются для кадра 960×540. Инструмент проверяет запись нового слота, цену и событие покупки. Файлы каждого прогона сохраняются в новом каталоге.

```sh
offset=$(stat -c %s "$lab/world.log")
# После записи смещения войдите в тестовую роль и выберите Forger.
python3 -B experiments/verify_forge_store.py --serial emulator-5554 \
  --state "$lab/world.sqlite3" --server-log "$lab/world.log" --role 1 \
  --entry-offset "$offset" --speak 626 320 --out "$lab/forge-store"
```

### Повтор проверки голосовых настроек

На отдельной копии Android AVD откройте английский Global AppGallery 17990 с ресурсами ASTC 3715 в окне 960×540. После штатного входа откройте пустую вкладку Party и панель Chat Settings. Укажите выделенный ADB и новый каталог кадров.

```powershell
python -B experiments/verify_voice_settings.py --adb "$env:ANDROID_HOME/platform-tools/adb.exe" `
  --adb-port 5056 --serial emulator-5584 --out out/voice-settings
```

Контроль меняет Voice Auto-play → Party и Real-time Party/Group MSG по отдельности. Затем он проверяет закрытие панели, повторное открытие и возврат обеих настроек к исходному состоянию после ещё одного повторного открытия. Команда сохраняет кадры и `summary.json` и сообщает ошибку при расхождении. Для отрицательного контроля запустите её на пустой вкладке Party с закрытой панелью. Ожидается код 1 до переключения настроек. [Результат живого повтора](../research/voice-chat.md#автоматический-повтор-настройки-голоса)

### Повторяемая проверка построек

Снимайте один ракурс в несколько моментов после подтверждения входа. Для профиля Design Preview используйте стандартную камеру 2.5D, Mesa llvmpipe и 960×540. Инструмент сравнения использует Pillow. [Условия и результаты](../research/map-structure-checks.md).

```sh
python3 -B experiments/capture_global_map_views.py 457 \
  --account map-review --role 1 --serial emulator-5554 \
  --server-log "$lab/world.log" --request "$lab/transfer.json" --out "$lab/map-frames" \
  --settle-seconds 18 --sample-at 5 12 --walk-count 0
python3 -B experiments/compare_scene_frames.py \
  --profile experiments/scene_visual_profiles/design-preview-457.json \
  --reference research/screenshots/map-acceptance/recheck/457-entry.png \
  --frames "$lab/map-frames/457-settle-5s.png" "$lab/map-frames/457-settle-12s.png" \
  "$lab/map-frames/457-entry.png"
```

### Появление грунта после штатного входа в Etherblade

Используйте копию локальных данных с ролью у Guide на XYZ `120.224266 / 299.480011 / 71.807785`, стандартную камеру 2.5D, разрешение 960×540 и рендерер с успешным контролем ASTC. Дождитесь сообщения `Waiting for role …`, затем выберите эту роль в Global APK и оставьте камеру и персонажа на месте. [Контроль формата и исходная серия](../research/terrain-rendering.md#грунт-при-задержанной-отправке-npc)

```sh
python3 -B experiments/capture_global_map_views.py 11 \
  --observe-entry --serial emulator-5554 --role 3 \
  --server-log "$lab/world.log" --out "$lab/etherblade-frames" \
  --sample-at 5 10 15 20 25 30 40 --settle-seconds 50
python3 -B experiments/compare_scene_frames.py \
  --profile experiments/scene_visual_profiles/etherblade-11-loading.json \
  --reference research/screenshots/bugs/etherblade-terrain-122/mesa-ground-before-npc.png \
  --capture "$lab/etherblade-frames/11.json"
```

JSON серии хранит начало и конец каждого вызова съёмки относительно обнаружения серверного ACK. Интервал включает чтение PNG по ADB и сохранение файлов. Сверка проверяет класс сцены, назначенный XYZ с допуском 5 см, каменную дорожку и стену дома. Для подтверждения нужны как минимум два последовательных совпадения всех участков в конце серии. Отчёт показывает начало последней съёмки с несовпадением, конец первой съёмки с совпадением и конец подтверждающей съёмки. Код 1 означает, что серия не подтвердила появление выбранных участков. Время чтения ресурсов и активации блоков в Unity остаётся отдельной проверкой.

## Офлайн-проверка protobuf Global 17990

Корпус проверяет тела сообщений собственного локального сервера и синтетические запросы из подтверждённых сериализаторов Global. Они покрывают создание роли и отказ при занятом имени, восстановление и отмену заданий, слоты сумки, уровень усиления, личный Depot, покупку у Forger и обновление серебра до 50 и до явного нуля. Для запуска проверки после установки инструментов достаточно файлов из клона и Python. [Корпус](protocol/global_17990_payloads.json) · [Тикет #138](https://github.com/CPiracy/PWMobile/issues/138)

Фикстура `12384 CG_SKILL_WASH` воспроизводит пустое тело запроса из сериализатора исходного клиента Global 17990 по адресу `0x4205190`. Клиент отправляет запрос после подтверждения Reset Skills для прокачанного умения. Ответ сервера и изменения навыков, привязок и ресурсов остаются в приёмке. [Наблюдения редактора](../research/ui-acceptance.md#контракт-запроса-reset-skills) · [Тикет #50](https://github.com/CPiracy/PWMobile/issues/50)

Фикстура `11967 CG_SKILL_LEVEL_UP` использует ID расширения Tiger Maw 41101 и форму 0 из архивной сессии. Синтетическое тело сохраняет явно переданный ноль поля 2, как штатный сериализатор. Сценарий подтверждает только клиентский запрос. [Разбор](../research/ui-acceptance.md#штатное-повышение-ранга-умения) · [#3](https://github.com/CPiracy/PWMobile/issues/3)

```sh
python3 -m venv .venv-protocol
. .venv-protocol/bin/activate
python -m pip install grpcio-tools==1.86.0 protobuf==7.36.2
python -B -m unittest discover -s experiments/protocol -p test_global_17990.py -v
```

Для нового примера добавьте в JSON код и направление сообщения, тип из проверяемой схемы и сценарий. Запишите в `body_hex` тело сообщения без TCP-заголовка, а в `fields` ожидаемые по сценарию значения. Сохраняйте явные нули, порядок повторов и отсутствие пропущенных полей. Для сообщений локального сервера используйте те же байты в соответствующем TCP-тесте. [TCP-тесты](test_global_game.py)

Тест компилирует схемы в дескрипторы, сравнивает результат декодирования со значениями `fields` и проверяет повторную сериализацию. Если стандартный кодек меняет порядок тегов, зафиксируйте его результат отдельно в `encoded_hex`. Например, локальный ответ создания роли пишет GUID раньше пола и профессии. TCP-тест сравнивает исходный порядок байтов.

Живой обмен в APK и правила транспорта проверяются отдельно. [Роль](../research/network.md#поля-сообщений-для-первого-входа) · [Задания](../research/quest-runtime.md#схема-protobuf-global-appgallery-17990) · [Сумка](../research/inventory.md#схема-protobuf-обновления-слота)

## Параллельная регрессия без Android

В корне свежего клона полный набор серверных, ресурсных и protobuf-тестов запускается через `uv` и шесть процессов `pytest-xdist`. Установка пакетов нужна только для подготовки окружения. Серверные сценарии используют временные SQLite и свободные локальные порты.

```sh
uv run --python 3.14 --with pytest==9.2.0 --with pytest-xdist==3.8.0 \
  --with UnityPy==1.25.2 --with grpcio-tools==1.86.0 --with protobuf==7.36.2 \
  -- python -B -m pytest -n 6 -p no:cacheprovider experiments
```

Для точечной проверки передайте нужный файл вместо `experiments` и при необходимости добавьте `-k`. Прямой запуск `unittest` из предыдущего раздела подходит для проверки схем отдельно. [Распределение тестов](https://pytest-xdist.readthedocs.io/en/stable/distribution.html) · [Замер на удалённом стенде](../research/self-hosted-acceptance.md#пилот-нагрузки-на-удалённом-ubuntu)

### Проверка отдельного игрового действия

Начните с одного пункта приёмки. В исследовании найдите сборку Global, исходное действие и уже сохранённые пакеты или таблицы. Для нового запроса зафиксируйте номер сообщения, поля и наблюдаемый результат. Если доступен только код клиента, используйте его для проверки отправляемых полей. Результат исходного сервера сверяйте по сохранённой трассе.

В серверном тесте используйте обычное TCP-действие, временную SQLite и короткий профиль. Сначала запустите этот тест на исходном коммите. После изменения проверьте ответ, сохранённое состояние и повторный вход. Пример трёх узких проверок с установленным Python 3.14 и кэшированным окружением `uv` запускается из `experiments`.

```sh
uv run --offline --python 3.14 --no-project -- python -B -m unittest -q \
  test_global_game.GlobalGameTest.test_authored_blademaster_starter_rewards_and_unlocks_next_mission \
  test_global_game.GlobalGameTest.test_depot_withdrawal_with_a_full_backpack_preserves_both_stacks_after_relogin \
  test_global_game.GlobalGameTest.test_native_guild_chat_follows_local_membership_after_leaving_and_rejoining
```

| Тикет | Что проверяет тест | Что остаётся в приёмке |
|---|---|---|
| [#14](https://github.com/CPiracy/PWMobile/issues/14) | Принятие 105, +16 опыта и +29 серебра, отдельное принятие 254 и сохранение после перезапуска | Исходный триггер цели, текст и варианты диалога. [Источники](../research/quest-runtime.md#сверка-первого-задания-105) |
| [#95](https://github.com/CPiracy/PWMobile/issues/95) | Полная Bag при выдаче оставляет обе стопки, включая GUID, размер и привязку | Исходное правило выбора Bag или Knapsack. [Источники](../research/inventory.md#личный-depot-на-стенде) |
| [#8](https://github.com/CPiracy/PWMobile/issues/8) | Обмен по TCP между членами гильдии и прекращение доставки при выходе | Синхронизация членства и отображение Guild. [Источники](../research/world-chat.md#обычный-чат-guild) |

Сохраняйте в существующем тикете ссылку на результат и отдельно указывайте наблюдение, которого ещё не хватает. Визуальный результат и серверный сценарий оригинала сверяются по записи полного клиента, если эти шаги входят в критерий.

## Инструменты

| Инструмент | Для чего использовать | Статус |
|---|---|---|
| [Il2CppDumper v6.7.46](https://github.com/Perfare/Il2CppDumper/releases/tag/v6.7.46) | Восстановление типов, полей, методов, RVA и карты символов из пары ELF и metadata | Проверен на четырёх RU/Global APK. `dump.cs` содержит декларации и адреса. С CN текущий инструмент остановился на проверке заголовка |
| [Cpp2IL 2022.1.0-pre-release.21](https://github.com/SamboyCoding/Cpp2IL/releases/tag/2022.1.0-pre-release.21) | Альтернативный анализ IL2CPP и восстановление приближённого IL для подходящих методов | Исходник предварительного релиза принимает metadata 23 и 24. [2022.0.7](https://github.com/SamboyCoding/Cpp2IL/blob/2022.0.7/LibCpp2IL/Metadata/Il2CppMetadata.cs) исключает 23. Поддержку тел методов на этих APK ещё предстоит проверить. [Проверка версии в предварительном релизе](https://github.com/SamboyCoding/Cpp2IL/blob/12c8b44/LibCpp2IL/Metadata/Il2CppMetadata.cs) |
| [Il2CppInspector 2021.1](https://github.com/djkaty/Il2CppInspector/releases/tag/2021.1), [Il2CppInspectorRedux 2026.2](https://github.com/LukeFZ/Il2CppInspectorRedux/releases/tag/2026.2) | Вторая карта типов и адресов, импорт в дизассемблер | Матрица заявляет Unity 5.6 и 2017.4 для metadata 23/24. Redux — поддерживаемый форк. Запуски на PWM пока не проверены. [Матрица](https://github.com/LukeFZ/Il2CppInspectorRedux#version-support) |
| [Ghidra 12.2](https://github.com/NationalSecurityAgency/ghidra/blob/Ghidra_12.2_build/GhidraDocs/GettingStarted.md) | Проверка тел нативных методов, ветвлений и ввода-вывода по адресу | Для этой версии нужен JDK 25 x64. Подсказки IL2CPP связывают имена методов с машинным кодом. Запуск Ghidra здесь не выполнялся |
| [Capstone 5.0.9](https://pypi.org/project/capstone/5.0.9/) | Точечное дизассемблирование ARM и AArch64 по адресу из дампа | Проверен на старых RU и Global. В результате получены подтверждения TCP и фрейминга по обеим сборкам |
| [JADX](https://github.com/skylot/jadx) | Исследование Java-обвязки, первого запуска и SDK в DEX | В старых APK по три DEX. Сетевой код IL2CPP проверяется отдельно |
| [AssetRipper](https://github.com/AssetRipper/AssetRipper) | Инвентаризация Unity serialized assets и AssetBundles | Диапазон версий включает оба локальных APK. Полноту и пользовательский контейнер кэша предстоит проверить |
| [ILSpy / ilspycmd](https://github.com/icsharpcode/ILSpy) | Чтение управляемых сборок Steam при получении доступа | По манифесту подходит Mono-компоновке. Для сравнения проверить клиентские DLL, IFix и наличие тел нужных методов |
| [apksigner](https://developer.android.com/tools/apksigner), [apkanalyzer](https://developer.android.com/tools/apkanalyzer) | Сравнить отпечатки сертификатов, прочитать `versionName`, `versionCode` и манифест | Сопоставлять по конкретному источнику, сборке и ABI. Сертификаты разных каналов могут различаться |

## Опыт 01. Карта типов и методов из Android APK

Запуск с PowerShell 7.4+ и официальным Windows-архивом `Il2CppDumper` v6.7.46. SHA-256 использованного `Il2CppDumper-win-v6.7.46.zip` — `F5FC60DFC5C034C1FF3FC651514416EBD47658A63493207734537FD25FA2DEA2`.

1. Распаковать инструмент в рабочий каталог. В его `config.json` задать `RequireAnyKey=false`, `GenerateDummyDll=false`, `GenerateStruct=false`, `ForceIl2CppVersion=false`. Для этого опыта нужен только `dump.cs`. Остальные параметры оставить из релиза.
2. Установить путь к `Il2CppDumper.exe` в `$tool`. Для RU выбрать `com.pwrd.pwmru.23.apk`, `armeabi-v7a` и новый каталог результата. Для Global использовать команды ниже.

```powershell
$apk = Get-Item -LiteralPath 'C:/Users/admin/Documents/Perfect World Server/Perfect World Mobile/Версия 1.581.0 Perfect World Mobile (speed888)/com.pwrd.pwm.apk'
$abi = 'arm64-v8a'
Get-FileHash -LiteralPath $apk.FullName -Algorithm SHA256
$run = (New-Item -ItemType Directory -Path (Join-Path $PWD 'work/dump-global')).FullName
$out = (New-Item -ItemType Directory -Path (Join-Path $run 'out')).FullName
$zip = [IO.Compression.ZipFile]::OpenRead($apk.FullName)
try {
    foreach ($path in @("lib/$abi/libil2cpp.so", 'assets/bin/Data/Managed/Metadata/global-metadata.dat')) {
        $destination = Join-Path $run ($path.Split('/')[-1])
        [IO.Compression.ZipFileExtensions]::ExtractToFile($zip.GetEntry($path), $destination)
    }

    $stream = $zip.GetEntry('assets/bin/Data/globalgamemanagers').Open()
    try {
        $header = [byte[]]::new(32)
        $stream.ReadExactly($header)
        [Text.Encoding]::ASCII.GetString($header, 0x14, 12).Split([char]0)[0]
    } finally { $stream.Dispose() }
} finally { $zip.Dispose() }

$metadata = Join-Path $run 'global-metadata.dat'
[Convert]::ToHexString([byte[]](Get-Content -LiteralPath $metadata -AsByteStream -TotalCount 8))
& $tool (Join-Path $run 'libil2cpp.so') $metadata $out
if ($LASTEXITCODE -ne 0) { throw "Il2CppDumper exit code $LASTEXITCODE" }
Get-Item -LiteralPath (Join-Path $out 'dump.cs') | Select-Object Name, Length
```

| Сборка | Пара metadata / IL2CPP по журналу | CodeRegistration / MetadataRegistration | Результат |
|---|---|---|---|
| RU 1.265.1 ARMv7 | 23 / 23 | `0x411d1bc` / `0x411d1f4` | `Done!`, код 0, `dump.cs` 29 417 033 байта |
| Global 1.581.0 ARM64 | 24 / 24 | `0x71cf260` / `0x71cf2d0` | `Done!`, код 0, `dump.cs` 47 084 584 байта |
| RU 1.781.3 ARM64 | 31 / 31 | `0x6cb7cf8` / `0x6debc10` | Предупреждение при обработке ELF, затем `Done!`, код 0, `dump.cs` 56 181 098 байт |
| Global 1.799.0 ARM64 | 31 / 31 | `0x6ead2d0` / `0x6fe3cb8` | Аналогичное предупреждение, затем `Done!`, код 0, `dump.cs` 57 241 390 байт |
| CN 1.818.0 ARM64 | Заголовок начинается с `94 43 72 12` | — | `Metadata file not found or encrypted.` Код 0, `dump.cs` отсутствует |

Старая пара проверена повторно в чистых каталогах. Для свежих APK подставить нужный путь, ARM64 и чтение версии Unity с `0x30` в 64-байтовом заголовке `globalgamemanagers`. Критерий успеха включает наличие `dump.cs` с адресами нужных методов. Сообщение инструмента и префикс CN устанавливают несовместимость этого файла с проверенной версией парсера. Способ хранения метаданных пока неизвестен.

Для Linux или WSL релиз публикует отдельный .NET-архив. Извлечь ту же пару членов APK через `unzip -p`, затем запустить `dotnet /path/to/Il2CppDumper.dll /path/to/libil2cpp.so /path/to/global-metadata.dat /path/to/out` с соответствующей версией .NET. Команды этого варианта здесь не запускались. [Архивы релиза](https://github.com/Perfare/Il2CppDumper/releases/expanded_assets/v6.7.46).

## Опыт 02. Проверка тела метода

Воспроизвести на Global 1.581.0 ARM64. Взять бинарник из опыта 01 и Capstone 5.0.9 в отдельном Python-окружении. Например, в `dump.cs` у `Network.NetworkLogic.ProcessPacket` начало по файловому смещению и RVA `0x28326A4`, следующая функция по `0x2832FA4`. Вывести только этот диапазон и сопоставить цели `BL` с RVA в том же дампе. Сгенерированный вывод хранится вне Git.

```python
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

start, end = 0x28326A4, 0x2832FA4
with Path("work/dump-global/libil2cpp.so").open("rb") as binary:
    binary.seek(start)
    data = binary.read(end - start)

for instruction in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(data, start):
    print(f"{instruction.address:#x} {instruction.mnemonic} {instruction.op_str}")
```

Для контрольного сравнения сверить вызовы преобразования порядка байтов по `0x2832904` и `0x28329C8`, а также переход к разбору сообщения по `0x2832BD4`. Для RU применить `CS_ARCH_ARM` и файловые смещения из ARMv7-дампа. [Адреса и результат](../research/network.md#транспорт-и-кадр-в-старых-сборках).

## Опыт 03. Проверка доступности Windows-депо

Скачать официальную версию [SteamCMD](https://developer.valvesoftware.com/wiki/SteamCMD), проверить Authenticode-подпись Valve на `steamcmd.exe` и запустить из отдельного рабочего каталога.

```powershell
.\steamcmd.exe +force_install_dir ../check-steamcmd +login anonymous +download_depot 2715240 2715241 8903412628987996222 +quit
```

SteamCMD 1794537082 установил сессию Steam Public. Получены код 7 и `Depot download failed : missing license for depot (No subscription)`. Для проверки метаданных использована команда `+login anonymous +app_info_print 2715240 +package_info_print 971927 +quit`. [Результаты и издательский контакт](../research/clients.md#windows--steam).

## Опыт 04. Состав ресурсов для одной сюжетной сцены

В отдельном Python-окружении с UnityPy 1.25.2 запустить `probe_resources.py` с каталогом, где находятся APK, предвходовые кэши и дампы типов из опыта 01. `inspect_scene_sample.py` сверяет выбранные файлы с официальным `SubUpdate.info`, инвентаризирует объекты Unity и собирает рекурсивный список зависимостей сцены по APK. Вывод содержит метаданные и хэши. [Команды, проверенный квест и наблюдения по карте](../research/world-data.md).

## Опыт 05. Подключение оригинального APK в изолированной сети

`local_endpoints.py` поднимает на loopback DNS, тестовый HTTP/TLS и пассивный TCP listener на 3341. Использовался отдельный Android Emulator с KVM внутри пространства имён без внешнего маршрута. Релей к одному публичному CDN применялся отдельным контрольным прогоном. [Настройка стенда и результаты](../research/local-lab.md).

## Опыт 06. Каталог подземелий и ссылки кампании

`inspect_dungeon_catalog.py` сверяет основные пакеты, навигацию и дополнительные блоки RU и Global с APK и сохранёнными каталогами обоих профилей. `inspect_cn_dungeons.py` сравнивает CN с индексами, встроенными в оригинальный APK. `audit_quest_catalog.py` считает ссылки квестов в JD, HJ и сохранённых оверлеях. Используется UnityPy 1.25.2. [Команды для сцен](../research/dungeon-coverage.md#повторение-сверки), [команды для квестов](../research/server-readiness.md#воспроизведение-сверки-квестов).

## Опыт 07. Проверка навигационных сеток

`inspect_poles.py` проверяет структуру файлов `.poles` в APK и зеркале CDN до конца потока. Для файлов CDN также сверяются размер и MD5. В результат попадают пути, хэши и счётчики сетки и дополнительных регионов. [Команды и подтверждённая связь с состоянием экземпляра](../research/navigation.md).

## Опыт 08. Условные NPC и квестовые события

`inspect_client_npcs.py` сверяет `ClientNpc` и `SceneNpc` с каждым `CopyScene` в JD и HJ, записывая только ID и количество строк. `audit_quest_catalog.py` в `client_event_audit` показывает отдельные квестовые ссылки и слоты действий, доступные встроенному диспетчеру. Для этих проверок используется UnityPy 1.25.2. [Источники объектов](../research/world-runtime.md), [исполнение квестовых событий](../research/quest-runtime.md).

## Опыт 09. Покрытие по слоям кэша

`audit_cache_layers.py` повторяет статический аудит подземелий при последовательном добавлении Update, Sub, общих Puffer-бандлов и полного каталога Puffer. Используются исходный APK, сверенный дамп сборки и один профиль CDN. [Команда и результаты RU и Global](../research/cache-layers.md).
