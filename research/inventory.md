# Сумка Global на локальном сервере

## Профиль и выдача

Сервер принимает профиль через `--game-bag`. Он задаёт вместимость и каталог предметов, доступных для выдачи из серверного кода. Пример стенда с расходником из Global 1.799.0, ASTC 3715.

```json
{
  "slots": 60,
  "items": {
    "6000": {"max_stack": 9999, "bound": true, "restore_hp": 1000, "cooldown_id": 7, "cooldown_ms": 90000}
  }
}
```

ID 6000 и предел стака 9999 взяты из строки `CommonItem[6000]` английского кэша. Название и значок клиент читает из `CommonItem`, описание из `CommonItemTips[6000]`. Для прогона задана вместимость 60 и выдача привязанного предмета.

Для явного профиля укажите `restore_hp` или `restore_mp` вместе с `cooldown_id` и `cooldown_ms`. Для каталога выдачи достаточно `max_stack` и `bound`.

Вызов `GlobalGameServer.grant_item(account_id, role_id, 6000, 3)` проверяет владельца и каталог, дополняет совместимые стаки и размещает остаток в свободных слотах. Если весь набор не помещается, транзакция сохраняет прежнюю сумку. Слоты, количество и GUID хранятся в SQLite. При подтверждении новой сцены клиент получает вместимость и сохранённые слоты. После выдачи в активной сессии обновляются изменённые слоты.

В классическом PW 1.7.6 размещение тоже начинает со стака и сообщает клиенту индекс и результат. В классическом подборе остаток может вернуться на карту. Для лабораторной выдачи Global зафиксирована целая транзакция. Правило обычного подбора Mobile ещё открыто. [Размещение в классике](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item_list.cpp#L54) · [Результат выдачи](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L5828)

## Чтение параметров из данных Global

Для сохранённых таблиц передай оба аргумента `--game-bag bag.json` и
`--game-bag-data /path/to/ResData/EN/Table`. Сервер читает файлы при запуске.
Вместимость и привязка при лабораторной выдаче задаются профилем.

```json
{
  "slots": 60,
  "items": {
    "6000": {"bound": true},
    "6100": {"bound": true}
  }
}
```

| Источник | Параметры |
|---|---|
| `CommonItem_JD.txt` | `MaxStackSize` для каждого выбранного ID. Для расходников используются `MinLevelRequire` и `MaxLevelRequire`. |
| `UsableItem_JD.txt` | Для расходуемой записи `ScriptId=202` с `IsSkillUse=0` поле `UseParamA` выбирает ресурс. Значение 1 соответствует HP, 2 соответствует MP. `UseParamB` задаёт величину восстановления, `CoolDownId` — ID таймера. |
| `CoolDownTimeInfo_JD.txt` | `CDTime` в миллисекундах по ID перезарядки. |

Исполнитель проверяет допуск по уровню и текущий предел выбранного ресурса.
Расход, восстановление и таймер фиксируются одной транзакцией. При полном
ресурсе запрос оставляет значение ресурса, количество и таймер прежними. Выбранные
записи с другими эффектами загружаются с параметрами стака. Для запуска
также доступны явные испытательные профили из предыдущего раздела.

В Classic 1.7.6 `healing_potion::OnUse` и `mana_potion::OnUse` сверяют
исторический максимум уровня с требованием предмета, запускают отдельные
таймеры и восстанавливают выбранный ресурс через периодический фильтр.
Мгновенное восстановление Global 17990 указано в его сохранённых
таблицах и подсказках. [HP в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_potion.cpp#L18) · [MP в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_potion.cpp#L37)

Сверены размер и MD5 трёх файлов с `Update.info` кэша Global ASTC 3715.
Загрузчик прочитал 34 строки HP-расходников этой группы. Сервер, запущенный
обычной командой с таблицами, по игровому TCP изменил HP с 200 до 1200,
стак 6000 с двух до одной единицы и отправил таймер 7 на 90 000 мс.
На роли первого уровня запрос для 6001 сохранил количество и HP.
Допуск для 6001 начинается с 25-го уровня.

### Проверка эффекта в Global 17990

На копии LabChain второго уровня в Mesa (Android emulator-5596) запущен
сервер с `--game-bag-data` и той же папкой таблиц. До применения роль
имела 200/2000 HP и две Healing Pill. После штатного `Use` Global
показал 1200/2000 HP и одну таблетку с идущей перезарядкой. SQLite
подтвердила 1200 HP, один оставшийся предмет и активный таймер 7.
[Снимок состояния](screenshots/inventory/labchain-table-pill-evidence.json)

| Действие | Кадр |
|---|---|
| До применения, 200/2000 HP | [Игровые параметры](screenshots/inventory/labchain-table-pill-hud-before.png) |
| Две Healing Pill, описание 1000 HP и 90 секунд | [Подсказка и Use](screenshots/inventory/labchain-table-pill-before-use.png) |
| Одна таблетка и таймер после Use | [Обновление сумки](screenshots/inventory/labchain-table-pill-bag-after.png) |
| 1200/2000 HP после применения | [Игровые параметры](screenshots/inventory/labchain-table-pill-hud-after.png) |

### Проверка Mana Pill в Global 17990

На копии LabChain второго уровня в Mesa (emulator-5596) таблицы Global EN/JD
ASTC 3715 загрузили Mana Pill 6100. `UsableItem[6100]` задаёт
`ScriptId=202`, `UseParamA=2`, `UseParamB=625`, `ConsumeFlag=1` и
`CoolDownId=8`. `CoolDownTimeInfo[8].CDTime` составляет 90 000 мс.
У Healing Pill 6000 эффект использует HP и таймер 7 той же длительности.
Для обоих предметов `CommonItem` задаёт уровни 1–999 и стак 9999.

Штатный `Use` в 16:20:12 UTC 5 декабря поднял MP с 600/1000 до
1000/1000 при прежних 200/2000 HP. Количество Mana Pill снизилось с
трёх до двух, GUID 9 сохранился. В 16:20:59 UTC Healing Pill подняла
HP с 200/2000 до 1200/2000 при прежних 1000/1000 MP. Количество Healing
Pill снизилось с двух до одной, GUID 8 сохранился. В сумке отображались
оба таймера одновременно.

Таймер MP истёк в 16:21:42.674 UTC. Повторный `Use` при полной MP между
снимками SQLite в 16:21:56.565 и 16:22:07.850 UTC сохранил HP 1200/2000,
MP 1000/1000, одну Healing Pill, две Mana Pill и прежние сроки обоих
таймеров. TCP-регрессия дополнительно проверяет допуск по уровню,
восстановление с нулевой MP, откат при ошибке записи и повторный вход
после рестарта сервера. При повторном входе в Global после перезапуска
обоих процессов сцена подтвердилась в 16:33:29 UTC. HUD показал
1200/2000 HP и 1000/1000 MP, а в сумке сохранились одна Healing Pill
и две Mana Pill. SQLite подтвердила количество, GUID и привязку.
[Состояние при входе](screenshots/inventory/labchain-table-mana-reentry.json) · [Снимки SQLite и хэши таблиц](screenshots/inventory/labchain-table-mana-evidence.json) · [Тикет #104](https://github.com/CPiracy/PWMobile/issues/104)

| Действие | Кадр |
|---|---|
| Исходные 200/2000 HP и 600/1000 MP | [HUD до применения](screenshots/inventory/labchain-table-mana-hud-before.png) |
| Три Mana Pill, восстановление 625 MP и перезарядка 90 секунд | [Подсказка и Use](screenshots/inventory/labchain-table-mana-before-use.png) |
| 1000/1000 MP при прежних 200/2000 HP | [HUD после Mana Pill](screenshots/inventory/labchain-table-mana-hud-after.png) |
| Healing Pill при активном таймере Mana Pill | [Оба таймера](screenshots/inventory/labchain-table-mana-health-cooldowns.png) · [HUD после обоих предметов](screenshots/inventory/labchain-table-mana-hud-both.png) |
| Повторный Use при полной MP после истечения её таймера | [До нажатия](screenshots/inventory/labchain-table-mana-full-before.png) · [Две таблетки после нажатия](screenshots/inventory/labchain-table-mana-full-after.png) |
| Повторный вход после перезапуска | [HUD 1200 HP и 1000 MP](screenshots/inventory/labchain-table-mana-reentry-hud.png) · [Сохранённые стаки](screenshots/inventory/labchain-table-mana-reentry-bag.png) |

### Денежные предметы из таблиц Global

Профиль `--game-bag-data` читает обычные расходуемые строки `UsableItem` с `ScriptId=233`. `UseParamA` выбирает валюту, а `UseParamB` задаёт номинал одного предмета. Сопоставление проверено на строках с явными названиями валют в `CommonItem` и полях `GC_SYN_ATTR` 12432.

| `UseParamA` | Валюта | Поле `12432` | Пример предмета |
|---:|---|---:|---|
| 0 | Silver Coin | 10 | 802, 10 000 Silver Coins |
| 1 | Gold Coin | 11 | 511, 1 000 Gold Coins |
| 2 | Gold Ingot | 12 | 545, 1 Gold Ingot |
| 3 | Silver Ingot | 13 | 512, 98 Silver Ingots |
| 4 | Bound Gold Ingot | 51 | 549, 20 Gold Ingots (B) |

Обычная команда `10894` передаёт GUID и количество. Сервер сверяет допуск предмета и количество в стаке. Списание из Bag и зачисление в общий с торговлей кошелёк фиксируются одной SQLite-транзакцией. `10408` обновляет ячейку, `12432` публикует новый баланс. Для привязанной награды Activeness 802 исходные данные задают допуск с первого уровня, применение нескольких предметов и 10 000 серебра за единицу. [Награда Activeness](ui-acceptance.md#первая-награда-activeness)

В классическом PW 1.7.6 `ItemToMoney` проверяет слот, количество, допуск к продаже, цену и ёмкость кошелька. При отказе предмет остаётся в сумке. При успехе сервер уменьшает стак и отправляет клиенту дельту серебра или золота. В Global действие Use получает номинал из `UsableItem` и отправляет итоговый баланс отдельным сообщением. [Конвертация в классике](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L29288-L29354)

TCP-тесты проверяют пять валют, восстановление после входа, повтор запроса с исчерпанным GUID, отказ для неподдерживаемого `UseParamA`, переполнение баланса и откат при ошибке записи. [Тесты](../experiments/test_global_game.py) · [Награды #21](https://github.com/CPiracy/PWMobile/issues/21) · [Кошелёк #19](https://github.com/CPiracy/PWMobile/issues/19)

6 декабря 2026 года LabActivity открыл уже полученную награду 802 в Global AppGallery 17990 / ASTC 3715 на Windows SwiftShader. До применения в Bag был один привязанный предмет с GUID 4 и сохранённый баланс 150. Штатная кнопка **Use** отправила расход одной единицы. В открытой сумке баланс стал 10 150, слот очистился. SQLite после остановки процесса подтвердила 10 150 и пустую Bag. Повторный вход и повторы команды покрыты игровым TCP-тестом. [До применения](screenshots/activeness/wallet-before-use.png) · [После применения](screenshots/activeness/wallet-after-use.png) · [Приёмка #164](https://github.com/CPiracy/PWMobile/issues/164)

### Постоянные облики маунтов

6 декабря 2026 года LabActivity применил Gale: Yellow в Global AppGallery 17990 / ASTC 3715 на Windows SwiftShader. Кнопка Use отправила 10894 для GUID 5. Сервер очистил слот и отправил 13062 с FashionBase 91, Deadline −1 и открытым цветом 7. SQLite подтвердила пустую сумку и владение цветом. Вкладка Mount открылась, но список не появился, поэтому видимость Gale в коллекции остаётся открытой. [Кнопка Use](screenshots/inventory/labactivity-gale-use.png) · [Вкладка Mount](screenshots/inventory/labactivity-gale-mount.png) · [Приёмка #167](https://github.com/CPiracy/PWMobile/issues/167)

`VIS_FashionWindow.RebuildShowItemDicAll` (0x382D7D4–0x382D8BC) строит список из локального FashionBase при найденном FashionData и `IsShow=1`. В APK есть 41 отображаемая запись Mount, включая Gale 311 для обоих полов Blademaster. `CreatItemList` (0x3816258–0x3816270) проверяет владение при включённом фильтре Purchased only. Следующий контроль — пустой поиск и выключенный фильтр после полного входа. На этом пути нет отдельного запроса списка. Если каталог доступен, проверить принятие 10431 при повторном входе и отображение Yellow.

У `ScriptId=221` для этих предметов `UseParamA` ссылается на `FashionBase`, а `UseParamB` задаёт индекс текстуры. В совпадающем оригинальном APK все профессии и варианты пола из `FashionBase[91]` ведут к `FashionData[311]` Gale с `FashionPart=7` (Mount) и `IndexID=14`. `FashionColorTexture[311]` задаёт индексы 0, 1 и 2 для цветов 22, 7 и 1. `MountBase[14]` и `CharMount[10]` описывают поездку и модель `Qc_ma_01`. [Подготовка профиля](../experiments/README.md#постоянные-облики-маунтов)

| Предмет | `UseParamA` | `UseParamB` | `UseParamC` | `UseParamD` | Результат в прототипе |
|---|---:|---:|---:|---:|---|
| 20138 Gale: Yellow | 91 | 1 | −1 | 0 | Постоянное владение цветом 7 |
| 20140 Gale: Plain | 91 | 2 | −1 | 0 | Постоянное владение цветом 1 |
| 20136 Gale: Amber | 91 | 0 | −1 | 1 | Предмет остаётся в сумке |
| 20137 Lightning: 7D | 91 | 1 | 10080 | 0 | Предмет остаётся в сумке |

Штатный `CG_USE_ITEM` 10894 передаёт тип контейнера 0, GUID и количество 1 через поля 1–3. У этих четырёх предметов `CommonItem` задаёт `BindType=1`. Сервер применяет обычные условия предмета и записывает владение на роль вместе со списанием. `10408` обновляет сумку, `GC_FASHION_ADD` 13062 сообщает о новом облике. При входе `GC_FASHION_SYNC` 10431 восстанавливает коллекцию из SQLite.

| Сообщение | Поля |
|---|---|
| `GC_FASHION_ADD` 13062, `0x4343EAC` | 1 вложенный `_FASHION`, 3 необязательный bool `HideRed` |
| `GC_FASHION_SYNC` 10431, `0x4341B18` | 1 повторяемый `_FASHION`, 2 повторяемый int32 `CurFashionId`, 3 повторяемый bool `ShowFashion` |
| `_FASHION`, `0x4340268` | 1 int32 `FashionId`, 2 int32 `Deadline` (−1 для постоянного), 3 повторяемый bool `ColorCollect`, 4 int32 `CurColor` |
| `GC_MOUNTCOLLECTED_FLAG` 12336, `0x41788BC` | 1 int32 `AutoMountFlag`, 2 int32 `CurMountID`, 3 повторяемый int32 `MountCollectedFlag`, 4 повторяемый int32 `MountLeftTime` |
| `GC_MOUNT_DATA` 12299, `0x41796A8` | 1 int32 `ObjServerID`, 2 int32 `MountID`, 3 необязательный int32 `MountFashoinId`, 4 необязательный int32 `MountColorIndex` |

Повторяемые числовые поля отправляются отдельными varint. `FashionInfo.HandlePacket(GC_FASHION_ADD)` (`0x3B52424`) сохраняет облик под ID `FashionBase`. В `VIS_FashionWindow.UpdateRideColor` индекс текстуры передаётся в `GetColorIdbyIndex` (`0x3822F6C`) и используется для чтения `ColorCollect` (`0x38230D0`). В исходной строке пять позиций, две последние пустые. При первом получении сервер устанавливает признак только для выданной позиции. `GetColorCompose` (`0x3B58328`) даёт 100000007 для Yellow и 100000001 для Plain. Метод обработки 12336 (`0x4E1B7B4`) читает первые два поля для текущего состояния маунта. Сообщение 12299 обновляет едущий объект.

При входе с `--game-mount-skins` конфигурация `GC_SYNC_GAMECONFIG` 12035 включает bool `IsOpenFashion` в поле 801 (сериализатор `0x42BDD34–0x42BDD9C`). Обработчик `0x595A074` копирует флаг в конфигурацию клиента, а `FunctionButtonController.OnNewClickFashon` читает его в `0x310E8F8` перед открытием Skins.

Для первого применения TCP проверяет оба цвета, списание, повторный вход с изменённым каталогом выдачи и откат владения при ошибке записи сумки. Занятый `FashionBase` сохраняет текущий цвет и второй экземпляр предмета. У оригинального `ScriptId=221` флаг `UseParamD=1` встречается только у временного Amber 20135 и постоянного Amber 20136. Дополнительный эффект этого флага остаётся неизвестным. Для приёмки нужны кадр коллекции Yellow или Plain в разделе Skins → Mount и отдельное доказательство поведения Amber для квеста 916. [Тесты](../experiments/test_global_game.py) · [Цепочка #47](https://github.com/CPiracy/PWMobile/issues/47)

В классическом PW 1.7.6 применение яйца питомца проверяет класс и исторический уровень, пытается добавить питомца в ячейку коллекции и возвращает расход одной единицы после успеха. Модель Global хранит постоянный маунт как облик, параметры которого берутся из его собственных таблиц. [Применение предмета в классике](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_petegg.cpp#L34-L54)

## Сообщения сумки

| Сообщение | Поля |
|---|---|
| `GC_ITEMPACK_RESIZE` 11606 | 1 тип операции, 2 размер, 3 вид контейнера. `ItemPack.Type.TYPE_BACKPACK` равен 0. |
| `GC_UPDATEITEM` 10408 | 1 вид контейнера, 2 индекс слота с нуля, 3 вложенный `_ITEM`, 4 `packdirty`. Для немедленного обновления открытой сумки передаём 0. Во вложенном сообщении поля 1 ID, 2 GUID, 3 привязка, 4 количество. ID −1 очищает слот. |

Поля сверены в Global 17990 по сериализаторам `GC_ITEMPACK_RESIZE` (RVA `0x41804D0`), `GC_UPDATEITEM` (`0x417CEA4`) и `_ITEM` (`0x40E1B9C`). Обработчик `GC_UPDATEITEM_Handler.ReceivePacket` (`0x599C0C0`) выбирает контейнер и слот, затем `ItemTool.BuildFromProtoItem` (`0x4E23150`) читает данные предмета. Ветвь `0x599CD68` при `packdirty = 1` пропускает вызов `OnUpdateItem_BackPack`.

TCP-регрессия `test_bag_grants_fill_stacks_atomically_and_survive_restart` проверяет принадлежность роли, разрешённый ID, стаки 5 и 1 после двух выдач по 3, отказ при переполнении, сохранение GUID после перезапуска и очистку слотов при смене роли. Предел 5 и два слота заданы в тестовом профиле для проверки границы.

## Приёмка в APK

На копии LabCycle в Etherblade использован Global 17990 с ASTC 3715 на Windows Android Emulator. Сервер выдал три единицы предмета 6000 в один слот. В APK открылась подсказка Healing Pill с иконкой, описанием и признаком привязки. При первой повторной выдаче SQLite сохранила шесть единиц, а открытая сумка продолжала показывать три при `packdirty = 1`.

После перезапуска игрового сервера и APK та же роль показала шесть единиц в первом слоте. Сервер сохранил тот же GUID. С исправленным флагом очередная выдача сразу обновила открытый экран с шести до девяти единиц без нажатий и повторного открытия сумки.

| Проверка | До | После |
|---|---|---|
| Выдача и описание | ![Пустая сумка](screenshots/inventory/labcycle-bag-before.png) | ![Healing Pill с описанием и количеством три](screenshots/inventory/labcycle-healing-pill.png) |
| Слияние в открытой сумке | ![Старая цифра три после второй выдачи](screenshots/inventory/labcycle-stale-stack.png) | ![Исправленное обновление до девяти в одном слоте](screenshots/inventory/labcycle-live-stack.png) |
| Сохранение после перезапуска | [Запись стака в SQLite](screenshots/inventory/labcycle-bag-live.json) | ![Восстановленные шесть единиц](screenshots/inventory/labcycle-restored-stack.png) |

Все 84 автотеста прошли на этапе выдачи. После этого прогона оставались открытыми перенос и разделение стака, сортировка, выброс и подбор, склад и получение за штатное действие. [Тикет сумки](https://github.com/CPiracy/PWMobile/issues/2) · [Сквозной цикл](https://github.com/CPiracy/PWMobile/issues/47)

## Применение расходника

В английском кэше Global 17990 / ASTC 3715 для ID 6000 `UsableItem_JD` задаёт `ConsumeFlag=1`, `UseParamA=1`, `UseParamB=1000` и `CoolDownId=7`. Подсказка `CommonItemTips_JD[6000]` подтверждает мгновенное восстановление 1 000 HP. `CoolDownTimeInfo_JD[7]` задаёт 90 000 мс.

Сумка отправляет `CG_USE_ITEM` 10894. Поля 1–3 содержат контейнер, GUID стака и количество. Поле 4 относится к быстрому применению по ID. Прямое нажатие `Use` обслуживает один предмет из обычной сумки. Обновлённый слот уходит через `GC_UPDATEITEM` 10408, параметры роли через `GC_SYN_ATTR` 12432, а `GC_CDTIME_UPDATE` 10241 передаёт ID перезарядки в поле 1 и оставшееся время в миллисекундах в поле 2. Форматы полей сверены по сериализаторам Global 17990 (`0x417DC80`, `0x41A7040`).

После подтверждения сцены сервер сверяет роль, GUID и каталог. HP ограничен максимумом роли. Остаток слота, HP и время окончания перезарядки сохраняются одной транзакцией. Повторный вход получает сохранённый слот, HP и оставшееся время. В локальном профиле применение допускается при `0 < HP < MaxHP`. Поведение оригинала при полном HP, смерти, быстром применении и переходе между особыми режимами остаётся открытым.

В классическом PW 1.7.6 сначала сверяются контейнер, слот и ID. Для HP-зелья проверяются уровень и перезарядка, а отказ этой ветки отправляет сообщение об ошибке. Успешное применение запускает периодический фильтр восстановления, списывает использованное количество и сообщает клиенту индекс и результат. В Global профиль 6000 описывает мгновенный эффект. [Проверка предмета](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L8123) · [HP-зелье](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_potion.cpp#L18) · [Ответ о расходе](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player_imp.h#L4437)

TCP-регрессии проверяют отказ неверных запросов, восстановление HP, списание одного предмета, очистку последнего слота, перезарядку после перезапуска, ограничение максимальным HP и откат всех записей при ошибке сохранения HP.

На Windows Android Emulator с Global 17990 и готовым кэшем ASTC 3715 для копии LabCycle установлены 12 из 49 HP. В Etherblade кнопка `Use` уменьшила количество в первом слоте с девяти до восьми. Открытая сумка показала оставшиеся 88 секунд перезарядки, а после закрытия HUD показал 49 из 49 HP. SQLite подтвердила восемь единиц с прежним GUID 1, HP 49 и перезарядку ID 7. Число успешных запросов на тела файлов `ResData/` и `Map/` равно нулю. Повторный вход после применения проверен по TCP. Живой повторный вход с тем же остатком и применение предмета, полученного за штатное действие, остаются открытыми.

| Состояние | Кадр |
| --- | --- |
| До применения, в рюкзаке 9 таблеток, на сервере 12/49 HP. [Снимок записи](screenshots/inventory/healing-use-before.json) | ![Расходник до применения](screenshots/inventory/healing-use-before.png) |
| После применения, в рюкзаке 8 таблеток и виден таймер. [Снимок записи](screenshots/inventory/healing-use-after.json) | ![Сумка после применения](screenshots/inventory/healing-use-after.png) |
| После закрытия сумки HUD показывает 49/49 HP | ![Здоровье после применения](screenshots/inventory/healing-use-hud.png) |

## Сортировка обычной сумки

В захвате локального Global 17990 в Etherblade от 4 декабря 2026 года кнопка `Bag → All → Sort` отправила `CG_NEATEN_ITEMPACK` 10562. В кадре от 11:01:32 UTC поле 1 `PackType` равно 0, поле 2 `OpType` равно 1, поле 4 `AutoSellType` равно −1. Поле 3 `AutoUseItemType` отсутствует. Контрольная сумма кадра совпала, поля сверены по `KnapsackWindow.OnClickNeatenOK` (RVA `0x32BF8EC`) и сериализатору `CG_NEATEN_ITEMPACK` (`0x41C8020`). [Первое наблюдение кнопки](ui-acceptance.md#источники-обновлений-интерфейса)

Сервер принимает этот вариант запроса от активной роли владельца после подтверждения сцены. Запросы для других контейнеров, с автоматическими действиями, неизвестными полями или повреждёнными данными игнорируются. Стаки уплотняются с нулевого слота по возрастанию ID предмета, при равном ID сохраняется прежний порядок. Это правило серверного профиля. Порядок оригинального Global предстоит подтвердить.

В одной транзакции SQLite меняются индексы слотов. Каждый стак сохраняет GUID, привязку и количество. После фиксации изменённые ячейки передаются через `GC_UPDATEITEM` с `packdirty = 0`, освобождённые получают ID −1. Повтор для упорядоченной сумки пропускает запись и рассылку.

В классическом PW 1.7.6 сервер при обмене проверяет блокировку инвентаря и допустимость индексов, сообщает об отказе либо отправляет клиенту индексы переставленных слотов. [Проверки обмена](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4217-L4230) · [Ответ клиенту](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player_dispatcher.cpp#L1254-L1261)

TCP-регрессии проверяют отказ для чужой роли, запрос до подтверждения сцены, неподдерживаемые параметры, сохранение равных ID в прежнем порядке, обновление и очистку слотов, повтор, перезапуск и откат при ошибке записи.

### Проверка сортировки в APK

На копии LabChain в Etherblade использован Global 1.799.0 (17990) на Mesa llvmpipe. Перед нажатием Sort четыре стака занимали слоты 0, 2, 4 и 5. Открытая сумка сразу показала их в слотах 0–3. SQLite подтвердила последовательность ID 5000, 6000, 6000 и 36179 с GUID 7, 6, 8 и 9, количествами 2, 3, 1 и 1 и исходной привязкой.

Повторное нажатие записало в журнал пустой список изменённых слотов. После перезапуска игрового процесса и APK та же роль показала четыре стака в том же порядке. Снимки SQLite после первого нажатия, повтора и повторного входа совпали. Прошли все 95 автотестов.

| Проверка | Кадр |
|---|---|
| До Sort, четыре стака с пустыми ячейками между ними | ![Сумка до Sort](screenshots/inventory/labchain-sort-before.png) |
| Сразу после Sort, четыре стака подряд | ![Открытая сумка после Sort](screenshots/inventory/labchain-sort-after.png) |
| Та же роль после перезапуска и входа | ![Сумка после перезапуска и повторного входа](screenshots/inventory/labchain-sort-reentry.png) |

## Обычное оружие и повторный вход

При загрузке профиля с `--game-bag-data` сервер читает тип и требования из `CommonItem_JD.txt`. Для `ClassID=1` и `SubClassID=1` клиентский `Item.GetEquipOrderIndex` возвращает `Order_WEAPON`, которому соответствует `EquipPackSlot.Slot_WEAPON=0`. Этот маршрут поддерживает обычное оружие по одной единице в стаке с `BindType` 0 или 1. Каталог проверяет уровень и профессию. Для предметов с дополнительными требованиями к полу, культивации или сезону, правилом уникальности и привязкой при надевании нужны отдельные прогоны.

`CommonItem[96568]` для River Journey задаёт уровень 1–999, профессию 9 (Blade Soul), предел стака 1 и `BindType=1`. В `EquipAttr[96568]` из таблиц APK указаны `VisualId=203` и `ValueLevel=200`. Данные внешности и боевые параметры разобраны ниже. [Покупка у Forger](ui-acceptance.md#статический-магазин-npc)

| Сообщение | Поля |
|---|---|
| `CG_EQUIP_ITEM` 11816 | 1 `equipguid` (uint64), 2 необязательный `emblemattrtrans` (bool). Для обычного надевания поле 2 равно 0 или отсутствует. |
| `CG_UNEQUIP_ITEM` 10657 | 1 `equipguid` (uint64). |
| `GC_UPDATEITEM` 10408 | Для Bag поле 1 равно 0, для EquipPack — 1. Поле 2 содержит индекс слота, поле 3 содержит `_ITEM`, поле 4 `packdirty=0`. При освобождении слота ID предмета равен −1. |

Поля подтверждены в Global 17990 по сериализаторам `0x417E6E4`, `0x417F024` и обработчику `GC_UPDATEITEM_Handler.ReceivePacket` по `0x599C0C0`. Кнопки вызывают `EquipTipsButton.OnClickEquipOK` и `OnClickUnEquipOK`. Для контейнера 1 обработчик вызывает `PlayerData.OnUpdateItem_EquipPack`.

После подтверждения сцены сервер проверяет принадлежность GUID роли и допускает надевание в пустой слот. Снятие возвращает оружие в первую свободную ячейку Bag. Перенос между двумя контейнерами сохраняет GUID, привязку и количество в одной транзакции SQLite. Затем сервер журналирует перенос, очищает исходный слот у клиента и заполняет целевой. При повторном входе оба контейнера восстанавливаются из одного снимка SQLite.

В Classic 1.7.6 `PlayerEquipItem` проверяет индексы, блокировки и соответствие предмета слоту. При отказе отправляется сообщение об ошибке. Успешный перенос завершает обновление слотов и отдельную рассылку изменений экипировки. В проверенном маршруте Global обе ячейки передаёт `GC_UPDATEITEM`. Для сообщений об отказе и замены уже надетого оружия в оригинальном Global нужны отдельные проверки. [Допуск в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4747-L4846) · [Обновление в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4878-L4936)

TCP-регрессия `test_equipment_transfer_survives_lost_reply_and_reconnect` прерывает первый ответ после сохранения. Новый процесс GS и новая сессия восстанавливают тот же GUID в EquipPack. Тест проверяет повтор запроса, снятие, неподходящую профессию, попытку переноса эмблемы, занятый слот, заполненную Bag и другой ID оружия с непривязанным GUID. В `test_equipment_transfer_rolls_back_on_destination_failure` SQLite отвергает запись целевого слота, а предмет остаётся в исходной ячейке.

### Проверка экипировки в Global 17990

Проверка использовала штатный Global AppGallery 17990 с ASTC 3715 на Windows Android Emulator, копию роли LabForger первого уровня в Tellus City и River Journey, ранее купленный у Forger. До действия Bag показывала одну единицу, слот оружия был пуст, а баланс составлял 50 серебра.

Кнопка `Equip` отправила 11816 с полями `1=2` и `2=0`. Стенд закрыл игровое соединение после фиксации переноса, перед первым `GC_UPDATEITEM`. Независимое чтение SQLite подтвердило единственный предмет с GUID 2, количеством 1 и прежней привязкой в EquipPack 1, слот 0.

При повторном входе в той же роли сервер отправил `GC_UPDATEITEM` с контейнером 1 и слотом 0. Вложенный предмет сохранил ID 96568, GUID 2, привязку и количество 1. SQLite подтвердила то же состояние. В APK Bag показывала `0/60`, а карточка оружейного слота показывала River Journey и метку `Equipped`.

Кнопка `Unequip` отправила 10657 с полем `1=2`. Первый `GC_UPDATEITEM` освободил слот 0 экипировки, второй вернул предмет в слот 0 Bag. В клиенте Bag показала `1/60` и пустой оружейный слот. На каждом этапе SQLite содержала ровно одну привязанную единицу с GUID 2 и 50 серебра. [Пакеты и снимки SQLite](screenshots/inventory/labforger-equipment-evidence.json)

| Проверка | Кадр |
|---|---|
| River Journey в Bag, доступно надевание | [До надевания](screenshots/inventory/labforger-equip-before.png) |
| Bag `0/60`, оружие в экипировке | [Вид после повторного входа](screenshots/inventory/labforger-equip-avatar.png) |
| Карточка оружия с меткой Equipped и кнопкой Unequip | [Открытая карточка экипировки](screenshots/inventory/labforger-equip-reentry.png) |
| Bag `1/60`, оружейный слот пуст | [После снятия](screenshots/inventory/labforger-unequip-after.png) |

В этом прогоне аватар в окне Bag показан с пустыми руками при заполненном оружейном слоте. Замена занятого слота, остальные типы экипировки и сопоставление отказов с оригинальным Global требуют отдельных прогонов. [Экипировка #16](https://github.com/CPiracy/PWMobile/issues/16) · [Потеря ответа #55](https://github.com/CPiracy/PWMobile/issues/55)

### Модель экипированного оружия

Для выбранных записей обычного оружия `EquipAttr_JD.txt` связывает ID предмета с `VisualId`. Подготовьте файл из собственного APK Global и соответствующего дампа в каталоге, который передаётся через `--game-bag-data`. Для подготовки нужен UnityPy 1.25.2. Сервер читает два столбца `Id` и `VisualId` при запуске.

```bash
python experiments/prepare_global_equip_visuals.py \
    --apk /path/to/Global-AppGallery.apk \
    --dump /path/to/dump.cs \
    --output /path/to/item-tables/EquipAttr_JD.txt
```

Для AppGallery 17990 выгрузка дала `VisualId=203` у River Journey (`96568`) и `VisualId=201` у Moonglow (`96580`). `ItemVisual[203]` для Blade Soul содержит модель 789 для обеих записей пола. Клиент сам подбирает модель по переданному визуалу, профессии и полу.

| Точка обновления | Сообщение и поле |
|---|---|
| После надевания или снятия | `GC_BROADCAST_ATTR` 10716, поле 1 ID роли, поле 9 `WeaponVisualId`. |
| В списке ролей при входе | `GC_LOGIN_RET` 10003, повторяемое поле 13 `roleweaponvisuallist`. |
| При появлении роли в сцене | `GC_CREATE_PLAYER` 12507, поле 12 `WeaponVisualId`. |

`GC_BROADCAST_ATTR` находит роль по ID и через `Obj_MainPlayer.UpdateBroadcastAttr` вызывает `Obj_Player.ChangeWeaponVisual`. Сериализатор находится по `0x41AB08C`, применение поля 9 по `0x55B6EB0`, выбор модели по `0x54F1B7C`. Для пустого слота используется значение −2, ведущее к удалению модели оружия. GS отправляет изменение внешности после фиксации переноса и обновления двух слотов. При новом входе и переходе в сцену он читает визуал из сохранённого оружейного слота.

TCP-регрессия `test_weapon_visual_follows_equipment_and_reconnects` проверяет разные визуалы двух предметов, очистку при снятии и поля списка ролей и появления после перезапуска GS. Модель в живом APK проверена отдельным прогоном ниже. [Модель и характеристики #112](https://github.com/CPiracy/PWMobile/issues/112)

Отдельный TCP-прогон использовал таблицы AppGallery 17990 для River Journey на роли профессии 9 и Moonglow на роли профессии 10. Пакеты надевания, повторного входа и появления в сцене передали 203 и 201 соответственно. При снятии для обоих предметов поле 9 вернулось к −2. SQLite зафиксировала перенос каждого GUID в экипировку и обратно в Bag.

### Проверка модели в Global 17990

В штатном Global AppGallery 17990 на Windows Android Emulator один вход LabForger первого уровня использовал River Journey, ранее купленный у Forger в Tellus City. `ItemVisual[203]` выбирает модель 789 для Blade Soul. В `AvatarModel` модель 789 ссылается на `Dajian_020`.

Кнопка `Equip` перенесла GUID 2 из Bag в EquipPack 1, слот 0. Сервер отправил `GC_BROADCAST_ATTR` с полем 9 равным 203. Меч появился в открытой Bag и у персонажа в мире. В той же сессии `Unequip` вернул GUID 2 в слот 0 Bag и отправил значение −2. Меч исчез из открытого предпросмотра и из сцены. SQLite показала по одной привязанной единице до надевания, в слоте и после снятия. [Пакеты и снимки SQLite](screenshots/inventory/labforger-weapon-visual-live.json)

| Состояние | Bag | Tellus City |
|---|---|---|
| До надевания | [Аватар и предмет в сумке](screenshots/inventory/labforger-weapon-visual-bag-before.png) | [LabForger с пустыми руками](screenshots/inventory/labforger-weapon-visual-world-before.png) |
| После Equip | [Меч в открытом предпросмотре](screenshots/inventory/labforger-weapon-visual-bag-equipped.png) | [Меч у персонажа](screenshots/inventory/labforger-weapon-visual-world-equipped.png) |
| После Unequip | [Пустые руки и предмет в Bag](screenshots/inventory/labforger-weapon-visual-bag-unequipped.png) | [Персонаж после снятия](screenshots/inventory/labforger-weapon-visual-world-unequipped.png) |

### Боевые параметры оружия

`GC_UPDATEITEM` передаёт экземпляр во вложенном `_ITEM` (поле 3). В нём поля 21 `baseattrid` и 22 `baseattrval` содержат параллельные списки `int32`. `ItemTool.BuildFromProtoItem` по `0x4E23150` переносит их в `Item.BaseAttr`, откуда их читает карточка предмета. Поиск имени `GC_SYNC_EQUIP_DATA` в реестре `MessageID` Global 17990 дал ноль совпадений. Для слота подтверждён `GC_UPDATEITEM`, а `GC_SYN_ATTR` обслуживает свойства роли. В последнем поля 39 и 40 называются `PlayerRealPhysicalAtk` и `PlayerRealMagicalAtk`.

`Item.CalEquipAttrValue` по `0x4E0CB30` вычисляет границы, используемые экранами Recast и Recoin. `EquipAttr.ValueLevel` выбирает строку `EquipAttrValue`, а ID характеристики — индекс её числового массива. `EquipRandRule` по цвету и индексу даёт ключ для `EquipRandWeightShow`. Нижняя и верхняя границы вычисляются из значения, соответствующего процента этого диапазона и коэффициента `EquipComponentCoef` для подкласса и третьего класса. Нативный код отбрасывает дробную часть результата.

У River Journey строка 200 содержит 168 значений. Для индексов 11 и 12 значение равно 22, по цвету 2 выбирается правило весов 9 с границами 80–100%, а коэффициент для подкласса 1 равен 100%. Оба индекса дают диапазон 17–22. Для воспроизведения боевых свойств ещё требуется источник набора и значений базовых характеристик купленного экземпляра и правило их участия в итоговых параметрах персонажа.

В Classic 1.7.6 `RefreshEquipment` снимает и активирует модификаторы надетых вещей. `CalcEquipmentInfo` отдельно собирает данные экипировки для рассылки. [Пересчёт и данные экипировки Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L5025-L5151)

## Knapsack и Depot

### Подготовленный Knapsack после входа

На отдельной копии после перезапуска сервера и APK Global 17990 роль LabPotion
сохранила обычную Bag 3/60 и открыла Knapsack 1/40
с подготовленным привязанным Lv.1 Crimson Stone ×1. Сервер включил Knapsack через
`12035/1946`, отправил `11606` с ёмкостями 60 и 40 и `10408/packtype=0`
для предмета 5000 с GUID 7 на абсолютном индексе 60. SQLite хранит его в
отдельном отсеке. Три обычных стака и их GUID сохранились. Снимок создан из
подготовленной копии базы. Живая проверка размещения наград, сортировки
двух отсеков и переноса между Knapsack и Depot остаётся открытой.
[Обычная Bag](screenshots/inventory/labpotion-bag-reentry.png) ·
Следующий прогон подтвердил штатный подбор второго Crimson Stone с увеличением старого стака и тем же GUID. [Подбор](inventory-ground-items.md#подбор-в-knapsack)

[Knapsack](screenshots/inventory/labpotion-knapsack-crimson.png) ·
[Подсказка](screenshots/inventory/labpotion-knapsack-crimson-tip.png)

В живом Global 17990 на LabCycle открывается отдельный раздел Knapsack. У этой роли видно 40 ячеек. В справке перечислены камни, элестоуны, материалы зачарования и гравировки, материалы глифов и связанные предметы преобразования. Подходящий предмет при получении сначала размещается в Knapsack при наличии места. Справка запрещает ручной перенос между Bag и Knapsack и разрешает перенос между Knapsack и Depot.

| Сценарий | Наблюдение | Кадр |
|---|---|---|
| Открытие Knapsack | Отдельный раздел с показателем `0/40`. | ![Пустой Knapsack](screenshots/inventory/labcycle-knapsack.png) |
| Проверка правил | Штатная справка описывает автоматически принимаемые материалы и связь с Depot. | ![Справка Knapsack](screenshots/inventory/labcycle-knapsack-help.png) |
| Нажатие Deposit на стенде | Пустой Knapsack остался открыт. Перенос предмета в Depot в этом прогоне не состоялся. | ![Окно после нажатия Deposit](screenshots/inventory/labcycle-knapsack-deposit.png) |

В исходном APK `KitBagItem` варианта JD содержит 807 ID. Все 807 найдены в английской `CommonItem` из ASTC 3715. Допущенные пары `ClassID/SubClassID` имеют размеры `2/4` — 270, `2/5` — 205, `2/11` — 40, `2/13` — 58, `2/33` — 230 и `9/12` — 4. Lv.1 Crimson Stone `5000` есть в списке. Healing Pill `6000` и все 205 записей Sack класса `1/7` отсутствуют. Для сверки экспорта использованы `inspect_apk_content.py`, семейство `KitBagItem` и строки `CommonItem_JD.txt`. [Получение каталога APK](apk-content-inventory.md#воспроизведение)

`ItemPack.Type` задаёт Bag как 0, Depot как 3 и Knapsack как 9. Действия `CG_PUT_ITEM_STORAGEPACK` 10404 и `CG_TAKE_ITEM_STORAGEPACK` 12535 передают GUID предмета без параметра роли-получателя. Лимит доступа к переносному складу читается в `GC_MOVABLE_STORAGEPACK_INFO` 12565. В нём `OverDurTime` и признак добавления времени при использовании предмета. Записи активации `35009–35011` имеют имя `(Abandoned)` и `ScriptId = -1` в проверенном Global. Доступность из этих предметов в игре требует самостоятельной проверки.

В классическом PW 1.7.6 персональный переносной и общий склады хранятся отдельно. Сервер проверяет тип предмета, индексы ячеек и доступ при обмене между складом и рюкзаком. Условия общего склада в Global нужно подтвердить на двух ролях одного аккаунта и на отдельном аккаунте. [Переносной склад](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4110) · [Общий склад](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4169) · [Обмен слотов](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4323)

### Быстрый Deposit в Global 17990

На копии LabForger первого уровня в Tellus City использован Windows `emulator-5582`, Global AppGallery 17990 и ASTC 3715. Стенд передал временный срок переносного склада через `GC_MOVABLE_STORAGEPACK_INFO` 12565. В обычной Bag открылись два стака, включая четыре Healing Pill с GUID 3 и привязкой. Таблица `CommonItem[6000]` разрешает хранение (`IsCanStorage=1`).

Нажатие `Bag → Deposit` в 17:28:14 UTC отправило `CG_REQ_QUICK_STORAGEITEM` 11541 с пустым телом. Это соответствует `KnapsackWindow.OnClickQuickStorage` (`0x32C1548`) и сериализатору `0x4D63D68`. Справка `StrDictionary[46833]` связывает действие с включёнными категориями автопереноса и доступом к Depot. На стенде число занятых ячеек осталось `2/60`, в подсказке Healing Pill отображались `Use`, `Quick-Equip` и `Sell`. [Bag после Deposit](screenshots/inventory/labforger-quick-deposit.png) · [Подсказка Healing Pill](screenshots/inventory/labforger-quick-deposit-item.png)

### Вход в ручной Depot через Bank Clerk

`SceneNpc[710]` размещает Bank Clerk (`NpcAttr[3419]`) в Archosaur City, `SceneClass[6]`. Шаблон задаёт уровень 10, фракцию 1 и радиус диалога 2. Позиция NPC `(188.430, 300.040, 182.040)` совпала с поверхностью `Zc_Zulongcheng.poles`. Соседняя точка входа для лабораторной роли `(186.930, 300.010, 182.040)` также стоит на поверхности, в 1,50 единицы от NPC.

В `NpcDialog[381]` у NPC есть `Open the Depot` (`DIALOGID_STORAGEPACK_OPEN`). `OptionLogic.OnStoragePackOpen` (`0x4394A3C`) выставляет `ShowStoragePack` и открывает окно. `KnapsackWindow.Click_Item_BelongStoragePack` (`0x32BEC1C`) и `WareHouseWindow.OnClickStoragePackItem` (`0x32E8350`) формируют ручные запросы 10404 и 12535. `Item.CanStorage` (`0x4E06F20`) читает `CommonItem.IsCanStorage`. Сериализаторы `0x4181890` и `0x4182194` пишут только varint с тегом 1 и GUID стака.

Для приёмки нужно выбрать `Speak → Open the Depot`, нажать допустимый стак в Bag, затем выбрать его в Depot. В захвате сверить оба GUID, обновления контейнеров 0 и 3, количество, привязку и состояние после входа. При заполненном принимающем контейнере проверить ответ и сохранность исходного стака. В Classic 1.7.6 запросы этих направлений передают исходный слот, целевой слот и количество. Сервер проверяет доступ и ограничения склада и отвечает фактически перенесённым количеством. [Обмен в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4371-L4433)

#### Личный Depot на стенде

В Global 17990 на `emulator-5582` (SwiftShader) проверен личный Depot у Bank
Clerk (3419, Archosaur City, сцена 6). Тестовая роль прибыла диагностическим
переносом. `Speak` открыл меню из двух пунктов. `Farewell!` закрыл диалог,
а в следующем открытии `Open the Depot` показал пустое хранилище ёмкостью
25 ячеек. [Диалог](screenshots/inventory/labforger-bank-clerk-dialog.png) ·
[После Farewell](screenshots/inventory/labforger-bank-clerk-farewell.png)

Нажатие на Healing Pill в Bag перенесло весь стак из четырёх предметов в
Depot. Нажатие на этот стак в Depot вернуло его в Bag. Два события
`game_depot_transfer` зафиксировали противоположные направления и один
GUID 5. SQLite подтвердила количество четыре, признак привязки и ровно
один стак в каждом состоянии. Показ и перенос выполнены в одном подключении.
Автотест покрывает перезапуск, повтор команды и полный принимающий контейнер.
[Перенос](screenshots/inventory/labforger-depot-deposited.png) ·
[Возврат](screenshots/inventory/labforger-depot-withdrawn.png)

Стенд принимает ручные 10404 и 12535 в радиусе `NpcAttr.DialogRadius`
размещённого NPC с функцией Depot. `NpcAttr.DialogID` ссылается на
`NpcDialog[381]`, где задана первая кнопка обычного склада. Нативный
`OptionLogic..cctor` регистрирует ключ 381 по `0x43A0C28` с делегатом
`OnStoragePackOpen` (`0x4394A3C`). У NPC с другой записью диалога
совпадающая локализованная подпись доступ к складу не даёт.

Допуск предмета берётся из `CommonItem.IsCanStorage`. Сервер переносит весь
стак между Bag и личным Depot в одной транзакции. При переносе два `GC_UPDATEITEM`
(10408) очищают исходный слот и заполняют целевой. После входа сервер
отправляет ёмкость Depot через `GC_ITEMPACK_RESIZE` (11606) с `packtype=3`
и его сохранённые слоты. `ItemPack.SIZE_STORAGEPACK` задаёт 25 ячеек,
`MAXSIZE_STORAGEPACK` — 500. [Запуск](../experiments/README.md#личный-depot-через-bank-clerk)

Модульные тесты проверяют нехватку места в обоих направлениях, недопустимый
предмет, GUID другой роли и откат при сбое записи. TCP-тест проверяет
10404 и 12535 для привязанного Healing Pill ×4, отказ вне радиуса и у NPC
без функции Depot, повторный кадр и состояние после перезапуска. Стак можно
вернуть у другого NPC с функцией Depot в другой сцене стенда. Сохраняются
GUID, привязка и количество стака.

Для живого прогона откройте `Speak → Farewell!` и повторно `Speak → Open the Depot`.
Перенесите Healing Pill ×4, выйдите с предметом в Depot, войдите и верните
стак через окно Bank Clerk. Зафиксируйте кадры каждого состояния, оба запроса
и парные обновления паков. Затем повторите выдачу с Bag, заполненным другими
предметами. После отхода от Bank Clerk проверьте, как закрывается окно и
проходит ли запрос до закрытия.

#### Ручное помещение из Knapsack

`CommonItem[5000]` разрешает хранить Lv.1 Crimson Stone (`IsCanStorage=1`) и задаёт привязку и предел стака 999. Предмет также включён в `KitBagItem` JD. `Item.CanStorage` (`0x4E06F20`) проверяет признак хранения независимо от уровня применения предмета.

После `Speak → Open the Depot` у Bank Clerk выберите вкладку Knapsack и вернитесь к Depot. `KnapsackController.OnTabChange` (`0x32B75F0`, `0x32B7778–0x32B77B8`) сопоставляет вкладки `Knapsack_kitbag` и `Warehouse`, запоминает Knapsack и открывает склад с материалами в левой панели. В этом режиме `UpdateData_BackPackByFilter` (`0x32BE5B0`) назначает нажатию `Click_Item_BelongStoragePack` (`0x32BEC1C`, токен `0x0600C4A0`). Личная ветка проверяет допустимость предмета и отправляет `10404` с одним `uint64` GUID в поле 1 (`0x4181890`). [Вход через Bank Clerk](#вход-в-ручной-depot-через-bank-clerk)

Сервер очищает только исходную позицию сообщением `10408` с контейнером 0, индексом `размер Bag + слот Knapsack`, ID предмета −1 и `packdirty=0`. Второй `10408` с контейнером 3 ставит тот же стак в Depot. Тип 9 передаёт ёмкость Knapsack в `11606`. Для `10408` нативный `GetItemPack` (`0x3C3F4DC`) не возвращает отдельный пак типа 9. `10409` относится к `GC_GTEAM_SYNC_PRO_ORIENTATION`.

`GetBackPackIdxAndSize` (`0x4E2088C–0x4E208C4`) выделяет хвост Bag для Knapsack. Обработчик `10408` получает существующий объект по абсолютному индексу (`0x599C39C`) и передаёт его в `BuildFromProtoItem` (`0x599C434`). `set_DataID` (`0x4E09FA4`) меняет поле объекта, а `IsValid` (`0x4DFE514`) исключает отрицательный ID из списка отображаемых предметов. Физические позиции соседних стаков сохраняются.

TCP-тест проверяет перенос средних стаков из Bag и Knapsack, неизменные позиции и GUID соседей, отказ вне радиуса и сохранение обоих отсеков при полном Depot и повторном запросе. Перезапуск восстанавливает те же позиции, GUID, привязку и количество. Ошибка вставки отменяет списание. Если подготовленная база уже содержит этот GUID в двух отсеках, проверка отклоняет перенос до записи, а подключение остаётся открытым. В Classic 1.7.6 ручной перенос тоже проверяет доступ и доступность позиции назначения. Его запрос задаёт слоты и количество, а ответ сообщает фактически перенесённое количество. [Обмен в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4371-L4433)

Критерий для Crimson Stone (5000) в [#95](https://github.com/CPiracy/PWMobile/issues/95)
требует подтвердить, куда идёт выдача 12535 при наличии места в Knapsack,
при полном Knapsack и при полном Bag. Текущий перенос использует Bag 0 и
личный Depot 3. Автоукладка и перенос пакета Knapsack 9 остаются отдельным
сценарием. Общий склад проверяется по [#48](https://github.com/CPiracy/PWMobile/issues/48).

## Sack и состояние KitPack

Предметы Sack относятся к экипировке класса `1/7`. Все 205 записей имеют минимальный уровень от 109. Значения из `CommonItem` определяют отдельные маршруты хранения и кандидатов на продажу.

| ID и предмет | Минимальный уровень | Depot `IsCanStorage` | Лавка `StallItemID` | Аукцион `AuctionItemID` |
|---|---:|---:|---:|---:|
| `36179` Sack A | 109 | 1 | −1 | −1 |
| `36202` Sack K | 109 | 1 | 36202 | −1 |
| `36224` Sack U | 109 | 1 | 36224 | 36224 |

Для этих трёх строк `MaxStackSize = 1`, `BindType = 2` и `CanThrow = 0`. Ссылка на лот указывает на маршрут, который есть в данных. Разрешение на сделку нужно проверить в APK для конкретного состояния предмета.

`GC_SYNC_KIT_PACK` 11555 отправляет клиенту список `_ITEM`, число доступных ячеек и их разблокировку. Нативный обработчик (`0x5976BA8`, `BuildFromPacket` по `0x418A5DC`) берёт `PlayerData.PlayerKitPack`. `UpdateJinNang` (`0x36764D8`) использует этот набор и сопоставляет экипировку по GUID. Запросы `CG_PUT_CONVO` 11498 и `CG_TAKE_CONVO` 11788 несут GUID и количество помещаемого предмета. `CG_START_KIT_PACK` 11690, `CG_STOP_KIT_PACK` 12699 и частичное обновление 12698 подтверждают отдельный цикл. Условие открытия KitPack по `0x418AB6C` проверяет флаг и уровень из `UnlockNewFunction[224]`. В сообщениях синхронизации ячейки передаются на уровне персонажа. Переходит ли связанное содержимое при перемещении Sack, клиентский контракт сам по себе не устанавливает.

`QianKunDaiFormula` и `CG_QIANKUNDAI_MAKE` 12760 описывают работу с рецептами и группами материалов. Включение предмета в эту таблицу не даёт ему места в `KitBagItem`.

На отдельной копии LabCycle первого уровня сервер выдал Sack A, Sack U и три Crimson Stone. Штатная Bag отобразила оба Sack в соседних слотах, по одному предмету. Этот прогон подтверждает отображение Sack как предметов в Bag. Размещение в KitPack, автоматический выбор Knapsack, экипировка и смена владельца требуют отдельных игровых прогонов.

| Сценарий | Наблюдение | Кадр |
|---|---|---|
| Sack в Bag | Открыта Bag с четырьмя занятыми слотами. Sack A и Sack U видны в слотах 1 и 2 с нулевой нумерацией. [Состояние на сервере](screenshots/inventory/labcycle-container-fixture.json) | ![Два Sack в Bag](screenshots/inventory/labcycle-sacks-in-bag.png) |
| Та же роль в Knapsack | После смены вкладки отображается `0/40`. Выдача стенда помещала контрольные предметы в Bag. | ![Отдельный Knapsack у той же роли](screenshots/inventory/labcycle-sacks-knapsack.png) |
| Sack A | В подсказке видны категория Sack, требование `Lv.109` и признак `Untradable`. | ![Sack A недоступен для торговли](screenshots/inventory/labcycle-sack-a.png) |
| Sack U | В подсказке видны `Lv.109`, `Tradable` и кнопка `Post Item`. | ![Sack U с кнопкой выставления](screenshots/inventory/labcycle-sack-u.png) |

Нажатие Post Item закрыло подсказку на стенде. Лот и переход владения не подтверждены. В нативном `EquipTipsButton.OnClickStall` по `0x367CCC8` есть проверка `Item.IsCanInStall`. При фактическом выставлении `CG_STALL_SELL` передаёт GUID предмета, тип, цену и количество. В исходной записи слота Sack U после нажатия сохранились GUID и количество.

## Проверки вложения и передачи

Для Knapsack ограничение подтверждено таблицей `KitBagItem` Global 17990 и справкой APK о ручном переносе из Bag. Все 205 Sack отсутствуют в списке допустимых предметов Knapsack. У экипированного Sack допуск второго Sack в KitPack требуется сверить на оригинальном Global после разблокировки. Вложенность входит в объём реализации только при подтверждённой поддержке оригиналом. [Knapsack #95](https://github.com/CPiracy/PWMobile/issues/95) · [Sack и KitPack #96](https://github.com/CPiracy/PWMobile/issues/96)

| Маршрут | Критерий |
|---|---|
| Получение и Knapsack | С одним ID из `KitBagItem` и одним контрольным предметом проверить выбор отсека, поведение при полном Knapsack и полном Bag, отказ ручного переноса Bag → Knapsack и состояние после входа. При попытке ручного переноса Sack проверить ожидаемый отказ и состояние слотов в обоих отсеках. |
| Knapsack ↔ Depot | Перенести допустимый стак туда и обратно, включая полный принимающий отсек и частичное количество, если интерфейс его разрешает. Сверить GUID, количество, признак привязки и состояние после разрыва. Отдельно проверить права общего склада. |
| Ячейки Sack | Открыть KitPack экипированного Sack, поместить подтверждённый тип предмета, снять и заменить Sack. На оригинальном Global с разблокированным KitPack проверить попытку поместить второй Sack в эту ячейку. После допуска или отказа сверить обе записи и связанные ячейки, повторить после входа. |
| Передача Sack | На допустимых маршрутах сравнить пустой Sack, Sack со связанными ячейками и привязанный Sack. Проверить состояния отправителя и получателя после согласованной сделки, отмены и повторного входа. Если поддерживается вложение контейнера в контейнер, отдельно проверить отказ помещения в самого себя и образования цикла. |

Обычный склад и общий склад отслеживаются в [#48](https://github.com/CPiracy/PWMobile/issues/48), прямой обмен в [#57](https://github.com/CPiracy/PWMobile/issues/57), лавка и аукцион в [#18](https://github.com/CPiracy/PWMobile/issues/18), почта в [#20](https://github.com/CPiracy/PWMobile/issues/20). В классическом PW 1.7.6 торговля завершается отдельным переходом и сверкой результата у участников. [Завершение сделки в классике](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/playertrade.cpp#L434)
