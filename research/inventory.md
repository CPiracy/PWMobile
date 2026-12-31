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
| До применения, 200/2000 HP | [Игровые параметры](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-pill-hud-before.png) |
| Две Healing Pill, описание 1000 HP и 90 секунд | [Подсказка и Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-pill-before-use.png) |
| Одна таблетка и таймер после Use | [Обновление сумки](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-pill-bag-after.png) |
| 1200/2000 HP после применения | [Игровые параметры](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-pill-hud-after.png) |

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
| Исходные 200/2000 HP и 600/1000 MP | [HUD до применения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-hud-before.png) |
| Три Mana Pill, восстановление 625 MP и перезарядка 90 секунд | [Подсказка и Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-before-use.png) |
| 1000/1000 MP при прежних 200/2000 HP | [HUD после Mana Pill](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-hud-after.png) |
| Healing Pill при активном таймере Mana Pill | [Оба таймера](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-health-cooldowns.png) · [HUD после обоих предметов](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-hud-both.png) |
| Повторный Use при полной MP после истечения её таймера | [До нажатия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-full-before.png) · [Две таблетки после нажатия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-full-after.png) |
| Повторный вход после перезапуска | [HUD 1200 HP и 1000 MP](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-reentry-hud.png) · [Сохранённые стаки](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-table-mana-reentry-bag.png) |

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

TCP-тесты проверяют пять валют, восстановление после входа, повтор запроса с исчерпанным GUID, отказ для неподдерживаемого `UseParamA`, переполнение баланса и откат при ошибке записи. [Тесты](../prototype/tests/game/test_global_game.py) · [Награды #21](https://github.com/CPiracy/PWMobile/issues/21) · [Кошелёк #19](https://github.com/CPiracy/PWMobile/issues/19)

6 декабря 2026 года LabActivity открыл уже полученную награду 802 в Global AppGallery 17990 / ASTC 3715 на Windows SwiftShader. До применения в Bag был один привязанный предмет с GUID 4 и сохранённый баланс 150. Штатная кнопка **Use** отправила расход одной единицы. В открытой сумке баланс стал 10 150, слот очистился. SQLite после остановки процесса подтвердила 10 150 и пустую Bag. Повторный вход и повторы команды покрыты игровым TCP-тестом. [До применения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/activeness/wallet-before-use.png) · [После применения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/activeness/wallet-after-use.png) · [Приёмка #164](https://github.com/CPiracy/PWMobile/issues/164)

#### Четыре денежных предмета и локальный тестовый ваучер

8 декабря 2026 года на `2ceab09` LabWalletProbe вошла в Tellus City `592/1` в Global AppGallery 17990 / ASTC 3715, EN, `emulator-5622`, Google SwiftShader. В новой SQLite четыре независимых предмета были выданы локальным сервером, а их остатки на экране равнялись нулю. [Начальное состояние](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/wallet-use-voucher/items-before.png)

| UTC | Use из Bag | Изменение в открытой Bag и `12432` |
|---|---|---|
| 13:46:13 | 511, GUID 1 | Gold Coin `0 → 1000`, поле 11 |
| 13:46:29 | 545, GUID 2 | Gold Ingot `0 → 1`, поле 12 |
| 13:46:46 | 512, GUID 3 | Silver Ingot `0 → 98`, поле 13 |
| 13:47:02 | 549, GUID 4 | Bound Gold Ingot `0 → 20`, поле 51 |

Клиент отправил четыре запроса `10894`. После каждого исчезал только использованный GUID, а прочие остатки сохранялись. Bag стала пустой. [Карточка 549](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/wallet-use-voucher/bound-item.png) · [После четырёх Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/wallet-use-voucher/after-uses.png)

Отдельное тестовое зачисление прошло в 13:47:18 UTC через `POST /characters/{id}/wallet/vouchers`. Собственный одноразовый HTTP-код дал 25 привязанных слитков. Открытая Bag показала `20 → 45` без нового входа, другие три остатка сохранились. Повтор владельца вернул ту же квитанцию `200`, вторая роль получила `404 voucher_not_available`. Сервер сохранил одну квитанцию и отправил одно обновление остатка. [Открытая Bag после зачисления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/wallet-use-voucher/after-voucher.png)

Сервер перезапущен с пустым каталогом ваучеров. Штатный вход восстановил четыре остатка, а запоздалый повтор вернул ту же квитанцию, сохранил SQLite побайтно и не отправил новое обновление кошелька. Сценарий подтверждает отображение тестового HTTP-начисления в APK. Для #19 остаются выбор и отмена тестового продукта в штатном Recharge, зачисление от его провайдера и повтор его уведомления. [После перезапуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/wallet-use-voucher/after-restart.png) · [Снимки и ответы](screenshots/inventory/wallet-use-voucher/observations.json) · [#19](https://github.com/CPiracy/PWMobile/issues/19)

#### Обмен монет в исходном Conquest

14 декабря 2026 года, Global 1.799.0.3718, US-098 Conquest, Guest уровня 44.
В Bag нажали плюс у Silver Coin и выбрали Gold Coin в Currency Exchange.
После ввода количества Confirm закрывает клавиатуру. Операцию проводит Exchange.

| Действие | Gold Coin | Silver Coin | Что видно |
|---|---:|---:|---|
| [Ввод одной монеты](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/preview.png) | 24 | 282724 | Предпросмотр 10 |
| [Exchange](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/credited.png) | 23 | 282734 | Get Silver Coins 10 |
| [Max](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/maximum.png) и [Cancel](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/cancelled.png) | 23 | 282734 | Предпросмотр 230, остатки прежние |
| [Первый повторный вход](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/first-return.png) | 23 | 283262 | Серебра на 528 больше |
| [Ввод трёх монет](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/three.png) | 23 | 283262 | Предпросмотр 30 |
| [Exchange](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/three-result.png) | 20 | 283292 | Get Silver Coins 30 |
| [Второй повторный вход](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/second-return.png) | 20 | 283917 | Серебра на 625 больше |

В обоих обменах зачислена полная сумма предпросмотра. Списанные Gold Coin
после перезапуска клиента не восстановились. До каждого открытия Bag
продолжался сюжет в Archosaur Outskirts. Источник дополнительных 528 и 625
не установлен. По этим кадрам нельзя подтвердить неизменность серебра
при входе или отсутствие комиссии для других сумм.

[Локальный тест](../prototype/tests/game/test_global_gold_ingot_exchange.py) проверяет
две пары начальных и конечных остатков на отдельных ролях при `rate=10`,
`fee=0`. После перезапуска сервера обе пары сохранились. На исходной роли
остатки слитков нулевые. Для Silver Ingot и Gold Ingot видны курсы 600
и 6000, фактическое списание слитков здесь не проверено. [#19](https://github.com/CPiracy/PWMobile/issues/19)

### Постоянные облики маунтов

6 декабря 2026 года LabActivity применил Gale: Yellow в Global AppGallery 17990 / ASTC 3715 на Windows SwiftShader. Кнопка Use отправила 10894 для GUID 5. Сервер очистил слот и отправил 13062 с FashionBase 91, Deadline −1 и открытым цветом 7. SQLite подтвердила пустую сумку и владение цветом. В первом прогоне вкладка Mount открылась с пустым списком. После перезапуска сервера с девятью позициями CurFashionId и ShowFashion обычный вход восстановил каталог. В Skins → Mount фильтр Purchased only оставил один Gale. Выбор показал облик Light Yellow, изображение маунта и кнопку Equip. [Коллекция после повторного входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labactivity-gale-yellow-owned.png). [Кнопка Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labactivity-gale-use.png) · [Вкладка Mount](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labactivity-gale-mount.png) · [Приёмка #167](https://github.com/CPiracy/PWMobile/issues/167)

`VIS_FashionWindow.RebuildShowItemDicAll` (0x382D7D4–0x382D8BC) строит список из локального FashionBase при найденном FashionData и `IsShow=1`. В APK есть 41 отображаемая запись Mount, включая Gale 311 для обоих полов Blademaster. `CreatItemList` (0x3816258–0x3816270) проверяет владение при включённом фильтре Purchased only. На этом пути нет отдельного запроса списка. При повторном входе проверены оба режима с пустым поиском. При выключенном Purchased only виден каталог, при включённом доступен только полученный Gale.

У `ScriptId=221` для этих предметов `UseParamA` ссылается на `FashionBase`, а `UseParamB` задаёт индекс текстуры. В совпадающем оригинальном APK все профессии и варианты пола из `FashionBase[91]` ведут к `FashionData[311]` Gale с `FashionPart=7` (Mount) и `IndexID=14`. `FashionColorTexture[311]` задаёт индексы 0, 1 и 2 для цветов 22, 7 и 1. `MountBase[14]` и `CharMount[10]` описывают поездку и модель `Qc_ma_01`. [Подготовка профиля](../experiments/README.md#постоянные-облики-маунтов)

| Предмет | `UseParamA` | `UseParamB` | `UseParamC` | `UseParamD` | Результат в прототипе |
|---|---:|---:|---:|---:|---|
| 20138 Gale: Yellow | 91 | 1 | −1 | 0 | Постоянное владение цветом 7 |
| 20140 Gale: Plain | 91 | 2 | −1 | 0 | Постоянное владение цветом 1 |
| 20136 Gale: Amber | 91 | 0 | −1 | 1 | Постоянное владение цветом 22 и выбор автоматического маунта |
| 20137 Lightning: 7D | 91 | 1 | 10080 | 0 | Предмет остаётся в сумке |

Штатный `CG_USE_ITEM` 10894 передаёт тип контейнера 0, GUID и количество 1 через поля 1–3. У этих четырёх предметов `CommonItem` задаёт `BindType=1`. Сервер применяет обычные условия предмета и записывает владение на роль вместе со списанием. `10408` обновляет сумку, `GC_FASHION_ADD` 13062 сообщает о новом облике. При входе `GC_FASHION_SYNC` 10431 восстанавливает коллекцию из SQLite.

| Сообщение | Поля |
|---|---|
| `GC_FASHION_ADD` 13062, `0x4343EAC` | 1 вложенный `_FASHION`, 3 необязательный bool `HideRed` |
| `GC_FASHION_SYNC` 10431, `0x4341B18` | 1 повторяемый `_FASHION`, 2 повторяемый int32 `CurFashionId`, 3 повторяемый bool `ShowFashion` |
| `_FASHION`, `0x4340268` | 1 int32 `FashionId`, 2 int32 `Deadline` (−1 для постоянного), 3 повторяемый bool `ColorCollect`, 4 int32 `CurColor` |

При включённом профиле обликов `10431` отправляется и для пустой коллекции. `FashionPart.Count=9`. Обработчик клиента копирует поля 2 и 3 по порядку без дополнения списков, а окно Skins читает некоторые позиции по индексу. Стенд передаёт девять `CurFashionId=-1` и девять `ShowFashion=false` как значения отсутствия выбранного облика из нативных методов `0x3B54130` и `0x3B541EC`. Эти значения описывают состояние стенда без экипированных обликов. Фактическое содержимое обоих полей у оригинального сервера в доступных захватах не установлено.
| `GC_MOUNTCOLLECTED_FLAG` 12336, `0x41788BC` | 1 int32 `AutoMountFlag`, 2 int32 `CurMountID`, 3 повторяемый int32 `MountCollectedFlag`, 4 повторяемый int32 `MountLeftTime` |
| `GC_MOUNT_DATA` 12299, `0x41796A8` | 1 int32 `ObjServerID`, 2 int32 `MountID`, 3 необязательный int32 `MountFashoinId`, 4 необязательный int32 `MountColorIndex` |

Повторяемые числовые поля отправляются отдельными varint. `FashionInfo.HandlePacket(GC_FASHION_ADD)` (`0x3B52424`) сохраняет облик под ID `FashionBase`. В `VIS_FashionWindow.UpdateRideColor` индекс текстуры передаётся в `GetColorIdbyIndex` (`0x3822F6C`) и используется для чтения `ColorCollect` (`0x38230D0`). В исходной строке пять позиций, две последние пустые. При первом получении сервер устанавливает признак только для выданной позиции. `GetColorCompose` (`0x3B58328`) даёт 100000007 для Yellow и 100000001 для Plain. Метод обработки 12336 (`0x4E1B7B4`) читает первые два поля для текущего состояния маунта. Сообщение 12299 обновляет едущий объект.

При входе с `--game-mount-skins` конфигурация `GC_SYNC_GAMECONFIG` 12035 включает bool `IsOpenFashion` в поле 801 (сериализатор `0x42BDD34–0x42BDD9C`). Обработчик `0x595A074` копирует флаг в конфигурацию клиента, а `FunctionButtonController.OnNewClickFashon` читает его в `0x310E8F8` перед открытием Skins.

Для первого применения TCP проверяет оба цвета, списание, повторный вход с изменённым каталогом выдачи и откат владения при ошибке записи сумки. Занятый `FashionBase` сохраняет текущий цвет и второй экземпляр предмета. У оригинального `ScriptId=221` флаг `UseParamD=1` встречается только у временного Amber 20135 и постоянного Amber 20136. Штатное применение постоянного Amber проверено в оригинальном Global. Для приёмки прототипа остаются кадр коллекции Yellow или Plain в Skins → Mount и воспроизведение результата Amber. [Тесты](../prototype/tests/game/test_global_game.py) · [Цепочка #47](https://github.com/CPiracy/PWMobile/issues/47)

В классическом PW 1.7.6 применение яйца питомца проверяет класс и исторический уровень, пытается добавить питомца в ячейку коллекции и возвращает расход одной единицы после успеха. Модель Global хранит постоянный маунт как облик, параметры которого берутся из его собственных таблиц. [Применение предмета в классике](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_petegg.cpp#L34-L54)

### Gale: Amber 20136 в исходном Global

На Conquest в штатном Global AppGallery 17990 / ASTC 3715 задание Horse Merchant (916) выдаёт постоянный Gale: Amber. На свежей роли закрыли Quick Use, выбрали предмет в Bag и один раз нажали Use. Исходный `10431` не содержал Gale, а `12336` передавал AutoMountFlag 0 и CurMountID −1. Экипировку и посадку отдельными кнопками не запускали.

| Переход | Ответ Global |
|---|---|
| Сдача 916 | `10408` добавил связанный предмет 20136 в Bag, pack 0, слот 5. |
| Одно ручное Use | После `10894` пришли `12299` (MountID 14, Fashion 91, ColorIndex −1) и `12336` (AutoMountFlag 14, CurMountID −1). |
| Коллекция и расход | `13062` передал FashionBase 91, Deadline −1, CurColor 100000022, первый флаг ColorCollect. Следующий `10408` очистил слот 5 через ID −1. |
| Charisma | `12366` передал CharmValue 14 и PVCharmValue 0. |
| Повторный вход на первой роли | `10431` восстановил облик и цвет, `12336` восстановил AutoMountFlag 14 при CurMountID −1, `12366` повторил 14 и 0. |

Подсказка предмета обещает +10 Charisma. Skins показывает разность CharmValue и PVCharmValue. Захват подтверждает общий счётчик 14 после применения и повторного входа. Для вычисления прироста нужен отдельный исходный замер Charisma. Временный Amber 20135 в этом прогоне не применяли.

[Предмет перед ручным Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-gale-amber/before-use.png) · [Сумка после ручного Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-gale-amber/after-use.png) · [Тикет #169](https://github.com/CPiracy/PWMobile/issues/169)

#### Серверная реализация постоянного облика и автоматического маунта

Профиль берёт `MountID` и базовое значение Charisma из `FashionData`, а вклад выбранного цвета из `FashionColorInfo`. Для Gale это `FashionData[311].IndexID=14`, `CharmValue=10` и `FashionColorInfo[22].CharmValue=4`. На пустой коллекции сумма этих двух вкладов даёт исходное наблюдаемое значение 14. Общие правила Charisma за пределами поддерживаемых постоянных обликов маунтов требуют отдельной сверки. Профиль без этих метаданных сохраняет прежнюю поддержку `UseParamD=0`.

Сервер сохраняет облик, выбор автоматического маунта, вклад Charisma и расход предмета одной транзакцией. Для `UseParamD=1` после `12299` и `12336` передаются `13062`, `12366` и очистка слота. `CurMountID` остаётся −1. Повторный вход восстанавливает коллекцию, автоматический маунт и известную серверу Charisma даже при смене каталога выдачи. В `13062` и `10431` для такого облика передаются 50 признаков цвета, как в захватах исходной сессии. Повтор применения сохраняет прежний облик и предмет. TCP-тест проверяет эти случаи с двумя записями данных, обновление старой базы и откат при отказе записи сумки. Ручной Use и повторный вход проверены в Global APK. [Запуск стенда](../experiments/README.md#постоянные-облики-маунтов) · [Проверки протокола](../prototype/tests/game/test_global_game.py)

### Временный Lionlord-Gold в исходном Global

US-098 Conquest, 13 декабря 2026 года, Global 17990 / ASTC 3718. У гостевого персонажа 19-го уровня уже выбран Gale. [Первый день New Server Gift](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/gift-before.png) выдал [один Lionlord-Gold: 7D](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/gift-claimed.png). После перезапуска в Bag по-прежнему лежал [привязанный предмет](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/lion-item.png) с действием Use.

1. После [Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/lion-use.png) число занятых мест уменьшилось с 26 до 25. На экране появились Get mount Lionlord-Gold и Karma +1.
2. В [Skins → Mount](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/lion-owned.png) у льва появилась отметка 6d. По ней нельзя установить точную секунду окончания срока. У Gale сохранилась отметка Equipped.
3. [Просмотр льва](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/lion-preview.png) сменил модель в примерочной. Отметка Equipped перешла с Gale на льва [после нажатия Equip](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/lion-equip.png). Покупку и продление не запускали.
4. [После полного перезапуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/lion-restart.png) Lionlord-Gold сохранил Equipped и 6d. Он переместился с третьей позиции на вторую. Сверять нужно имя и отметку выбора. После [возврата к Gale](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/lion-return.png) лев остался в коллекции с тем же обозначением срока.

Сценарий проверяет выбор пешком со стороны владельца. Истечение срока, смена верхом, вид другого игрока и совпадение временного маунта с локальным сервером остаются открытыми.

### Последовательная выдача New Server Gift на стенде

14 декабря 2026 года. [Правила Conquest](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/gift-rules.png) требуют забрать предыдущий подарок, ограничивают получение одной выдачей и указывают обновление в 04:00. На [кадре первого дня](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/gift-claimed.png) получены Lionlord-Gold: 7D, пять Mirage Stone и 100 000 серебра. В Global JD `CommonItem[20105]` и `CommonItem[2000]` соответствуют этим предметам. Для льва `UsableItem[20105]` указывает 10 080 минут, а `FashionBase[81]` ведёт к `FashionData[301]` с индексом маунта 1.

Клиентский экран `UIWelfareKaiFu` использует `UIACCLoginAwardBase`. У семейства ACCLOGIN отдельные запросы списка 10948, статуса 11829 и выдачи 10031. [Профиль](../experiments/README.md#подарки-new-server-gift) использует версию 1, ID серебра 0 и ответы 10636 и 12128. Проверка вкладки на двух клиентах описана ниже. Запросов оригинального сервера в этой проверке нет.

[Автотест](../prototype/tests/game/test_new_server_gift.py) начинает с пустой сумки. После выдачи персонаж использует ваучер, выбирает облик и садится на маунта. Срок начинается с использования. После перезапуска повтор не добавляет предметы или серебро. Неудачная запись отметки и нехватка места откатывают весь набор. Вторая роль после пропуска дней начинает с первого набора. Проверены UTC и UTC+3. Награда второго дня в тесте условная.

### New Server Gift на двух клиентах

14 декабря 2026 года, Global 17990 / ASTC 3715, два клиента и две роли уровня 55
на локальном сервере. На стенде задан только первый день из Conquest.
Срок облика отсчитывается от Use. Платёжные действия не нужны.

Без признака обычных наград сервер присылал 12128 с доступной выдачей, но кнопки
Benefits не было. При одинаковых полях 620 и 49 вкладка появилась у роли с полем
1696 в 12035 и отсутствовала у роли с 1697. Первая забрала комплект и села на Lionlord.
После перезапуска сервера и обоих клиентов убрали все диагностические добавки.
Достаточно передать 1696 вместе с настроенным профилем. Клиент запрашивал список
10948 для 0 и 1. Сервер вернул 10636 для версии 1.

| Проверка | Результат |
| --- | --- |
| Первый получатель после перезапуска | [Остался на Lionlord](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/new-server-gift-1214/gift-first-return.png). [Повторное нажатие](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/new-server-gift-1214/gift-first-repeat.png) оставило Cannot Claim и 100 000 серебра. |
| Вторая роль после того же перезапуска | [Claim и нулевой баланс](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/new-server-gift-1214/gift-second-day1.png). Запрос 10031 с версией 1 дал [100 000 серебра и Cannot Claim](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/new-server-gift-1214/gift-second-claim.png). В SQLite у каждой роли одна выдача. |
| Сумка и поездка второй роли | [Lionlord-Gold: 7D](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/new-server-gift-1214/gift-second-voucher.png) показывает уровень 3 и привязку. Рядом пять Mirage Stone. После Use (10894) клиент получил 13062. В Skins → Mount доступны [Equip](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/new-server-gift-1214/gift-second-skin.png) и [посадка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/new-server-gift-1214/gift-second-ride.png). |

Здесь каждый клиент проверял своего персонажа. Видимость для наблюдателя проверена
[отдельно](#семидневный-lionlord-на-двух-клиентах). Полный календарь оригинала и другие
способы получения спутников этим прогоном не проверялись.

### Ручной выбор маунта по TCP

Кнопка Equip в Global 17990 отправляет `12139` с `MountID` в теге 1. Клиент применяет ID из `12373` к `AutoFlagMountID`. Стенд разрешает пешей роли выбрать принадлежащий ей облик, если по ID маунта подходит ровно одна запись коллекции.

В TCP-профиле роль получила Gale: Yellow 20138, выбрала маунта 14 и повторно вошла. `12336` вернул выбор 14 и пешее состояние. Затем отдельный `12826` посадил роль на выбранный облик с цветом 100000007. До получения предмета и для отсутствующего вида запрос состояния не меняет. Смена вида во время езды и экран Equip остаются в приёмке. [Стенд](../prototype/tests/game/test_global_game.py) · [Схема](../experiments/protocol/global_17990_mount.proto) · [#23](https://github.com/CPiracy/PWMobile/issues/23)

При обновлении авторского профиля тот же принадлежащий облик может получить новый ID маунта. Тест сверяет повторный выбор и сохранение нового ID в той же строке коллекции.

### Gale: Amber в лабораторном APK

6 декабря 2026 года Global AppGallery 17990 / ASTC 3715 открыл подготовленную LabActivity, Blademaster 15-го уровня. На старте в Bag был один связанный 20136, коллекция пуста. Один ручной Use отправил 10894 с количеством 1. Сервер очистил слот, передал 12299 и 12336 с MountID 14, Fashion 91 и CurMountID −1. В 13062 пришёл постоянный цвет 100000022 с первым из 50 установленных признаков коллекции. 12366 передал 14 и 0.

После перезапуска APK и свежего входа сумка осталась пустой. 10431 восстановил тот же облик и цвет, повторились значения 12336 и 12366. В Skins виден Gale, Caramel Brown, с итоговой Charisma 14. Тесты при пустой коллекции и с другим ресурсным профилем проверили те же переходы, сохранение, режим без автоматического маунта и откат при отказе записи.

[Bag до Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-gale-amber/before-use.png) · [После Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-gale-amber/after-use.png) · [Charisma после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-gale-amber/relogin-charisma.png) · [Gale после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-gale-amber/relogin-mount.png)

#### Ручная посадка на Gale и спешивание

В штатном Global 17990 на Conquest сохранённая роль Blademaster уровня 3 в Etherblade с выбранным Gale передала обычные запросы `CG_MOUNT_MOUNT` (12826) и `CG_MOUNT_UNMOUNT` (11064). В обоих использован тег 1 `MountID=14`. В `amber-relogin.pcap` в 09:58:02.785 UTC сервер подтвердил посадку через `12299` с MountID 14, Fashion 91 и цветом 100000022. В 09:58:12.749 UTC он подтвердил спешивание тем же сообщением с MountID −1. В сохранённом сценарии Blade Soul эти запросы и ответы также есть в Tellus City (592). [Получение Amber](#gale-amber-20136-в-исходном-global)

В `amber-live.pcap` штатное спешивание также подтверждено сразу после применения предмета, когда `12336` ещё показывал CurMountID −1. При входе верхом (`skill-live.pcap`, 10:50:32 UTC) `12336` передал AutoMountFlag 14 и CurMountID 14. `12507` передал MountID 14 в поле 7, Fashion 91 в поле 58 и цвет 100000022 в поле 59. При входе пешком `amber-relogin.pcap` сохранил облик и цвет, вернул CurMountID −1 в `12336` и пропустил поле 7 в `12507`.

В локальном профиле сцены `mount_min_level` разрешает посадку начиная с заданного уровня. Обычная посадка использует собственный сохранённый автоматический маунт, а спешивание очищает его активное состояние. Сервер сохраняет переход и отправляет `12299` владельцу и видимым участникам того же экземпляра. Следующий вход восстанавливает состояние из SQLite. При переходе в сцену с выключенной посадкой локальный сервер снимает активное состояние. Порог 3 соответствует блокировке в APK до этого уровня и подтверждённой посадке на исходной роли уровня 3. [Наблюдения в APK](ui-acceptance.md) · [Запуск стенда](../experiments/README.md#постоянные-облики-маунтов)

TCP-регрессия сверяет владение, уровень, выбор ID, обновления владельца и соседа, возобновление входа верхом, спешивание и вход пешком. В классическом PW 1.7.6 активация проверяет состояние и среду персонажа, устанавливает `mount_filter`, а отзыв снимает фильтр. Правила отдельных зон, смена выбранного маунта и совместная езда остаются открытыми. [Классический код](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/petman.cpp#L322-L405) · [Приёмка #23](https://github.com/CPiracy/PWMobile/issues/23)

TCP-проверка одной Blade Soul использует штатное начисление XP. На уровне 2 с 102 EXP она применяет Amber и выбирает маунта 14. Ранняя посадка оставляет сохранённое состояние пешком. Начисление пяти XP повышает ту же роль до уровня 3 с остатком 2 EXP, и тот же маунт допускается к посадке. Входы после перезапуска сохраняют уровень, цвет и выбор, а активная езда восстанавливается по последнему действию владельца. Сравнение порога и сохранения после повторного входа на двух APK приведено ниже. [TCP-тест](../prototype/tests/game/test_global_game.py)

#### Посадка после потери подтверждения

При отправке `12299` после записи посадки TCP-зонд оборвал соединение. SQLite сохранила единственный Gale, выбранный MountID 14 и состояние верхом. После перезапуска владелец получил `12336` с обоими ID 14. Новый наблюдатель сразу получил всадника в `12507` с полями `7=14`, `58=91` и `59=100000022`. Повтор посадки оставил SQLite без изменений, а спешивание уведомило обоих участников через `12299` и сохранило выбор Gale.

Зонд прошёл четыре раза на временной SQLite. Три штатные регрессии посадки, коллекции и отката при ошибке записи прошли. [Приёмка #23](https://github.com/CPiracy/PWMobile/issues/23)

#### Посадка и спешивание на двух APK

12 декабря два Global AppGallery 17990 / ASTC 3715 вошли в Etherblade
`11/1` локального мира на RTX. Применение Gale: Amber 20136 на уровне 2
открыло цвет 22 и автовыбор 14. `12336` сохранил `CurMountID=-1`.
Владелец увидел подсказку Unlocks at Lv.3, второй клиент остался без
уведомления о посадке. После заданного стендом начисления опыта и
нового входа короткое нажатие на кнопку джойстика отправило
`12826 {1:14}`. Обе роли получили `12299 {1:1,2:14,3:91,4:100000022}`
и увидели всадника. Вошедший заново наблюдатель сразу получил тот же
активный облик в `12507[7,58,59]`.

Сразу после посадки штатная кнопка в этом профиле не отрисовалась.
После нового входа владелец получил `12336 {1:14,2:14}`, кнопка
появилась, и тот же контроль отправил `11064 {1:14}`. Обе роли получили
спешивание в `12299` с `MountID=-1`. SQLite сохранила выбор 14 и
`riding=0`.

В повторном прогоне локальный сервер передал владельцу `12507[47]=-1`,
как сохранённый оригинал. Без явного AircraftID клиент получал 0 и
скрывал спешивание как в полёте. Два нажатия кнопки в одной сессии
отправили `12826 {1:14}` и `11064 {1:14}`. Обе роли получили
`12299` для посадки и спешивания. У владельца кнопка сохранялась
в обоих состояниях. Смена облика и остальные типы спутников
остаются в приёмке. [Исходный цикл](#ручная-посадка-на-gale-и-спешивание) · [#23](https://github.com/CPiracy/PWMobile/issues/23)

#### Семидневный Lionlord на двух клиентах

На локальном сервере в Etherblade у роли уровня 3 уже был выбран постоянный Gale.
В сумку стенд выдал [Lionlord-Gold 20105](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/lionlord-20261214/a-voucher.png).
Use списал один предмет и сохранил облик 81 с цветом 12 без смены Gale.
В таблице срок равен 10 080 минутам. Время применения 1797248183, окончание 1797852983.
Игрок вручную нажал [Equip](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/lionlord-20261214/a-equip.png) в Skins → Mount и сел на Lionlord.

После Characters → Enter [владелец](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/lionlord-20261214/a-reentry.png)
и [наблюдатель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/lionlord-20261214/b-reentry.png) видели всадника.
Владелец получил 12336 с обоими ID 1. Срок в базе остался прежним.
Только часы тестового мира сдвинули на семь суток вперёд без повторного входа.
[Владелец](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/lionlord-20261214/a-expiry.png) и
[наблюдатель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/lionlord-20261214/b-expiry.png) увидели спешивание.
[В списке](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/lionlord-20261214/a-expired-list.png) сохранился Gale, Lionlord исчез из доступных.
Это проверка истечения срока, без покупки и ожидания семи реальных суток.
[Тест граничного момента и повторного применения](../prototype/tests/game/test_authored_mount_cosmetic.py).

#### Charisma в Stats → Other

После штатной выдачи и применения Amber в лабораторном APK LabMint
сохранила Charisma 14 в коллекции, а `Stats → Other` показал 0. В Global
17990 ветка `CHARM` функции `RoleInfoLogic.GetOtherAttrNameAndValue`
читает `selfRoleViewInfo` из `10333` и его поле `CharmValue` по смещениям
`0x33FE6BC–0x33FE6C4`. Сериализатор сопоставляет полю вложенный тег 160.
Обработчик `12366` обновляет `PlayerData` отдельно на `0x59381A4`.

В исходном Global на повторном входе роли уровня 3 сообщение `12366`
передало 14 и 0 в 09:56:54.703 UTC, до `11306` и более позднего `12432`.
На роли уровня 4 те же значения пришли при ручном применении. Ответа
`10333` после применения в этих захватах нет, поэтому прямое сравнение
его значения остаётся открытым. Локальный `10333` использует сумму
сохранённых вкладов обликов, уже используемую для `12366`. При пустой
коллекции поле отсутствует. TCP-тест проверяет запрос до применения,
немедленно после применения и после повторного входа с той же базой.

После исправления та же LabMint уровня 2 повторно вошла с Amber, полученным у Horse Vendor, и Stats → Other показал Charisma 14. [До исправления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/quest-runtime/labmint-native-chain/amber-charisma-labmint.png) · [После исправления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/quest-runtime/labmint-native-chain/amber-charisma-fixed.png)

## Сообщения сумки

| Сообщение | Поля |
|---|---|
| `GC_ITEMPACK_RESIZE` 11606 | 1 тип операции, 2 размер, 3 вид контейнера. `ItemPack.Type.TYPE_BACKPACK` равен 0. |
| `GC_UPDATEITEM` 10408 | 1 вид контейнера, 2 индекс слота с нуля, 3 вложенный `_ITEM`, 4 `packdirty`. Для немедленного обновления открытой сумки передаём 0. Во вложенном сообщении поля 1 ID, 2 GUID, 3 привязка, 4 количество. ID −1 очищает слот. |

Поля сверены в Global 17990 по сериализаторам `GC_ITEMPACK_RESIZE` (RVA `0x41804D0`), `GC_UPDATEITEM` (`0x417CEA4`) и `_ITEM` (`0x40E1B9C`). Обработчик `GC_UPDATEITEM_Handler.ReceivePacket` (`0x599C0C0`) выбирает контейнер и слот, затем `ItemTool.BuildFromProtoItem` (`0x4E23150`) читает данные предмета. Ветвь `0x599CD68` при `packdirty = 1` пропускает вызов `OnUpdateItem_BackPack`.

### Схема protobuf обновления слота

Схема `10408` для Global AppGallery 17990 реконструирована по типам `ProtobufPacket` и сериализаторам ARM64. В её единственном вложении `_ITEM` нативный сериализатор всегда пишет `dataid`, `guid` и `createtime`. `bindflag` и `stackcount` он пишет при установленных признаках присутствия. В лабораторном пакете поля 1–4 присутствуют явно, а `createtime` (поле 5, `int64`) опущено. Внешнее поле 4 `packdirty` имеет тип `bool`. Другие характеристики `_ITEM` остаются за пределами проверенного формата лабораторного обновления слота. [Схема](../experiments/protocol/global_17990_item_update.proto) · [Реестр #138](https://github.com/CPiracy/PWMobile/issues/138)

TCP-регрессия `test_bag_grants_fill_stacks_atomically_and_survive_restart` проверяет принадлежность роли, разрешённый ID, стаки 5 и 1 после двух выдач по 3, отказ при переполнении, сохранение GUID после перезапуска и очистку слотов при смене роли. Предел 5 и два слота заданы в тестовом профиле для проверки границы.

Эталоны TCP фиксируют тела `10408` для выдачи, слияния, восстановления и очистки. У пустого слота `dataid=-1` представлен десятибайтным varint, а GUID, привязка и количество равны нулю. Значения проверяются через действующий кодек сервера. [TCP-тест](../prototype/tests/game/test_global_game.py)

## Приёмка в APK

На копии LabCycle в Etherblade использован Global 17990 с ASTC 3715 на Windows Android Emulator. Сервер выдал три единицы предмета 6000 в один слот. В APK открылась подсказка Healing Pill с иконкой, описанием и признаком привязки. При первой повторной выдаче SQLite сохранила шесть единиц, а открытая сумка продолжала показывать три при `packdirty = 1`.

После перезапуска игрового сервера и APK та же роль показала шесть единиц в первом слоте. Сервер сохранил тот же GUID. С исправленным флагом очередная выдача сразу обновила открытый экран с шести до девяти единиц без нажатий и повторного открытия сумки.

| Проверка | До | После |
|---|---|---|
| Выдача и описание | ![Пустая сумка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-bag-before.png?raw=true) | ![Healing Pill с описанием и количеством три](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-healing-pill.png?raw=true) |
| Слияние в открытой сумке | ![Старая цифра три после второй выдачи](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-stale-stack.png?raw=true) | ![Исправленное обновление до девяти в одном слоте](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-live-stack.png?raw=true) |
| Сохранение после перезапуска | [Запись стака в SQLite](screenshots/inventory/labcycle-bag-live.json) | ![Восстановленные шесть единиц](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-restored-stack.png?raw=true) |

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
| До применения, в рюкзаке 9 таблеток, на сервере 12/49 HP. [Снимок записи](screenshots/inventory/healing-use-before.json) | ![Расходник до применения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/healing-use-before.png?raw=true) |
| После применения, в рюкзаке 8 таблеток и виден таймер. [Снимок записи](screenshots/inventory/healing-use-after.json) | ![Сумка после применения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/healing-use-after.png?raw=true) |
| После закрытия сумки HUD показывает 49/49 HP | ![Здоровье после применения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/healing-use-hud.png?raw=true) |

## Приёмка классов предметов в Bag

Классы указаны в формате `ClassID/SubClassID/ThirdClassID` по сохранённой `CommonItem_JD.txt` из EN-кэша Global AppGallery 17990 / ASTC. Результаты относятся к локальным профилям, в которых проводились прогоны.

| Класс и предметы | Проверка | Результат |
| --- | --- | --- |
| `5/1/1` Healing Pill `6000`, `5/2/1` Mana Pill `6100` | Выдача, ограничения применения и вместимости, подбор, Depot | Выдача `6000` обновила открытую Bag, стак пережил вход. В APK применение `6000` и `6100` изменило соответствующий ресурс и остаток, запустило таймер. При недостатке места дроп `6000` ×2 и занятые слоты сохранились. После освобождения места обе единицы подобрались, одна дополнила прежний стак. У `6000` нет Discard. В #73 Healing Pill ×4 прошёл Bag → Depot → новый вход → Bag с прежним GUID. [Выдача и применение](#профиль-и-выдача) · [Переполнение](inventory-ground-items.md#переполнение-обычной-сумки-в-apk-на-windows) · [#73](npc-dialogs.md#bank-clerk-после-повторного-входа) |
| `2/4/1` Crimson Stone `5000` | Выдача, подбор, переполнение, Depot | Материал показан в Bag после выдачи. В #95 целые стаки при подборе занимали Knapsack или свободную Bag, единица дополнила стак Knapsack до 999. При заполнении обоих отсеков дроп сохранился. Зафиксированы перенос из Knapsack в Depot через `10404`, восстановление Depot после входа и возврат через `12535` в обычную Bag с прежними GUID, количеством и привязкой. Отказ возврата при полной Bag сохранял исходный стак Depot. [Выдача](#sack-и-состояние-kitpack) · [Переполнение и подбор #95](#живой-подбор-при-заполнении-обоих-отсеков) · [Перенос #95](#ручное-помещение-из-knapsack) · [Отказ возврата](inventory-ground-items.md#переполнение-обычной-сумки-в-apk-на-windows) |
| `3/3/1` Tear Crystal `80` с привязкой и R2 Divine Seal Chest `300120` без привязки | Discard, отказ и повторный вход, подбор сундука | Cancel сохранил оба стака и контрольный расходник. Confirm удалил кристалл и весь стак из трёх сундуков двумя отдельными `10310`. Земля осталась пустой, защищённая Healing Pill пережила вход с прежним GUID. В TCP отдельный личный дроп `300120` ×3 подобрал только назначенный владелец, второй участник и повтор получили отказ. [Discard в APK](inventory-ground-items.md#discard-двух-типов-предметов-в-windows) · [Подбор в TCP](inventory-ground-items.md#границы-discard-и-подбора) |
| `1/1/10` River Journey `96568` | Получение и ограничения оружия, Depot | Покупка заполнила свободную ячейку, оружие появилось в EQPT. Из EQPT оно переместилось в Depot, вернулось с прежним GUID и экипировалось. Каталог проверяет уровень и профессию. В отдельном APK-прогоне покупка при 60/60 сохранила все GUID и серебро. [Оружие](#обычное-оружие-и-повторный-вход) · [Витрина и Depot](#покупка-применение-и-перенос-в-локальном-профиле) · [Полная Bag](ui-acceptance.md#покупка-с-полной-сумкой) |
| `1/7/1` Sack A `36179` | Выдача и ограничения контейнера | Выдача показала Sack A в Bag и требование Lv.109. `MaxStackSize=1`, `CanThrow=0`, `BindType=2`. После попытки переноса в Knapsack Sack остался в Bag, освобождённая ячейка Knapsack осталась пустой. [Выдача и подсказка](#sack-и-состояние-kitpack) · [Отказ перемещения](#живой-подбор-при-заполнении-обоих-отсеков) |

Локальные прогоны подтверждают выдачу, ограничения, сохранение при переполнении, Discard, подбор и двусторонний перенос через Depot. Для Sack A проверены выдача и ограничение переноса в Knapsack. Передача Sack и сохранение связанных ячеек ведутся в отдельной задаче. Для ручных Move и Split внутри обычной Bag пока есть только проверяемые операции на HTTP-стенде. [Обращение со стеками](inventory-stack-actions.md) · [Сумка #2](https://github.com/CPiracy/PWMobile/issues/2) · [Sack и KitPack #96](https://github.com/CPiracy/PWMobile/issues/96)

В штатной карточке Global 17990 `ItemTipsController.OperateType` и `ItemTipsOperateItem` содержат Merge, Decompose, складские Put/Take и отдельные KitPut/KitTake. Ввод количества в проверенной ветке относится к разбору. Наблюдавшийся при перетаскивании `11068` запрашивает достижения. Чтобы связать ручные Move или Split с обычной Bag, требуется фактическая привязка `UIManager.UIFix` либо штатное действие, которое отправляет запрос и меняет две позиции в `pack 0`. [Проверенные обработчики и жесты](inventory-stack-actions.md#обработчики-карточки-обычной-сумки) · [#2](https://github.com/CPiracy/PWMobile/issues/2)

## Сортировка обычной сумки

В захвате локального Global 17990 в Etherblade от 4 декабря 2026 года кнопка `Bag → All → Sort` отправила `CG_NEATEN_ITEMPACK` 10562. В кадре от 11:01:32 UTC поле 1 `PackType` равно 0, поле 2 `OpType` равно 1, поле 4 `AutoSellType` равно −1. Поле 3 `AutoUseItemType` отсутствует. Контрольная сумма кадра совпала, поля сверены по `KnapsackWindow.OnClickNeatenOK` (RVA `0x32BF8EC`) и сериализатору `CG_NEATEN_ITEMPACK` (`0x41C8020`). [Первое наблюдение кнопки](ui-acceptance.md#источники-обновлений-интерфейса)

Сервер принимает этот вариант запроса от активной роли владельца после подтверждения сцены. Для локального профиля явный отказ от автоматической продажи (поле 4 равно 0) без выбранных категорий тоже выполняет обычную сортировку. Оба варианта прошли проверку по TCP с перезапуском. Вариант 0 воспроизведён синтетически, поведение оригинального сервера не подтверждено. Запросы для других контейнеров, с согласием на продажу без профиля цен, неподдержанными категориями, неизвестными полями или повреждёнными данными игнорируются. Стаки уплотняются с нулевого слота по возрастанию ID предмета, при равном ID сохраняется прежний порядок. Это правило серверного профиля. Порядок оригинального Global предстоит подтвердить.

#### Настройки автоматической продажи

В Global 17990 переключатель Market передаёт тип 0, Treasure Pavilion — 1. В [проверке по TCP](../prototype/tests/game/test_auto_sell.py) команда 12453 меняет только переключатель. Ответ 11915 содержит тип и новое значение. Команда 10239 полностью заменяет список отметок. Пустой список снимает все отметки. Ответ 10959 содержит тип, список и состояние переключателя. Сохранённые настройки относятся к персонажу и возвращаются при входе.

Справка 155634, 183318 и предупреждения 205995, 206013 указывают, что повторная отметка в другом магазине меняет получателя. В таблицах Global автоматическую продажу разрешают 243 из 392 записей StallSystemShop и 586 из 769 записей ZhenBaoGeSell. Пересечение содержит 13 ID. На стенде перенос отметки возвращает оба обновлённых списка. При ошибке второй записи сохраняются оба прежних списка. Применение настроек само по себе ничего не продаёт. Подтверждение в APK остаётся отдельной проверкой.

В файле для `--game-bag` можно задать чистую цену одной единицы и минимальный уровень персонажа. Для 2417 взяты 50% от базовых 54 в StallSystemShop, для 2072 — 5 из ZhenBaoGeSell. Динамика цен Market в эту проверку не входит.

```json
{
  "auto_sell": {
    "market": {"2417": {"price": 27, "min_level": 27}},
    "pavilion": {"2072": {"price": 5, "min_level": 121}}
  }
}
```

Этот фрагмент дополняет профиль с обоими предметами в `items`. Для списания нужны цена, отметка, включённый магазин и явное согласие в поле 4 запроса 10562. На стенде привязанные стопки и покупки с действующим запретом перепродажи остаются на месте. Запрет проверяется по времени сделок Riverside. Сначала выполняется выбранное автоприменение, затем продаются подходящие остатки из Bag и Knapsack. Изменения предметов и кошельков фиксируются вместе.

На уровне 120 продажа двух 2417 дала 54 Silver Ingots. На уровне 121 один 2417, один 2072 из Bag и три из Knapsack довели остатки до 81 Silver Ingots и 20 Gold Tokens. Одновременно применённый предмет дал 100 Silver Coins. При пропуске записи Gold Tokens не изменился ни один остаток. Повтор после успеха ничего не начислил. Условия и цены этого профиля проверены по TCP, в APK продажа пока не пройдена.

#### Категории автоматического применения

15 декабря, [офлайн-проверка 10562](../prototype/tests/game/test_global_game.py). В локальных таблицах Global поле `UsableItem.NeatenAutoUseType` указывает категорию сортировки напрямую. Для действия дополнительно проверяется скрипт. Сверка 344 записей двенадцати категорий через [загрузчик предметов](../prototype/src/pwm/game/global_item_data.py) дала следующие результаты.

| Категория | Действие | Записей с поддержанным эффектом |
| --- | --- | ---: |
| 1 | Серебро, скрипт 233 с валютой 0 | 68 из 68 |
| 2 | Spirit для навыков (4025) и Divinity для развития (4753) с раздельными балансами | 83 из 83 |
| 3 | Вклад, скрипт 232 | 6 из 7 |
| 4 | Honor, скрипт 276 с количеством из `UseParamA` | 2 из 2 |
| 6 | Фрагменты активированных карт и универсальные A/S, скрипт 292 | 16 из 16 |
| 7 | Руны опыта, скрипт 334 | 6 из 6 |
| 8 | Bounty Orders, скрипт 289 | 5 из 5 |
| 9 | Материалы для Path of Enlightenment из XinFaCostPack | 22 из 24 |
| 11 | Dragon Treasure, скрипт 4813 | 2 из 2 |
| 12 | Репутация, скрипт 265 | 3 из 3 |
| 13 | Серебряные слитки, скрипт 233 с валютой 3 | 65 из 65 |
| 14 | Фрагменты активированных карт A и разбор при шести звёздах | 63 из 63 |

Во всей таблице Global 17990 есть 777 строк с числовым ID и положительным `NeatenAutoUseType`. Они распределены по 17 категориям. Для 776 предметов найдена строка `CommonItem`. При совместной загрузке 422 получили категорию, у 341 есть эффект без дополнительного каталога. В 71 случае для категории 17 нужен рецепт, у девяти книг категории 5 нужна настройка награды. Действие 721 пока не подтверждено. Предмет 9519 встречается только в `UsableItem` и подсказках среди этих трёх таблиц. Не включаем его в профиль без определения предмета.

| Остальные категории | Строк | Скрипт | Что нужно учесть |
|---|---:|---:|---|
| 5 | 9 | 267 | [Книги для Paperclip for Villa](#книги-paperclip-при-сортировке) |
| 15 | 195 | −1 | [Отдельная настройка для активированных артефактов](#фрагменты-артефактов-при-сортировке) |
| 16 | 79 | −1 | Книги Path of Enlightenment |
| 17 | 71 | −1 | [Фрагменты талисманов](#фрагменты-талисманов-при-сортировке) |
| 18 | 79 | 350 | [Страницы выбранного руководства и разбор на пятом уровне](#страницы-руководств-при-сортировке) |

Для категории 9 сверены 22 шаблона Global в XinFaCostPack. Предел каждого равен 99 999. В 12092 сначала идут все ID, затем все количества в том же порядке. [Проверка](../prototype/tests/game/test_study_bag.py) повторена на таблицах Global. В отдельном прогоне на уровне 121 один ответ содержал 22 пары ID и количества, всего 296 единиц, а 9513 остался в Bag. На уровне 98 материалы остаются в инвентаре, на 99 переносится 9500, на 121 доступен 9533. На стенде в последнюю свободную единицу вместимости переносится один предмет, остаток остаётся в сумке. При пропуске записи следующего материала откатывается весь перенос. После перезапуска количества восстановлены. У 9513 нет места в XinFaCostPack, а для 9519 нет записи CommonItem. Оба исключены. Справка 193523 даёт этому хранилищу приоритет при расходовании материалов для изучения. Само изучение здесь не реализовано, отображение в APK не проверено.

В категории 7 у предметов 156500–156505 поле `IsSkillUse` равно −1. Их разрешает сочетание скрипта 334, категории 7 и параметров выдачи. `UseParamA` соответствует шести записям CardBase 3001–3006. Справка 183264 описывает руны опыта как материал для усиления других рун. Их получение не повышает ранг экипированной карты.

[Тест TCP](../prototype/tests/game/test_native_rune_rank.py) повторён с локальными таблицами Global. На уровне 144 предметы остаются в сумке. На 145 ручное применение одной карты и последующая сортировка дают шесть стопок по две руны в 11656. Повтор не меняет остатки. Ошибка при записи шестой стопки отменяет всю сортировку. После перезапуска количества сохраняются. Нужен профиль формации владельца. Отдельная стопка на вид и идентификатор с установленным старшим битом выбраны для стенда. Из 200 мест учитываются также обычные карты и ещё не потраченный дубликат. Сверка группировки в APK и кормление рунами остаются открытыми.

В категории 2 у 6800 подсказка `CommonItemTips` обещает 1000 Divinity для развития персонажа. Количество берётся из `UseParamA`. До уровня 9 Sort оставляет пилюли в сумке. На уровне 9 ручное применение одной и сортировка двух оставшихся дают 3000 Divinity. Два предмета 863 независимо дают 10000 Spirit. Оба баланса сохраняются после перезапуска. При переполнении или пропуске записи в БД операция откатывается. Ограничение по стадии развития и отображение в APK не проверены. В категории 3 предмет 721 относится к возврату вклада. Для него нет подтверждённой фиксированной суммы. Значение −1 в колонке скрипта не определяет действие сервера.

Для отдельной стопки также действуют уровень и разрешение пакетного применения. Скрипт 317 предмета 721 пока пропускается. Отрицательная или пустая категория запрещает автоприменение. В старых профилях без столбца остаётся проверка по эффекту.

Для категории 11 подсказки 749 и 753 связывают предметы с Dragon Store, а справка 200601 указывает сохранение валюты между недельными событиями гильдии. В клиенте балансом управляет `GuildElementDungeonMng.GEDCoin`. Используем существующую валюту 5, поле 143 сообщения 12432. В TCP-тесте с таблицами Global на первом уровне предметы сохраняются, на уровне 199 дают 1 и 1000. При предельном int32 ещё одна единица не списывается ни по Sort, ни по Use. Отдельный игровой предел ниже int32 не установлен, справка 200625 не указывает число. Магазин и аукцион подземелья этой проверкой не охвачены.

Для Bounty Orders справка 51254 и подсказки 1255 и 1264 связывают предметы с валютой охотника. Для 1255–1258 и 1264 загрузчик допускает `IsSkillUse=-1` при скрипте 289, категории 8 и выполнении остальных условий расхода. В таблице суммы равны 50, 100, 200, 300 и 5. В сериализаторе 12432 для `BountyMoney` записан ключ `80 05` (поле 80). На TCP с таблицами Global после сортировки баланс равен 655, после перезапуска и ручного применения 1264 — 660. Внутренний ключ 8 не добавлен к валютам обычной лавки. Покупки у охотника и отображение суммы в APK не проверялись.

Для Honor повторили TCP-тест на таблицах Global. До уровня 27 предметы 708 и 736 сохраняются. На уровне 27 по две единицы каждого дают 202 Honor. После перезапуска ручное применение ещё одного 736 доводит баланс до 302. При переполнении int32 оба способа оставляют стопку и баланс без изменений. В кошельке 7 служит внутренним ключом. В сообщении 12432 Honor передаётся полем 53, Glory полем 49. Список валют обычной лавки остался прежним.

Справка 46833 ограничивает автоматическое применение 30 ячейками за одну сортировку. В тесте из 32 занятых ячеек первая не подходит, в остальных по два предмета 802. Первая сортировка начисляет 600 000 серебра, вторая доводит сумму до 620 000. Третья ничего не начисляет. Отдельные настройки продажи относятся к Market и Treasure Pavilion. По тексту справки автоматический разбор по лимиту и продажа помеченных предметов включаются по-разному.

Две таблетки 863 прибавили 10 000 Spirit к исходным 5 в одной операции с 10 000 серебра. Переполнение и пропущенная запись Spirit откатили оба списания. Контрольному предмету 917 в тесте задана категория −1 вместо штатной 2. Он остался в сумке и при ручном применении добавил 1000 Spirit. Повтор сортировки не зачислил награду второй раз.

При сортировке три предмета 802 увеличили баланс с 9 до 30 009, два предмета 511 остались в первой ячейке. Повтор не меняет баланс. При превышении лимита или ошибке записи кошелька сохраняются прежние стопки и позиции. В профиле без кошелька остаётся обычная сортировка. Запрос отправлен тестовым клиентом. Ещё нужны проверка выбора в APK и правила остальных категорий, включая разбор при достижении лимита.

Категория 13 соответствует серебряным слиткам. В JD-таблицах Global у иконок категорий 1 и 13 найдено по 65 записей с действием 233. У всех совпадает валюта внутри своей группы, соответственно 0 и 3. На стенде принадлежность определяется эффектом предмета. Запрос с категориями 13 и 1 одновременно начисляет 294 слитка за три предмета 512 и 20 000 серебра за два 802. При отказе записи второго баланса сохраняются обе стопки и оба исходных баланса. Повтор категории и неизвестная категория отклоняются целиком.

Категория 3 использует общий баланс вклада гильдии. Среди семи предметов с совпадающей иконкой у шести скрипт 232, у 721 другой скрипт 317. Одной иконки для списания недостаточно. Срабатывают только настроенные предметы с эффектом вклада. [Проверка по TCP](../prototype/tests/game/test_authored_guild_training.py) объединяет один предмет 802 и два 858. Если до лимита вклада не хватает одной единицы, сохраняются обе стопки. При точном заполнении лимита сервер начисляет 20 вклада и 10 000 серебра. Повтор и перезапуск не меняют итог.

Для Ample Contribution 721 источник суммы указан в StrDictionary 176401.
При выходе из гильдии возвращается неиспользованный вклад, уровни тренировок
сохраняются. При смене класса дополнительно возвращается потраченное на
тренировки, уровни сбрасываются. В подсказку подставляются сумма и источник.
Описание письма 10028 также упоминает возврат остатка. В CommonItem размер
стопки равен единице, а в UsableItem для скрипта 317 стоит UseParamA = 1.
Это не подтверждает выплату одной единицы вклада.

Для проверки 721 нужны два экземпляра с разными суммами, проверка сохранения
сумм при переносе и повторном входе, затем ручное погашение одного и Sort для
другого без двойного начисления. Пока индивидуальная сумма не связана с выдачей,
предмет сохраняется. В оценке доступности это возврат уже заработанного вклада,
а не самостоятельный источник для начального баланса.

В одной транзакции SQLite меняются индексы слотов. Каждый стак сохраняет GUID, привязку и количество. После фиксации изменённые ячейки передаются через `GC_UPDATEITEM` с `packdirty = 0`, освобождённые получают ID −1. Повтор для упорядоченной сумки пропускает запись и рассылку.

В классическом PW 1.7.6 сервер при обмене проверяет блокировку инвентаря и допустимость индексов, сообщает об отказе либо отправляет клиенту индексы переставленных слотов. [Проверки обмена](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4217-L4230) · [Ответ клиенту](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player_dispatcher.cpp#L1254-L1261)

TCP-регрессии проверяют отказ для чужой роли, запрос до подтверждения сцены, неподдерживаемые параметры, сохранение равных ID в прежнем порядке, обновление и очистку слотов, повтор, перезапуск и откат при ошибке записи.

Пропуск перестановки во временный или целевой слот теперь отменяет сортировку целиком. В локальном TCP-тесте при пропуске записи оба стака сохранили исходные слоты, GUID, привязку и количество. Соединение закрылось до отправки обновлений сумки. [TCP-тест](../prototype/tests/game/test_global_game.py) · [Сумка #2](https://github.com/CPiracy/PWMobile/issues/2)

### Страницы руководств при сортировке

В справке 193517 разделены накопление очков и команда архивирования.
У 79 шаблонов категории 18 в UsableItem указан скрипт 350, параметр A задаёт
руководство, B равен единице. У 77 найденных в XinFaBase руководств одинаковые
расходы по шагам (30, 30, 60, 90, 90). Для 9561 и 9651 соответствия нет.
Все 79 шаблонов поддержанными не считаем.

В профиле меридианов задайте `page_item_id` вместо `learn_material_id` и
`upgrade_cost`. Для Crimson Book это 9551, `manual_id` равен 1, `manual_level`
равен 1, `min_role_level` равен 99. Этот профиль начинает с ещё не изученной
книги. Одновременно действует одно настроенное руководство. Использование 10894
и сортировка 10562 с категорией 18 зачисляют по очку за страницу. Явный запрос
при нехватке места для всех очков отклоняется целиком. Сортировка обрабатывает
только нужную часть стопки. Накопленные 300 очков сами не повышают уровень.
Игрок отправляет 12836 с операцией 1 для архивирования и 2 для повышения.
Ответ 10236 сохраняет остаток очков и активные узлы. Достигнутый уровень
и очки восстанавливаются при входе.

[Проверка TCP](../prototype/tests/game/test_manual_pages.py) повторена с таблицами Global
для 9551. Из 302 страниц две остались в сумке. На четвёртом повышении после
архивирования остаток очков стал нулевым. Для отдельного теста 9571 выбран
авторский рецепт `"page_salvage": {"item_id": 9523, "quantity": 2}`.
Награда и коэффициент не подтверждены на оригинале. Разбор включается только
при следующей сортировке после достижения пятого уровня. Без явного рецепта
страницы сохраняются. Недостаток места для награды или отказ базы отменяет
всю операцию. Повторный запрос не создаёт вторую награду.

### Книги первого ранга при сортировке

В Global 17990 / ASTC 3715 среди 79 записей категории 16 для 77 есть соответствие
по `XinFaBase.HuLunXinDeItemId`. Для 9562 и 9652 связь не установлена. Для первого
ранга во всех четырёх группах `XinFaXinDeResolve` указана одна единица 9523.
В профиле руководства можно указать
`"rank_one_salvage": {"book_id": 9552, "reserve": 3, "reward_id": 9523}`.

Для нашего сервера резерв выбран по `XinDeNumMax`. Трактовка излишка и ограничение
на привязанные экземпляры являются локальным правилом. Без явного рецепта, изученного
руководства, нужного уровня или выбранной категории 16 книги сохраняются.
[Проверка TCP](../prototype/tests/game/test_manual_pages.py) с таблицами Global оставила
три привязанные книги 9552, одну непривязанную и другую книгу 9572.
За две лишние выданы две единицы 9523. Повтор не меняет сумку, ошибка записи награды
откатывает разбор. В интерфейсе этот сценарий пока не проверен.

### Книги Paperclip при сортировке

В профиле сумки с `--game-bag-data` можно задать `"paperclip_book_silver": 7`.
Это пример локальной выплаты за один том. Без поля сервер сохраняет все книги.
Выбор категории серебра сам по себе их не расходует. Включение категории 5
обрабатывает тома 70211–70219 со скриптом 267, соответствующей ссылкой на
текст 22041–22049 и общим параметром 91018. Значение этого параметра как
цены или ID награды не подтверждено.

[Описание события](https://www.9game.cn/wanmeishijie/2951278.html) связывает
серебро с выполнением заданий. [Описание обновления](https://www.9game.cn/wanmeishijie/5028743.html)
указывает на чтение страниц из сумки. Ни один источник не устанавливает
размер выплаты при применении книги. В справке 46833 подтверждено автоматическое
использование, а в 16203 указан лимит заданий. Сервер не засчитывает задание
повторно при использовании тома.

[Проверка TCP](../prototype/tests/game/test_paperclip.py) повторена с таблицами Global.
На стенде выдано по два экземпляра каждого тома. Ручное применение одного
принесло 7 серебра, сортировка оставшихся 17 довела баланс до 126. После
перезапуска повтор не изменил баланс. При переполнении кошелька откатывается
весь запрос. Получение томов через задания и интерфейс чтения не проверены.

### Фрагменты талисманов при сортировке

Включите `--game-talismans` вместе с сумкой и серверным уровнем из настроек
прогрессии. Ключ задаёт индекс в списке. Полученная активация относится к
персонажу и ID талисмана, поэтому перестановка индексов не выдаёт её повторно.
Пример локального профиля для одной позиции приведён ниже.

```json
{
  "1": {
    "data_id": 45, "server_level": 199, "shard": 38051, "quantity": 50,
    "silver": 1000000, "reward": 38100, "yield_per_shard": 1
  }
}
```

[Тест TCP](../prototype/tests/game/test_talismans.py) повторён с таблицами Global.
Запрос 10290 получает список 11840. При уровне мира 198 или недостаточном
уровне персонажа активация 12470 отклоняется. При уровне 199 из 53 фрагментов
Dijiang остаются три, расходуется миллион серебра. После перезапуска добавление
ещё 50 и повтор активации не меняют баланс. Sort с категорией 17 выдаёт 53
Cleansing Dew I, пять фрагментов Yingzhao остаются в сумке. Ошибка записи
активации возвращает оба расхода. Ошибка выдачи росы сохраняет исходные стопки.

[Источники стоимости](farm-cost.md#как-отделять-рецепты-от-подсказок-при-разборе-талисманов)
различают фрагменты и целые предметы. Автоматический разбор требует явного
рецепта. Индекс 1 принят для стенда. Самоцветы, экипировка, бонусы, точный
индекс и показ результата в APK не проверены.

### Фрагменты артефактов при сортировке

Настройка `temper` у записи артефакта разрешает перенос. Например, для Insight Mirror
с ID 17 в профиле с `initial_sync_level` и минимальным уровнем 79 укажите
`"temper": {"item_id": 130617, "capacity": 100, "minimum_server_level": 125}`.
У каждого артефакта свой порог мира. Если порог задан, без известного уровня
мира фрагменты остаются в сумке. Старые профили без порога работают как прежде.
В [тесте сортировки](../prototype/tests/game/test_temper_bag.py) один персонаж уровня 79
владеет обоими артефактами. При уровне мира 124 оба набора остаются в сумке,
при 125 переносятся 100 из 102 фрагментов 130617. Фрагменты 130618 остаются
в сумке и при 364.
При 365 в хранилище уходят 100 из 102 фрагментов 130618.
Вместимость 100 для опыта взята из суммы расходов 25 строк 201–225 таблицы
GodWeaponPromotion. Это настройка стенда, предел хранилища оригинала неизвестен.

Справка 46833 требует активированного артефакта. На стенде это собственная запись
в пакете с активной синхронизацией. Для выбора фрагмента нужна привязка
через CompoundFormula и продукт. У 130617 это 131175 (Insight Mirror), у 130618
это 131185 (Romance Wheel). Простое вычитание 130600 ненадёжно. Например,
130638 даёт 131285 (Sky Shield), а 130639 соответствует артефакту 38.
Поле ThirdClassID тоже не подходит, оно повторяется у разных фрагментов.

[Проверка TCP](../prototype/tests/game/test_temper_bag.py) повторена с таблицами Global.
На уровне 78 и без выбора категории 15 перенос не срабатывал. На 79-м из 102
фрагментов активированного артефакта перенесены 100. У второго артефакта,
которого нет у персонажа, все 102 остались в сумке. Ответ 12789 передаёт количество
в поле 6 вложенной записи. После перезапуска оно сохранилось. Проверены повтор
и откат обеих записей при отказе базы. Заполнение хранилища само по себе
не даёт права на разбор. Без рецепта излишек остаётся у игрока.

Опциональный объект `temper.salvage` определяет уровень `max_sync_level`,
предмет `reward_id` и количество `quantity` за один фрагмент. На стенде
при Sync 2 фрагмент 130617 попадает в хранилище, при Sync 3 он даёт
две единицы 9523. Повторная сортировка не дублирует награду. Если места
не хватает, вся операция откатывается. Порог и выход этого тестового
рецепта не подтверждены в Global.

### Репутация за Dark Sigil

В таблице Global `LevelBonusBase` все 999 уровней имеют одинаковый предел за предметы (40 000 в день) и общий предел (100 000). У 929, 930 и 931 по `UseParamA` и подсказкам прирост 2, 4 и 6. Минимальный уровень 59. В прототипе реализован только источник от печатей. Поэтому в 11123 общий дневной прирост равен предметному, а пожертвования равны нулю. Звание и награды за продвижение не вычисляются.

[Тест TCP](../prototype/tests/game/test_global_reputation.py) повторён с таблицами Global. Ручное применение и сортировка расходуют один лимит на персонажа. При остатке 4 сервер пропускает печать на 6 и принимает две по 2. Суммарная репутация сохраняется при перезапуске и после сброса в 04:00 UTC. Подсказка 41185 предупреждает о потере избытка, но подтверждение игрока в запросе не установлено. Локально сохраняем всю стопку при превышении лимита. Ничего автоматически не разбираем. Ошибка списания последней из трёх стопок откатывает все начисления.

### Фрагменты карт категории 6

В Global 17990 для 14 из 16 записей категории 6 скрипт 292 указывает конкретную карту в `UseParamA` и одну единицу в `UseParamB`. У всех 14 совпали `ServantBase.ChipItemId`, уровень 40 и 50 фрагментов за повторную карту по `ServantAttr.ChipCount`. В профиль сумки нужно включить фрагменты и соответствующие свитки первой звезды со скриптом 291. Обработка открывается после сдачи 1938. В локальном профиле фрагменты до активации карты сохраняются.

Прежняя проверка ошибочно считала свиток SP вторым обычным экземпляром. В подсказках 13006 и 13066 указано, что SP требует уже полученную карту. Загрузчик исключает свитки с `UseParamC=1` из обычной активации. До отдельной реализации SP такие предметы остаются в сумке. Повтор обычного свитка даёт 50 фрагментов в локальном тесте.

На уровне 40 в прогоне с таблицами Global свиток 13200 не применился из-за ограничения уровня. На уровне 119 проверили через TCP 77 обычных свитков первой звезды и соответствующие фрагменты (14 карт категории 6 и 63 категории 14). У каждой карты прибавилось два фрагмента, повтор сортировки счётчик не изменил. У 77 свитков SP нет эффекта обычной активации. В тесте Firephoenix при выборе категории 6 фрагменты категории 14 сохраняются до явного выбора 14.

Универсальные фрагменты со значением −1 в `UseParamA` используют индекс ранга из `UseParamB`. В Global 17990 ранг A равен 2, S равен 3. Сериализатор `GC_SYNC_SERVANT` записывает `allpurposechip` повторениями поля 9. Клиент читает массив по индексу ранга. Для локального профиля отправляем пять значений от C до SS. После изменения используем тип 15 и после входа тип 0. В тесте без активированных карт ручное применение и сортировка дали A = 5, S = 3. При отказе записи второго счётчика первая операция сортировки откатывается. Отображение в клиенте пока не проверено.

[Автотест](../prototype/tests/game/test_global_pneuma.py) проверяет независимые балансы двух карт. Ошибка записи второй карты откатывает обе выдачи и не расходует стопки. После успешного повтора и перезапуска в общем списке 11109 вернулись 7 и 56 фрагментов. Предмет 13072 из категории 14 остался в сумке.

У всех 63 фрагментов A подсказка указывает четыре Souldust на пределе звёзд. Для 61 совпавшей карты это подтверждает и ChipToDustCnt. При шести звёздах сортировка трёх новых фрагментов на каждую из этих 61 карт дала 732 Souldust. Баланс передаётся полем 85 ServantDust в 12432. В отдельном тесте Firephoenix пропущенная запись баланса оставила три фрагмента в сумке. Повтор дал 12 Souldust, вход восстановил 12, ручное применение ещё двух дало 20. Лишние свитки, состояние SP и уже накопленные до предела фрагменты эта операция не затрагивает.

### Повышение звёзд карт

Первый вход после обновления сохраняет фрагменты старых записей и устанавливает одну звезду. Сервер расходует только фрагменты выбранной карты. В [TCP-тесте](../prototype/tests/game/test_global_pneuma.py) повторный свиток Snowfox дал 50. Переход на вторую звезду оставил 45, на третью — 35. Выше третьей карта не поднимается. Повторный вход вернул три звезды и 35 фрагментов. При отказе записи сервер не отправляет подтверждение.

В таблицах Global для 75 из 77 карт совпали идентификаторы фрагментов и записи ServantBase. Восемь карт C требуют 5 и 10 фрагментов. Шесть B и 61 A требуют 20, 25, 30, 35 и 40. Стоимость соответствует полю StarUpEatChipCnt следующей звезды в ServantAttr. На стенде эти два правила выбираются по цвету предмета. В прогоне по TCP с таблицами Global все 75 карт достигли своего предела. Для карт 28 и 40 в просмотренном ServantBase нет записей. Правило A для них остаётся предположением. Расход универсальных фрагментов, изменение характеристик в строю и результат на экране не проверены.

### Проверка сортировки в APK

На копии LabChain в Etherblade использован Global 1.799.0 (17990) на Mesa llvmpipe. Перед нажатием Sort четыре стака занимали слоты 0, 2, 4 и 5. Открытая сумка сразу показала их в слотах 0–3. SQLite подтвердила последовательность ID 5000, 6000, 6000 и 36179 с GUID 7, 6, 8 и 9, количествами 2, 3, 1 и 1 и исходной привязкой.

Повторное нажатие записало в журнал пустой список изменённых слотов. После перезапуска игрового процесса и APK та же роль показала четыре стака в том же порядке. Снимки SQLite после первого нажатия, повтора и повторного входа совпали. Прошли все 95 автотестов.

| Проверка | Кадр |
|---|---|
| До Sort, четыре стака с пустыми ячейками между ними | ![Сумка до Sort](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-sort-before.png?raw=true) |
| Сразу после Sort, четыре стака подряд | ![Открытая сумка после Sort](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-sort-after.png?raw=true) |
| Та же роль после перезапуска и входа | ![Сумка после перезапуска и повторного входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labchain-sort-reentry.png?raw=true) |

## Атомарность объединения стаков в Bag

В TCP-регрессии `12172` объединяет два стака по две единицы. При пропуске удаления донора старая реализация сохраняла 2 + 4 вместо 2 + 2. При пропуске обновления получателя оставалось всего две единицы. Теперь обе операции должны изменить по одной строке в общей транзакции. При отказе остаются исходные GUID, привязка и количества, подтверждение `10408` не приходит.

После нового входа обычный повтор успешно объединяет стаки. Получатель сохраняет GUID и четыре единицы. Следующий повтор ничего не меняет. Правило назначения выдачи из Depot по `12535` в оригинальном Global остаётся отдельной проверкой. [TCP-тест](../prototype/tests/game/test_global_game.py) · [#95](https://github.com/CPiracy/PWMobile/issues/95)

## Обычное оружие и повторный вход

При загрузке профиля с `--game-bag-data` сервер читает тип и требования из `CommonItem_JD.txt`. Для `ClassID=1` и `SubClassID=1` клиентский `Item.GetEquipOrderIndex` возвращает `Order_WEAPON`, которому соответствует `EquipPackSlot.Slot_WEAPON=0`. Этот маршрут поддерживает обычное оружие по одной единице в стаке с `BindType` 0 или 1. Каталог проверяет уровень и профессию. Для предметов с дополнительными требованиями к полу, культивации или сезону, правилом уникальности и привязкой при надевании нужны отдельные прогоны.

`CommonItem[96568]` для River Journey задаёт уровень 1–999, профессию 9 (Blade Soul), предел стака 1 и `BindType=1`. В `EquipAttr[96568]` из таблиц APK указаны `VisualId=203` и `ValueLevel=200`. Данные внешности и боевые параметры разобраны ниже. [Покупка у Forger](ui-acceptance.md#статический-магазин-npc)

| Сообщение | Поля |
|---|---|
| `CG_EQUIP_ITEM` 11816 | 1 `equipguid` (uint64), 2 необязательный `emblemattrtrans` (bool). Для обычного надевания поле 2 равно 0 или отсутствует. |
| `CG_UNEQUIP_ITEM` 10657 | 1 `equipguid` (uint64). |
| `GC_UPDATEITEM` 10408 | Для Bag поле 1 равно 0, для EquipPack — 1. Поле 2 содержит индекс слота, поле 3 содержит `_ITEM`, поле 4 `packdirty=0`. При освобождении слота ID предмета равен −1. |

Поля подтверждены в Global 17990 по сериализаторам `0x417E6E4`, `0x417F024` и обработчику `GC_UPDATEITEM_Handler.ReceivePacket` по `0x599C0C0`. Кнопки вызывают `EquipTipsButton.OnClickEquipOK` и `OnClickUnEquipOK`. Для контейнера 1 обработчик вызывает `PlayerData.OnUpdateItem_EquipPack`.

После подтверждения сцены сервер проверяет принадлежность GUID роли и допуск предмета. При замене оружия прежний предмет занимает освободившуюся ячейку Bag, поэтому операция возможна и при заполненной сумке. Снятие возвращает оружие в первую свободную ячейку Bag. Перенос между контейнерами сохраняет GUID, привязку и количество в одной транзакции SQLite. После фиксации сервер отправляет обновления ячеек. При повторном входе оба контейнера восстанавливаются из одного снимка SQLite.

В Classic 1.7.6 `PlayerEquipItem` проверяет индексы, блокировки и соответствие предмета слоту. При отказе отправляется сообщение об ошибке. Успешный перенос завершает обновление слотов и отдельную рассылку изменений экипировки. В проверенном маршруте Global обе ячейки передаёт `GC_UPDATEITEM`. Сообщения об отказе в оригинальном Global остаются открытой проверкой. [Допуск в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4747-L4846) · [Обновление в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4878-L4936)

TCP-регрессия `test_equipment_transfer_survives_lost_reply_and_reconnect` прерывает первый ответ после сохранения. Новый процесс GS и новая сессия восстанавливают тот же GUID в EquipPack. Тест проверяет повтор запроса, снятие, неподходящую профессию, попытку переноса эмблемы, заполненную Bag и другой ID оружия с непривязанным GUID. В `test_equipment_transfer_rolls_back_on_destination_failure` SQLite отвергает запись целевого слота, а предмет остаётся в исходной ячейке.

### Проверка экипировки в Global 17990

Проверка использовала штатный Global AppGallery 17990 с ASTC 3715 на Windows Android Emulator, копию роли LabForger первого уровня в Tellus City и River Journey, ранее купленный у Forger. До действия Bag показывала одну единицу, слот оружия был пуст, а баланс составлял 50 серебра.

Кнопка `Equip` отправила 11816 с полями `1=2` и `2=0`. Стенд закрыл игровое соединение после фиксации переноса, перед первым `GC_UPDATEITEM`. Независимое чтение SQLite подтвердило единственный предмет с GUID 2, количеством 1 и прежней привязкой в EquipPack 1, слот 0.

При повторном входе в той же роли сервер отправил `GC_UPDATEITEM` с контейнером 1 и слотом 0. Вложенный предмет сохранил ID 96568, GUID 2, привязку и количество 1. SQLite подтвердила то же состояние. В APK Bag показывала `0/60`, а карточка оружейного слота показывала River Journey и метку `Equipped`.

Кнопка `Unequip` отправила 10657 с полем `1=2`. Первый `GC_UPDATEITEM` освободил слот 0 экипировки, второй вернул предмет в слот 0 Bag. В клиенте Bag показала `1/60` и пустой оружейный слот. На каждом этапе SQLite содержала ровно одну привязанную единицу с GUID 2 и 50 серебра. [Пакеты и снимки SQLite](screenshots/inventory/labforger-equipment-evidence.json)

| Проверка | Кадр |
|---|---|
| River Journey в Bag, доступно надевание | [До надевания](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-equip-before.png) |
| Bag `0/60`, оружие в экипировке | [Вид после повторного входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-equip-avatar.png) |
| Карточка оружия с меткой Equipped и кнопкой Unequip | [Открытая карточка экипировки](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-equip-reentry.png) |
| Bag `1/60`, оружейный слот пуст | [После снятия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-unequip-after.png) |

В этом прогоне аватар в окне Bag показан с пустыми руками при заполненном оружейном слоте. Отображение модели проверено отдельным прогоном ниже. Для остальных типов экипировки и сопоставления отказов с оригинальным Global нужны отдельные прогоны. [Экипировка #16](https://github.com/CPiracy/PWMobile/issues/16) · [Потеря ответа #55](https://github.com/CPiracy/PWMobile/issues/55)

### Снятие оружия при полной Bag на RTX

8 декабря 2026 года на Global AppGallery 17990 / ASTC 3715 и сервере `2e18d7a` проверили одну роль LabEquipFull первого уровня в Tellus City (592/1). На отдельной SQLite у подходящей роли Blade Soul уже был надет привязанный River Journey с GUID 202. Синтетическая Bag содержала одну Healing Pill в первой ячейке и 59 отдельных камней. Использован один `emulator-5610`, KVM и Google SwiftShader с OpenGL ES 3.0.

| Действие | Результат |
| --- | --- |
| Открыть карточку River Journey при `60/60` и нажать **Unequip** | Первое нажатие **Unequip** передало запрос для GUID 202. Сервер оставил оба контейнера без изменений. В сохранённом кадре отдельная ошибка не видна. Та же вещь осталась на оружейном слоте. [До попытки](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/rtx-20261208-full-bag/full-bag-weapon-card.png) · [После попытки](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/rtx-20261208-full-bag/full-bag-refusal.png) |
| В Bag нажать **Use** у единственной Healing Pill | Сумка показала `59/60`, освободилась только первая ячейка. HP выросли с 200 до 1200 из 1500. [Свободная ячейка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/rtx-20261208-full-bag/bag-one-free.png) |
| Повторить **Unequip** | Сервер вернул тот же ID 96568, GUID 202, привязку и количество в первую ячейку, оружейный слот очистился. Сумка снова показала `60/60`. [Результат](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/rtx-20261208-full-bag/unequip-first-cell.png) |
| Выполнить новый вход в ту же роль | Первая ячейка Bag по-прежнему содержит River Journey, слот оружия пуст. SQLite подтвердила прежний GUID и снимок сумки. [После входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/rtx-20261208-full-bag/relogin-unequipped.png) |

На том же коммите прошли два штатных TCP-теста сохранения и отката переноса. Правило отказа исходного Global и снятие других видов экипировки остаются отдельными проверками. [События и снимки SQLite](screenshots/inventory/rtx-20261208-full-bag/unequip-evidence.json) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

### Замена занятого оружейного слота

В сохранённой трассе Global AppGallery 17990 / ASTC 3715 Blade Soul вошла с Bronze Sword (111000) в EquipPack 1, слот 0. Купленный River Journey (96568) занял слот 5 Bag. В 10:35:47.985 UTC команда 11816 передала GUID River Journey с `emblemattrtrans=false`. Сервер изменил визуал на 203 через 10716, затем 10408 поместил River Journey в слот 0 EquipPack и Bronze Sword в слот 5 Bag. Оба экземпляра сохранили GUID и привязку.

В локальном TCP-тесте с теми же предметами сбой финальной записи SQLite оставляет обе вещи на прежних местах. После успешной записи и потери обновления Bag повторный вход восстанавливает обе ячейки и визуал. Повтор 11816 с GUID экипированного River Journey сохраняет этот результат. Для оружия без записи визуала стенд отправляет штатное значение −2, совпадающее со снимком при входе. [Проверка TCP](../prototype/tests/game/test_global_game.py) · [Разрыв #55](https://github.com/CPiracy/PWMobile/issues/55)

### Потеря ответа после записи операции в APK

6 декабря 2026 года в Global AppGallery 17990 / ASTC 3715 использовалась отдельная роль LabSwap55 на `emulator-5580`. У Blade Soul сначала штатно экипировали Bronze Sword. При выборе River Journey стенд один раз прервал игровой TCP после commit, перед обновлением визуала. В Bag вернулся Bronze Sword с GUID 1 в исходную ячейку 1, а River Journey с GUID 2 занял слот оружия 0. Новый билет привёл к той же роли. Модель River Journey и Bronze Sword в Bag отобразились в APK, оба GUID и привязка сохранились в SQLite.

В отдельной копии сохранения той же роли Healing Pill из исходных таблиц дала ровно +1000 HP при штатном **Use**. Стенд прервал TCP после commit перед первым `10408` для этого стака. SQLite сохранила GUID 3, количество 3→2, HP 200→1200 из 1500 и один срок перезарядки 90 секунд. После повторного входа клиент показал 1200/1500 HP, а запись SQLite совпала. Ещё один вход после перезапуска сервера на той же SQLite показал две Healing Pill, Bronze Sword в сумке и экипированный River Journey. Новый вход занял 124 секунды, поэтому восстановление активной перезарядки подтверждено повторным TCP-входом с контролируемым временем. Эта же регрессия проверяет остаток в пакете сумки и повтор команды во время перезарядки. Повтор экипировки после потери ответа проверяет другая TCP-регрессия.

[Два меча перед заменой](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/disconnect-recovery/swap-before.png) · [Модель и Bag после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/disconnect-recovery/swap-reentered.png) · [Три Healing Pill и исходный эффект](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/disconnect-recovery/healing-before.png) · [HUD после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/disconnect-recovery/healing-reentered.png) · [Две таблетки в Bag после перезапуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/disconnect-recovery/healing-bag-reentered.png) · [Снимки SQLite](screenshots/inventory/disconnect-recovery/state.json) · [#55](https://github.com/CPiracy/PWMobile/issues/55)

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
| До надевания | [Аватар и предмет в сумке](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-weapon-visual-bag-before.png) | [LabForger с пустыми руками](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-weapon-visual-world-before.png) |
| После Equip | [Меч в открытом предпросмотре](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-weapon-visual-bag-equipped.png) | [Меч у персонажа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-weapon-visual-world-equipped.png) |
| После Unequip | [Пустые руки и предмет в Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-weapon-visual-bag-unequipped.png) | [Персонаж после снятия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-weapon-visual-world-unequipped.png) |

### Боевые параметры оружия

`GC_UPDATEITEM` передаёт экземпляр во вложенном `_ITEM` (поле 3). В нём поля 21 `baseattrid` и 22 `baseattrval` содержат параллельные списки `int32`. `ItemTool.BuildFromProtoItem` по `0x4E23150` переносит их в `Item.BaseAttr`, откуда их читает карточка предмета. Поиск имени `GC_SYNC_EQUIP_DATA` в реестре `MessageID` Global 17990 дал ноль совпадений. Для слота подтверждён `GC_UPDATEITEM`, а `GC_SYN_ATTR` обслуживает свойства роли. В последнем поля 39 и 40 называются `PlayerRealPhysicalAtk` и `PlayerRealMagicalAtk`.

`Item.CalEquipAttrValue` по `0x4E0CB30` вычисляет границы, используемые экранами Recast и Recoin. `EquipAttr.ValueLevel` выбирает строку `EquipAttrValue`, а ID характеристики — индекс её числового массива. `EquipRandRule` по цвету и индексу даёт ключ для `EquipRandWeightShow`. Нижняя и верхняя границы вычисляются из значения, соответствующего процента этого диапазона и коэффициента `EquipComponentCoef` для подкласса и третьего класса. Нативный код отбрасывает дробную часть результата.

У River Journey строка 200 содержит 168 значений. Для индексов 11 и 12 значение равно 22, по цвету 2 выбирается правило весов 9 с границами 80–100%, а коэффициент для подкласса 1 равен 100%. Оба индекса дают диапазон 17–22. Для воспроизведения боевых свойств ещё требуется источник набора и значений базовых характеристик купленного экземпляра и правило их участия в итоговых параметрах персонажа.

В Classic 1.7.6 `RefreshEquipment` снимает и активирует модификаторы надетых вещей. `CalcEquipmentInfo` отдельно собирает данные экипировки для рассылки. [Пересчёт и данные экипировки Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L5025-L5151)

#### Замена Bronze Sword на River Journey в исходной трассе

В `merchant-live.pcap` от 6 декабря у экипированного Bronze Sword 111000 базовые HIT 8 и PATK 53, дополнительных свойств нет. У купленного River Journey 96568 базовые HIT 13 и PATK 76, два свойства EX1 дают HIT 11 и PATK 11. Нативный разбор `_ITEM` читает базовые пары из 21/22, дополнительные ID, значения и типы из 23/24/25. В `merchant-hud.pcap` второй River Journey с теми же дополнительными значениями передаёт пары в обратном порядке. Списки остаются позиционно связанными.

Штатная замена сохранила GUID и свойства обоих экземпляров при переносе между сумкой и слотом. В `12432` физическая атака выросла с 63 до 97 при прежних максимумах HP/MP 427/383. Разница 34 равна `(76 + 11) − 53`. После нового входа восстановились те же экземпляры и атака 97. Остаток 10 после вычитания оружия относится к двум наблюдениям одной роли на уровне 3.

Строки `EquipShowTips` дают для Bronze Sword диапазоны HIT 8–9, PATK 51–54 и ноль дополнительных свойств, для River Journey HIT 13, PATK 76–81 и два дополнительных свойства. Для индексов 7 (PATK) и 15 (HIT) формула подсказки Recast даёт 8–11, оба наблюдаемых EX1 в этом диапазоне. Для расчёта на сервере ещё нужны база без оружия и правило выбора свойств нового экземпляра.

Локальный TCP-зонд прошёл замену, рестарт, повтор кадра и снятие, сохранил оба GUID и базовую строку роли. Стенд передаёт поля 1–4 экземпляра в `10408`, а поля 39/40 атаки в `12432` пока отсутствуют. Отдельно прошли пять штатных регрессий экипировки и Stats. Следующий контроль исходного клиента должен сопоставить пустой слот и несколько экземпляров при фиксированном уровне и одинаковых эффектах. [#112](https://github.com/CPiracy/PWMobile/issues/112)

#### Точная физическая атака в учебном TCP

Конфигурация `physical_attack_base` и `physical_attack_bonus` задаёт диапазоны для диагностики. Когда у основы и всех добавок границы совпадают, сервер отправляет единственное число в поле 39 `PlayerRealPhysicalAtk` сообщения `12432`. Оно обновляется после сохранения слота оружия и при повторном входе. У учебной роли голые руки, два оружия и снятие дают 23 → 29 → 32 → 23. Профиль с диапазоном разной ширины сохраняет HTTP-значения без поля 39 в игровом сообщении. Значение магической атаки, формула базовой атаки и отображение новой ветки в APK остаются в приёмке. [Тесты входа и экипировки](../prototype/tests/game/test_global_game.py) · [#112](https://github.com/CPiracy/PWMobile/issues/112)

#### Физическая атака после усиления оружия

9 декабря 2026 года на Global 17990 / ASTC 3715 в Etherblade `11/1` Blademaster уровня 7 вошёл с надетым Guardian P-Axe `96514` +0, GUID 1. В авторском профиле основа атаки равна 100, вклад оружия равен 20, для +1 задан дополнительный вклад 37. До Refine окно Stats показало `120 ~ 120`. После штатного Refine из Bag тот же GUID получил +1, Mirage Stone осталось 1 из 2, а Stats показал `157 ~ 157`. `12432` передал 157 сразу после подтверждения операции. [До Refine](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/refine-attack-20261209/rank-before-stats.png) · [После Refine](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/refine-attack-20261209/rank-after-stats.png) · [Ранг и камень](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/refine-attack-20261209/rank-success-refine.png)

Снятие оружия вернуло `100 ~ 100`. После его повторного надевания и входа через Settings → Characters восстановились `157 ~ 157`, GUID и ранг +1. Снимки SQLite после первого усиления и после нового входа совпали. В автоматическом сценарии с другими заданными прибавками `[9, 23]` сверены первое надевание, второй Refine, два поля Stats, скаляр, HTTP-снимок, снятие и восстановление роли после перезапуска. [Stats без оружия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/refine-attack-20261209/rank-unequipped-stats.png) · [Stats после нового входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/refine-attack-20261209/rank-reentry-stats.png) · [Пакеты](screenshots/inventory/refine-attack-20261209/rank-wire.ndjson) · [SQLite](screenshots/inventory/refine-attack-20261209/snapshots.json) · [Рендерер](screenshots/inventory/refine-attack-20261209/renderer.txt) · [Опция профиля](../experiments/README.md#физическая-атака-по-рангу-усиления) · [Исходный образец +37](ui-acceptance.md#первое-refining-у-yasen-в-исходном-etherblade)

#### Допуск к установке камня и комплекту

Пять сохранённых исходных входов передали в `12035` включение Socket (242=1) и минимальный уровень 15 (243). В трёх проверенных первоначальных сообщениях `10356` все 96 ячеек роли пусты. На стенде эти поля отсутствовали, поэтому нажатие Socket в прежнем прогоне уровня 17 только закрывало подсказку. В штатном `10163` поля 1–3 задают операцию, ID ячейки роли и GUID расходуемого камня. Сообщение `11732` сообщает операцию. Результат установки виден в `10356`, сумке и характеристиках.

Global относит `GemSlotAttr[0]` к оружию Blademaster, начиная с уровня 15. Лимит `GemSlotLimit[101]` принимает класс 1, к которому относится Crimson Stone 5000 с табличной прибавкой PATK 18. Собственный тестовый профиль хранит камень по GUID вещи. Для подтверждения штатной установки нужны положительный исход, расход, пересчёт, затем повтор с уровнем 14. [Контракт учебного профиля](../experiments/README.md#слот-камня-в-авторском-профиле) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

В локальном сценарии с синтетическими предметами роль уровня 14 надела подходящее оружие через игровой TCP. Попытка заменить его оружием для уровня 15 сохранила оба предмета на прежних местах. HTTP-маршрут Socket вернул `409`, сохранил оба камня и STR 9. На уровне 15 тот же запрос израсходовал один камень и поднял STR до 14. После перезапуска повтор сохранил тот же GUID оружия, один камень и STR 14. Снятие оружия вернуло STR 7. Установка через штатный интерфейс Global и его прибавка PATK остаются открытыми. [Сквозной тест](../prototype/tests/game/test_global_game.py) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

Для комплекта Colddune исходные таблицы связывают ID 260051–260054 с `EquipSet[10]`, профессией 12 и уровнем 99. Набор указывает BuffID 52270 и 52272. Порог двух предметов проверен в штатном клиенте. [Эффект Colddune](#порог-двух-предметов-colddune)

В 13 сохранённых трассах найден один успешный Refine. Статически установлена пара сообщений переноса `12392` и `11574`. Наблюдений, где виден неудачный исход, результат переноса или остановка Auto Refine, среди этих трасс нет. [Проверка первого Refine](ui-acceptance.md#первое-refining-у-yasen-в-исходном-etherblade) · [#80](https://github.com/CPiracy/PWMobile/issues/80)

#### Перенос ранга по игровому соединению

Сериализатор `CG_EQUIP_INHERIT` версии 17990 записывает контейнер получателя, GUID получателя, GUID источника и число недостающих материалов в теги 1–4. В авторском профиле без расхода материалов запрос из обычной Bag переносит ранг между двумя сохранёнными экземплярами. TCP-тест проверил два обновления `10408`, повтор, отказы для неусиленного источника или другого контейнера, пропуск записи SQLite и обратный перенос после перезапуска. В исходном Global ещё нужно подтвердить приём запроса `12392`, расход и оба итоговых ранга. [Тест `test_native_refinement_transfer_updates_both_backpack_items`](../prototype/tests/game/test_global_game.py) · [#80](https://github.com/CPiracy/PWMobile/issues/80)

#### Подтверждение переноса и остановка Auto Refine

В Global 17990 сообщение `11574 GC_REFINETRANS_CONFIRM_RET`
предлагает перенос. Сериализатор `0x44399E0` пишет три varint
в поля 1–3, `state`, GUID источника и GUID получателя.
При `state=1` обработчик `0x5906464` вызывает
`ShowTransMessageBox`, который показывает вопрос о переносе.
`TransOKCallBack` передаёт оба GUID в `CheckMaterialsEnoughAndSend`.
Подтверждённое действие использует отдельный запрос `12392`.
Источник самого предложения и исходный расход ещё предстоит сверить.

`AutoRefineOnce` (`0x2D86A44`) сравнивает ранг выбранной
вещи с `m_AutoTargetLevel`. При достижении цели вызывает
`StopAutoRefine`. Ниже цели клиент проверяет наличие материалов и
составляет обычный `10180 CG_EQUIP_REFINE`. Ветвь
`OnAutoPaySuccess` также отправляет `10180`. Целевой ранг хранится
в клиенте. Пакетный авторский HTTP-маршрут проверяет собственный
контракт и итог серверной операции.

Офлайн прошли 10 тестов усиления, включая расход, отказ, перенос,
перезапуск и остановку при нехватке. Для штатного Auto Refine
подготовьте вещь +0, цель +2 и материал ещё на один шаг. В APK
проверьте два запроса `10180`, остановку при +2 и остаток материала.
Для переноса отдельно проверьте, после какого действия приходит
11574, отсутствие изменений при Cancel и оба ранга после OK.
[Сценарии](../prototype/tests/game/test_global_game.py) ·
[#80](https://github.com/CPiracy/PWMobile/issues/80)

В Global AppGallery 17990 / ASTC 3715 на RTX обычный Auto Refine
до исправления повторял `10180` и оставлял +0 и четыре камня.
Клиент ставит `UINT64_MAX` в поле 4 при пустом выборе камня
благословения. То же значение в поле 7 означает отсутствие NPC.
Локальный разбор принимает эти пустые значения и по-прежнему
отклоняет запрос с выбранным камнем благословения.

После исправления та же роль в Etherblade 11/1 задала цель +2.
Клиент отправил два `10180` в 01:44:22 и 01:44:25 UTC. Два
`10171` подтвердили +1 и +2. Auto Refine остановился, на панели
был +2, а SQLite сохранила тот же GUID оружия и два Mirage
Stone из четырёх. Цена обоих шагов задана тестовым профилем.
Входящие поля и отклонение выбранного благословения покрыты
[регрессией](../prototype/tests/game/test_global_equipment.py).

#### Ручное окно переноса в Global

При нажатии Transfer `RefineTransOpLogic.OnClickTrans` (`0x2D8AD6C`)
проверяет выбранные вещи, максимальный ранг получателя, материалы и
серебро. После проверки код открывает локальное окно подтверждения.
Для нажатия кнопки отдельный запрос не найден. `12392` ожидается после
подтверждения. Серверное предложение `11574` может открыть окно отдельным
путём.

12 декабря на локальном RTX два отдельных Guardian P-Axe в Bag показали
предпросмотр перехода +2 → 0 и 0 → +2. Экран указал нулевую стоимость и
отсутствие расхода Deviation Stones. Подтверждение после Transfer не
появилось. Сервер не получил `12392`. Оба GUID сохранили прежние ранги,
а количество Mirage Stone осталось равным двум. Какая из клиентских
проверок остановила ручной сценарий, не установлено.

В повторном прогоне на отдельной роли уровня 109 та же пара
Guardian P-Axe дала окно **Transfer** после закрытия подсказки
предмета. **Cancel** сохранил оба ранга без `12392`. **Confirm**
один раз отправил `12392 {1:0,2:3,3:1,4:0}`. Предмет GUID 1
сохранился с рангом +0, GUID 3 получил +2. Два Mirage Stone
остались в Bag. После перезапуска клиента и повторного входа
карточка GUID 3 вновь показала +2.

В таблицах 17990 для 96514 указан `RefineId=301` и максимальный
ранг 25. `RefineInfoNew[2]` задаёт нулевой расход серебра и
Deviation Stones 2004. Эти значения совпали с предпросмотром.
В отдельном контроле роль уровня 7 с той же парой открыла
подтверждение после закрытия подсказки целевого предмета.
После **Cancel** запрос `12392` отсутствовал, ранги +2 и +0
и два Mirage Stone сохранились.

В настольном Perfect World International перенос обычного снаряжения
открывается у NPC и требует Chienkun Stones. Руководство Wanmei требует
более высокий ранг у источника и описывает замену ранга получателя.
В опубликованной таблице этого выпуска перенос +2 стоит пять камней.
Для Mobile подтверждён перенос с нулевой ценой на проверенном профиле.
Расход других рангов, условия привязки и работа на исходном сервере
остаются в приёмке.
[Руководство Wanmei](https://w2i.wanmei.com/hd/wi_items/faq06.htm) ·
[Описание PWI](https://www.arcgames.com/en/corp-news/detail/1087290-free-mmorpg-perfect-world-international-pwi-chienkun-stones)

#### Установка Crimson Stone через штатный Socket

9 декабря две авторские роли Blademaster 15 и 14 уровней вошли в Global AppGallery 17990 / ASTC 3715 на Windows. У каждой было надетое Guardian P-Axe и по два привязанных Crimson Stone `5000`. В окне Soulstone роль 15 выбрала первую оружейную ячейку и камень, штатный `10163 {1:1, 2:0, 3:1}` указал установку, ячейку 0 и GUID стака 1. В контрольном прогоне без обработчика камни сохранились. [Окно](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/role-socket-20261209/probe-panel.png) · [До установки](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/role-socket-20261209/native-panel-before.png)

После подключения обработчика клиент получил изменение Bag `10408`, заполненную ячейку роли в `10356`, PATK 138 в `12432` и результат `11732`. На экране прибавка +18, в Stats — 138–138 вместо 120–120. Одна единица камня списана, GUID оружия прежний. После входа та же ячейка и PATK восстановились. На 14-м уровне штатная кнопка не отправила запрос, ячейка и оба камня сохранились. TCP-тест проверил и отказ серверной стороны для запроса уровня 14. [Установка и остаток](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/role-socket-20261209/native-installed.png) · [Stats](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/role-socket-20261209/native-stats138.png) · [Возврат в Soulstone](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/role-socket-20261209/native-reentry-installed.png) · [Контроль уровня 14](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/role-socket-20261209/native-low-refused.png) · [События](screenshots/inventory/role-socket-20261209/socket-events.ndjson) · [Сверка SQLite](screenshots/inventory/role-socket-20261209/verified-state.json)

Авторская опция `gem_socket.native_role_slot` сохраняет камень в ячейке роли. Она открывает штатный интерфейс установки для подтверждённого профиля Blademaster, начиная с 15 уровня, и применяет +18 PATK при надетом подходящем оружии. Списание и запись сокета входят в одну транзакцию. [Проверка TCP](../prototype/tests/game/test_global_game.py) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

#### Порог двух предметов Colddune

В Global 17990 / ASTC 3715 роль Dragonblade 99 уровня начала с оружием Colddune 260054. Надевание Colddune Plate 260052 переместило предмет с GUID 2 из Bag в слот 8. При двух предметах Stats показал Physical Critical Rate 2,00% вместо 0,00%. Снятие нагрудника вернуло тот же предмет с прежним количеством и привязкой в Bag. Stats снова показал 0,00%. В `10333` доля передаётся числом с плавающей точкой в поле 41, отдельно от рейтинга. [До надевания](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/colddune-20261209/baseline-pcrit.png) · [Две части](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/colddune-20261209/active-pcrit.png) · [После снятия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/colddune-20261209/restored-pcrit.png) · [Сообщения](screenshots/inventory/colddune-20261209/native-events.ndjson) · [Снимки состояния](screenshots/inventory/colddune-20261209/native-state.json)

Настроенный порог добавляет 200 базисных пунктов в Stats. TCP-тест проверяет отказ на уровне 98 с прежним состоянием Bag, возвращение двух частей и 2% после перезапуска, затем снятие и возврат базового значения. Предметы и требования уровня берутся из профиля. Эффект Seal для четырёх частей остаётся отдельной проверкой. [Тест](../prototype/tests/game/test_global_game.py) · [Штатный Socket](#установка-crimson-stone-через-штатный-socket) · [Заточка](#физическая-атака-после-усиления-оружия) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

## Combine в обычной Bag

В Global 17990 `ItemTipsOperateItem.OnClickCompound` (`0x36C1198`) открывает `ItemCompoundWindow.OpenUI` с `CommonItem.CompoundFormulaId`. Подтверждение (`0x3069624`) отправляет `CG_ITEM_COMPOUND` 12104. Сериализатор `0x4405834` записывает 1 `formulaid`, 2 `compoundcount`, 3 `useunbind`. Одна операция по формуле 12 с выключенным `Non-bound only` передаёт `08 0c 10 01 18 00`.

`CompoundFormula[12]` задаёт три 5000 и продукт 5001. В `GemAttr[5000]` совпадают `LevelNeedNum=3` и `LevelGemId=5001`. У результата `GemAttr[5001]` значение PATK +35, у материала +18. Формула содержит один расходуемый предмет. `StrDictionary[47237,47279]` описывает привязанный результат из привязанных материалов. Клиент применяет `GC_UPDATEITEM` 10408 и обновляет окно по `0x599D2A0` → `0x3067478`.

В живом Global на LabPotion уровня 17 кнопка Combine видна в подсказке привязанного 5000. Для проверки одного цикла подготовьте три камня в обычной Bag и роль с допуском к продукту. Клиент проверяет требование культивации и может показать предупреждение по уровню. [Подсказка 5000](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-knapsack-crimson-tip.png)

В локальном профиле один цикл списывает привязанные материалы и выдаёт привязанный результат в обычной Bag. SQLite сохраняет оба изменения одновременно. TCP-проверка сверяет полную сумку, отказ записи, повтор одного номера кадра, новую операцию, поля результата и повторный вход. В живом Global 17990 / ASTC 3715 на Windows SwiftShader LabCombine запустил один Combine из Bag. Штатный 12104 передал формулу 12, количество 1 и useunbind=false. Три привязанных 5000 сменились одним привязанным 5001 в том же слоте. Подсказка Lv.2 Crimson Stone показала PATK +35, а SQLite подтвердила новый GUID 8 и исходный расход. [До объединения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcombine-recipe.png) · [Результат](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcombine-crimson-lv2.png) · [Приёмка #172](https://github.com/CPiracy/PWMobile/issues/172). Маршрут выдачи Combine в Knapsack, серверные требования культивации, смешанные материалы, пакетный режим и наследование времени торговли требуют отдельных проверок. В Classic 1.7.6 `ProduceItem` тоже берёт материалы и продукт из серверной формулы, с отдельной проверкой платы рецепта. [Производство в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L14363-L14533)

## Фильтры Bag в исходном Global

8 декабря 2026 года исходный Global AppGallery 17990 на Conquest проверен на существующей гостевой роли после повторного входа. Одну и ту же сумку открывали без изменения предметов.

| Экран | Наблюдение |
| --- | --- |
| Bag → All | 14/40, в списке расходники, коробки и оружие. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-bag-filters/all.png) |
| Bag → Recent | 0/40 сразу после повторного входа. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-bag-filters/recent.png) |
| Knapsack | Отдельный раздел с 0/40. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-bag-filters/knapsack.png) |
| Bag → категория | Воронка открывает список категорий от All до Skill. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-bag-filters/categories.png) |
| Bag → EQPT | В отфильтрованном списке 4/40. Удержание Guardian P-Axe открывает сравнение с надетым оружием. Кнопка Source открывает четыре источника предмета. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-bag-filters/equipment-source.png) |

Для сравнения с исходным сервером остаётся заполнить `Recent` и `Knapsack` и сопоставить обновление вкладок с локальным профилем. [Тикет #49](https://github.com/CPiracy/PWMobile/issues/49)

### Покупка, применение и перенос в локальном профиле

8 декабря 2026 года Global AppGallery 17990 / ASTC 3715 открыл изолированный сервер `1f7835e` синтетической ролью FilterProbe. В All было 60/60 ячеек с расходником, материалами и сундуком. В Knapsack был отдельный привязанный Crimson Stone ×3. Такой же материал лежал отдельно в Bag и Depot. Recent показывал 0/60.

| Действие | Что показал клиент и что сохранил сервер |
| --- | --- |
| Открыть Bag и Knapsack | All показал Healing Pill, Crimson Stone, сундук и Tear Crystal. Knapsack показал только свою ячейку с Crimson Stone, 1/40. [All](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/all.png) · [Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/knapsack.png) |
| Применить Healing Pill | Последняя штука исчезла, All стало 59/60, HP поднялось с 10 до 49. Recent остался 0/60. [Подсказка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/pill.png) · [All после применения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/used.png) |
| Купить River Journey у Forger | Одна покупка за 50 серебра заполнила освободившуюся ячейку All. EQPT показал один предмет, Recent остался 0/60, хотя на оружии был значок New. [Покупка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/forge.png) · [EQPT](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/bought-eqpt.png) · [Recent](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/bought-recent.png) |
| Перенести оружие в Depot из EQPT | Касание единственного оружия переместило его в Depot с GUID 561. Выбранная вкладка EQPT осталась открыта с 0/60 и без выбранной строки. Два других стака Crimson Stone не изменились. Возврат восстановил тот же GUID в Bag. [Пустой EQPT](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/deposited.png) · [После возврата](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/returned.png) |
| Надеть возвращённое оружие из EQPT | Длинное нажатие открыло описание River Journey и действие Equip. После Equip подсказка закрылась, оружие появилось в слоте экипировки, EQPT снова стало 0/60. [Подсказка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/eqpt-tooltip.png) · [Экипировка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/lab-bag-filters-20261208/equipped.png) |

Этот прогон подтверждает выборку по отсеку и обновление EQPT для проверенных операций. Правило наполнения Recent после других источников предметов и заполненный Knapsack на исходном сервере остаются открытыми. [События стенда](screenshots/inventory/lab-bag-filters-20261208/events.ndjson) · [Приёмка #49](https://github.com/CPiracy/PWMobile/issues/49)

## Knapsack и Depot

### Оружие +1 и рецепт после повторного входа

9 декабря 2026 года в Windows `emulator-5580` роль CraftReentry уровня 17 вошла в Celestial Vale `93/1` на Global 17990 / ASTC 3715. Начальный авторский профиль экипировал Guardian P-Axe `96514` с GUID 1 и рангом усиления +1. Подсказка оружия показала +1 и Refining Stats PATK +37. В окне Stats видны HP 328/342, MP 132/132 и STR 10. [Характеристики до входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-20261209/before-stats.png) · [Оружие до входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-20261209/before-refine.png)

В сумке штатное **Healing Pill → Source → Alchemy** открыло рецепт `6000` на первом ранге. Один `12125` израсходовал пять Hoelen и пять AP. Остались пять Hoelen, шесть Healing Pill, 15 AP и 1200 серебра. [Рецепт до входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-20261209/before-recipe.png) · [SQLite перед выходом](screenshots/craft/reentry-20261209/before.json)

После **Settings → Characters** та же роль снова подтвердила сцену. В APK и SQLite сохранились GUID и усиление оружия, состав сумки, допуск к рецепту и первый ранг Alchemy. Рецепт повторно открыли из Healing Pill в сумке. HP, MP и STR совпали с первым входом. [Оружие](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-20261209/after-refine.png) · [Характеристики](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-20261209/after-stats.png) · [Сумка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-20261209/after-bag.png) · [Тот же рецепт](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-20261209/after-recipe.png) · [SQLite](screenshots/craft/reentry-20261209/after.json) · [События](screenshots/craft/reentry-20261209/events.ndjson)

В исходном прогоне Stats показывал PATK `0~0` на обоих входах при значении 120 в поле 39 сообщения `12432`. Ответ на открытие Stats `10333` формировался отдельно и не содержал границ диапазона. [#16](https://github.com/CPiracy/PWMobile/issues/16)

#### Итоговая физическая атака после входа

Во втором прогоне Global 17990 / ASTC 3715 на RTX `emulator-5676` роль CraftReentry изготовила пять Healing Pill штатной кнопкой. Запрос `12125` указал `6000/7000/1`. После Settings → Characters тот же персонаж снова подтвердил Celestial Vale `93/1`. Снимки SQLite до выхода и после входа совпали. Guardian P-Axe `96514` сохранил GUID 1 и ранг +1. Остались шесть Healing Pill, пять Hoelen, 15 AP, одно изготовление, 1200 серебра и Alchemy 1. Из подсказки Healing Pill повторно открылся тот же доступный рецепт. [SQLite](screenshots/craft/reentry-stats16-20261209/snapshots.json) · [Рецепт после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-stats16-20261209/materials-after.png) · [Оружие +1](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-stats16-20261209/after-refine.png)

Авторский сервер теперь передаёт обе границы рассчитанного диапазона в полях 67 и 68 вложенного `_ROLEVIEWINFO` ответа `10333`. Окно Stats подтвердило PATK `120 ~ 120` до выхода и после повторного входа. На обоих кадрах сохранились HP 328/342, Mana 132/132 и STR 10. Число 120 в авторском профиле складывается из основы 100 и прибавки надетого оружия 20. Подсказка Guardian P-Axe +1 отдельно показывает Refining Stats PATK +37. В сохранённой исходной записи Stats от 4 декабря (01:45:44.561 UTC) поля 17, 67 и 68 содержат 62, 18 и 24. На кадре Blademaster уровня 2 показано `80 ~ 86`. Для проверки вклада усиления в формулу оригинального сервера требуется сравнение до и после изменения ранга. [Stats до выхода](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-stats16-20261209/before-disconnect-stats.png) · [Stats после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/craft/reentry-stats16-20261209/after-stats.png) · [События стенда](screenshots/craft/reentry-stats16-20261209/reentry-wire.ndjson) · [Рендерер](screenshots/craft/reentry-stats16-20261209/renderer.txt) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

### Один цикл Combine со смешанными материалами

При включённом рецепте один локальный цикл Combine с выключенным `Non-bound only` расходует сначала привязанные материалы, затем обычные свободные. Внутри каждого вида действует порядок слотов. Результат привязывается, если израсходован хотя бы один привязанный материал. При включённом `Non-bound only` расходуются только свободные материалы, а результат остаётся свободным. Если свободных материалов недостаточно, сумка сохраняет прежний состав. TCP проверяет оба режима, повтор кадра и новый вход. Нативный прогон смешанных материалов и включённого режима ещё нужен. [TCP-проверка](../prototype/tests/game/test_global_game.py) · [#16](https://github.com/CPiracy/PWMobile/issues/16)

### Справка Knapsack на исходном Conquest

13 декабря в Global 17990 / ASTC 3718 гостевая роль 9-го уровня открыла Knapsack (0/40) и штатную справку. Она указывает, что подходящие материалы автоматически попадают в Knapsack при наличии места. Ручной перенос между Bag и Knapsack недоступен. Перенос между Knapsack и Depot предусмотрен.

[Справка на гостевом клиенте](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-bag-1213/knapsack-help.png) · [#95](https://github.com/CPiracy/PWMobile/issues/95). Экран подтверждает правило хранения в интерфейсе. Выбор назначения для конкретного входящего предмета и поведение заполненных отсеков в Conquest этим прогоном не проверялись.

### Подготовленный Knapsack после входа

На отдельной копии после перезапуска сервера и APK Global 17990 роль LabPotion
сохранила обычную Bag 3/60 и открыла Knapsack 1/40
с подготовленным привязанным Lv.1 Crimson Stone ×1. Сервер включил Knapsack через
`12035/1946`, отправил `11606` с ёмкостями 60 и 40 и `10408/packtype=0`
для предмета 5000 с GUID 7 на абсолютном индексе 60. SQLite хранит его в
отдельном отсеке. Три обычных стака и их GUID сохранились. Снимок создан из
подготовленной копии базы. Живая проверка размещения наград, сортировки
двух отсеков и переноса между Knapsack и Depot остаётся открытой.
[Обычная Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-bag-reentry.png) ·
Следующий прогон подтвердил штатный подбор второго Crimson Stone с увеличением старого стака и тем же GUID. [Подбор](inventory-ground-items.md#подбор-в-knapsack)

[Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-knapsack-crimson.png) ·
[Подсказка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-knapsack-crimson-tip.png)

В живом Global 17990 на LabCycle открывается отдельный раздел Knapsack. У этой роли видно 40 ячеек. В справке перечислены камни, элестоуны, материалы зачарования и гравировки, материалы глифов и связанные предметы преобразования. Подходящий предмет при получении сначала размещается в Knapsack при наличии места. Справка запрещает ручной перенос между Bag и Knapsack и разрешает перенос между Knapsack и Depot.

| Сценарий | Наблюдение | Кадр |
|---|---|---|
| Открытие Knapsack | Отдельный раздел с показателем `0/40`. | ![Пустой Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-knapsack.png?raw=true) |
| Проверка правил | Штатная справка описывает автоматически принимаемые материалы и связь с Depot. | ![Справка Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-knapsack-help.png?raw=true) |
| Нажатие Deposit на стенде | Пустой Knapsack остался открыт. Перенос предмета в Depot в этом прогоне не состоялся. | ![Окно после нажатия Deposit](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-knapsack-deposit.png?raw=true) |

В исходном APK `KitBagItem` варианта JD содержит 807 ID. Все 807 найдены в английской `CommonItem` из ASTC 3715. Допущенные пары `ClassID/SubClassID` имеют размеры `2/4` — 270, `2/5` — 205, `2/11` — 40, `2/13` — 58, `2/33` — 230 и `9/12` — 4. Lv.1 Crimson Stone `5000` есть в списке. Healing Pill `6000` и все 205 записей Sack класса `1/7` отсутствуют. Для сверки экспорта использованы `inspect_apk_content.py`, семейство `KitBagItem` и строки `CommonItem_JD.txt`. [Получение каталога APK](apk-content-inventory.md#воспроизведение)

`ItemPack.Type` задаёт Bag как 0, Depot как 3 и Knapsack как 9. Действия `CG_PUT_ITEM_STORAGEPACK` 10404 и `CG_TAKE_ITEM_STORAGEPACK` 12535 передают GUID предмета без параметра роли-получателя. Лимит доступа к переносному складу читается в `GC_MOVABLE_STORAGEPACK_INFO` 12565. В нём `OverDurTime` и признак добавления времени при использовании предмета. Записи активации `35009–35011` имеют имя `(Abandoned)` и `ScriptId = -1` в проверенном Global. Доступность из этих предметов в игре требует самостоятельной проверки.

В классическом PW 1.7.6 персональный переносной и общий склады хранятся отдельно. Сервер проверяет тип предмета, индексы ячеек и доступ при обмене между складом и рюкзаком. Условия общего склада в Global нужно подтвердить на двух ролях одного аккаунта и на отдельном аккаунте. [Переносной склад](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4110) · [Общий склад](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4169) · [Обмен слотов](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4323)

### Заполненные Bag и Knapsack

В TCP-профиле Crimson Stone 5000 идёт в Knapsack при наличии места. Healing Pill 6000 идёт в Bag. Если в Knapsack остаётся место только для одного камня, большой стак целиком занимает свободную ячейку Bag. После заполнения последнего места в Knapsack подбор обоих предметов возвращает отказ `12749`. Все 80 сохранённых ячеек подтверждены по позиции, GUID, привязке и количеству. Оба неподобранных предмета остаются на земле. [TCP-тесты](../prototype/tests/game/test_global_game.py) · [#95](https://github.com/CPiracy/PWMobile/issues/95)

`BackPackUtil.CanPutInKitBag` по `0x3B5AF90` проверяет открытость Knapsack. Фильтр `ItemFilterKitBagItem` по `0x4E20C64` использует список `KitBagItem`, где нет Sack. Нажатие предмета из Bag в `KnapsackWindow.Click_Item_BelongBackPack` по `0x32BEA54` открывает свойства. Отдельная ветка `Click_Item_BelongStoragePack` формирует `10404` для Depot. В этих ветках не найден запрос ручного переноса Bag → Knapsack. [Сохранённые попытки жестов](inventory-stack-actions.md#короткое-касание-стака-и-пустой-ячейки)

#### Живой подбор при заполнении обоих отсеков

9 декабря в Global AppGallery 17990 / ASTC 3715 на отдельном Windows AVD роль LabPotion уровня 17 вошла в Celestial Vale, сцена 93. Начальная подготовка оставила Bag `58/60` и Knapsack `40/40`, причём в первом стаке Knapsack было 998 из 999 камней. Три автоматических подбора отправили `10483` и получили успешный `12749`. [Начальная Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/before-bag.png) · [Снимки SQLite](screenshots/inventory/knapsack-capacity-20261209/states.json) · [Журнал выбранных сообщений](screenshots/inventory/knapsack-capacity-20261209/wire-evidence.ndjson)

| Подбор | Результат |
|---|---|
| Healing Pill `6000` ×9999 | Появился в Bag 0, Knapsack сохранился |
| Crimson Stone `5000` ×999 | Целый стак занял Bag 1, в первом стаке Knapsack остались 998. [Последняя ячейка Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/fallback-bag.png) |
| Crimson Stone `5000` ×1 | Первый стак Knapsack вырос до 999, Bag сохранилась. [Первый стак Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/boundary-knapsack.png) |
| `5000` ×1 и `6000` ×1 при двух полных отсеках | Интерфейс показал `Insufficient Bag space. Cannot get the item.`. Клиент не отправил запрос подбора для этих ID, оба дропа остались на земле. [Материал](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/refused-material-late.png) · [Расходник](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/refused-ordinary-hud.png) |

После повторного входа в сцену 93 совпали все 100 стаков и два дропа, включая GUID, привязку, позиции и количество. Затем в отдельном состоянии опыта освободили одну ячейку Knapsack. Перетаскивание Crimson Stone `5000` и неэкипированного Sack A `36179` на вкладку Knapsack оставило оба предмета в Bag. В окнах жестов видны только сообщения о доступности сеанса и сведениях достижения. После ручного открытия Knapsack ячейка осталась пустой, все 99 стаков совпали. Правило назначения выдачи `12535` на исходном сервере остаётся открытым. [Bag после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/reentry-bag.png) · [Knapsack после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/reentry-knapsack.png) · [Камень после жеста](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/drag-material-stays.png) · [Подсказка Sack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/drag-sack-tooltip.png) · [Sack остался в Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/drag-sack-stays.png) · [Пустая ячейка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/knapsack-capacity-20261209/drag-sack-empty.png) · [Критерии #95](https://github.com/CPiracy/PWMobile/issues/95)

### Быстрый Deposit в Global 17990

[Проверка сервера по TCP](../prototype/tests/game/test_quick_depot_tcp.py) охватывает выбор категории (11579), восстановление настроек после перезапуска (11057) и повторный Deposit (11541). В пределах доступа к банкиру переносятся подходящие целые стопки в свободные ячейки личного склада. Сохраняются идентификатор, количество и привязка. [Локальные тесты](../prototype/tests/game/test_quick_depot.py) проверяют ограничения. Для включения нужны обе таблицы StorageItemGroup и StorageItem рядом с CommonItem. Результат приёмки описан ниже.

#### Два клиента у банкира 15 декабря

В двух APK Global 17990, ASTC 3715 на RTX персонажи уровня 100 стояли в 1,5 м
от Bank Clerk 3419 в Archosaur City. Для проверки задали профиль из четырёх книг
и пяти порогов групп. Оба начали с четырёх занятых ячеек Bag.

| Персонаж | Выбрано в Deposit Settings | Depot после нажатия | Осталось в Bag |
| --- | --- | --- | --- |
| A | 2, Eid. Skill Book | 11003 ×1, 11006 ×2, GUID 1 и 2 | 11550 ×2, 12276 ×2 |
| B | 3, Phantom Beast Skill Book | 11550 ×2, 12276 ×2, GUID 7 и 8 | 11003 ×2, 11006 ×2 |

В обеих копиях через Speak → Open the Depot видны 2/40 на складе и 2/60
в сумке. В базе подтверждены позиции 0 и 1, прежние GUID, количества
и привязка. Повторный Deposit у A не изменил состав. В 18:44:05 МСК после
повторного выбора персонажей обе отметки восстановились. Отключение группы 2
у A оставило только отметку группы 3 у B. Это подтвердилось и после перезапуска.

#### Автоматические действия Sort 15 декабря

На тех же двух ролях без отмеченных категорий Sort у B сохранил оба предмета
802 и три фрагмента 130617. У A с одним флагом Silver Coins счёт вырос с 0 до
20 000, оба предмета 802 исчезли, три фрагмента остались. Баланс сохранился
после перезапуска.

Затем у B на уровне 179 включили только Artifact Shard. На тестовом профиле
артефакта 17 с Sync 3/3 и уровнем мира 365 в 18:52:15 МСК Sort заменил три
фрагмента 130617 на шесть единиц 9523. Обе монеты остались. В 18:52:24
повтор дал пустой список изменений. Это проверка запуска настраиваемого
рецепта кнопкой клиента. Выход рецепта выбран для теста.

После первого переноса тест выключает вторую группу и выдаёт ещё одну
стопку такого же предмета. Deposit с выключенными категориями сохраняет её
в Bag. Включение только режима совпадения с содержимым склада переносит новую
стопку в соседнюю ячейку с собственным GUID. Первая стопка на складе и зелье
в сумке остаются без изменений. Для этой проверки в профиле явно заданы
постоянный предмет и соответствие второй группе.

Если обеих таблиц нет, подготовьте их один раз в локальном каталоге данных предметов до запуска сервера. Из корня репозитория в окружении с UnityPy выполните

```sh
python experiments/prepare_global_depot.py --apk "$APK" --dump "$DUMP" --game-bag-data "$JD"
```

[Подготовка](../experiments/prepare_global_depot.py) сохраняет только числовые поля в StorageItemGroup_JD.txt и StorageItem_JD.txt. Если один файл уже существует, он останется без изменений и второй не добавится. Каталог остаётся вне Git. Передайте тот же путь в `--game-bag-data` вместе с `--game-depot-slots` и профилем сумки, включающим выбранные предметы.

15 декабря проверили категории Global 17990 AppGallery с CommonItem ASTC 3715. В локальном текстовом каталоге обеих таблиц StorageItem не оказалось. Для прогона прочитали из пакета только номера групп, пороги и соответствия предметов и передали их загрузчику через временные таблицы. Все 1476 позиций разрешают личное хранение. Healing Pill 6000 в эти категории не входит. Для проверки подходит книга 11006 из второй группы.

В четырёх независимых партиях до 400 позиций проверили по одной привязанной единице на ID с тестовой вместимостью склада 500. Настройка каждой группы отклонена на уровень ниже порога и принята на пороге. С сохранёнными настройками на уровне 1 перенеслись 660 и 95 книг, на 79 добавились 435 предметов дома, на 90 ещё 94 эликсира, на 100 последние 192 книги. На уровнях 78, 89 и 99 и при повторе на 100 новых переносов нет. Состав склада сравнивался по ID после каждого шага. Это проверка серверной фильтрации на реальном каталоге с искусственными стопками. Она не подтверждает доступ к кнопке или обновление интерфейса.

Наблюдения до реализации обработчика

На копии LabForger первого уровня в Tellus City использован Windows `emulator-5582`, Global AppGallery 17990 и ASTC 3715. Стенд передал временный срок переносного склада через `GC_MOVABLE_STORAGEPACK_INFO` 12565. В обычной Bag открылись два стака, включая четыре Healing Pill с GUID 3 и привязкой. Таблица `CommonItem[6000]` разрешает хранение (`IsCanStorage=1`).

Нажатие `Bag → Deposit` в 17:28:14 UTC отправило `CG_REQ_QUICK_STORAGEITEM` 11541 с пустым телом. Это соответствует `KnapsackWindow.OnClickQuickStorage` (`0x32C1548`) и сериализатору `0x4D63D68`. Справка `StrDictionary[46833]` связывает действие с включёнными категориями автопереноса и доступом к Depot. На стенде число занятых ячеек осталось `2/60`, в подсказке Healing Pill отображались `Use`, `Quick-Equip` и `Sell`. [Bag после Deposit](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-quick-deposit.png) · [Подсказка Healing Pill](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-quick-deposit-item.png)

### Вход в ручной Depot через Bank Clerk

`SceneNpc[710]` размещает Bank Clerk (`NpcAttr[3419]`) в Archosaur City, `SceneClass[6]`. Шаблон задаёт уровень 10, фракцию 1 и радиус диалога 2. Позиция NPC `(188.430, 300.040, 182.040)` совпала с поверхностью `Zc_Zulongcheng.poles`. Соседняя точка входа для лабораторной роли `(186.930, 300.010, 182.040)` также стоит на поверхности, в 1,50 единицы от NPC.

В `NpcDialog[381]` у NPC есть `Open the Depot` (`DIALOGID_STORAGEPACK_OPEN`). `OptionLogic.OnStoragePackOpen` (`0x4394A3C`) выставляет `ShowStoragePack` и открывает окно. `KnapsackWindow.Click_Item_BelongStoragePack` (`0x32BEC1C`) и `WareHouseWindow.OnClickStoragePackItem` (`0x32E8350`) формируют ручные запросы 10404 и 12535. `Item.CanStorage` (`0x4E06F20`) читает `CommonItem.IsCanStorage`. Сериализаторы `0x4181890` и `0x4182194` пишут только varint с тегом 1 и GUID стака.

Для приёмки нужно выбрать `Speak → Open the Depot`, нажать допустимый стак в Bag, затем выбрать его в Depot. В захвате сверить оба GUID, обновления контейнеров 0 и 3, количество, привязку и состояние после входа. При заполненном принимающем контейнере проверить ответ и сохранность исходного стака. В Classic 1.7.6 запросы этих направлений передают исходный слот, целевой слот и количество. Сервер проверяет доступ и ограничения склада и отвечает фактически перенесённым количеством. [Обмен в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4371-L4433)

#### Личный Depot на стенде

В Global 17990 на `emulator-5582` (SwiftShader) проверен личный Depot у Bank
Clerk (3419, Archosaur City, сцена 6). Тестовая роль прибыла диагностическим
переносом. `Speak` открыл меню из двух пунктов. `Farewell!` закрыл диалог,
а в следующем открытии `Open the Depot` показал пустое хранилище ёмкостью
25 ячеек. [Диалог](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-bank-clerk-dialog.png) ·
[После Farewell](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-bank-clerk-farewell.png)

Нажатие на Healing Pill в Bag перенесло весь стак из четырёх предметов в
Depot. Нажатие на этот стак в Depot вернуло его в Bag. Два события
`game_depot_transfer` зафиксировали противоположные направления и один
GUID 5. SQLite подтвердила количество четыре, признак привязки и ровно
один стак в каждом состоянии. Показ и перенос выполнены в одном подключении.
TCP-проверки отделяют две причины отказа. У банка попытка вывода из Depot при заполненной Bag оставила оба стака с прежними GUID, количеством и привязкой. После перезапуска клиент получил оба неизменённых слота. После ухода к NPC без банка два вывода также сохранили пустую Bag и исходный стак Depot. Следующее обращение у Bank Clerk вернуло тот же стак. Это правила локального профиля. Выбор назначения 12535 в исходном Global остаётся открытым. [TCP-тесты](../prototype/tests/game/test_global_game.py) · [#95](https://github.com/CPiracy/PWMobile/issues/95)
[Перенос](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-depot-deposited.png) ·
[Возврат](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labforger-depot-withdrawn.png)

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

Офлайн-корпус фиксирует общий формат запросов 10404 и 12535 с GUID `uint64` в поле 1. Приём запроса на локальном сервере также требует ровно один GUID. Фикстуры 10408 проверяют заполнение и очистку контейнера 3, а также возврат того же стака в Bag. [Схема](../experiments/protocol/global_17990_depot.proto) · [Запуск](../experiments/README.md#офлайн-проверка-protobuf-global-17990)

Для живого прогона откройте `Speak → Farewell!` и повторно `Speak → Open the Depot`.
Перенесите Healing Pill ×4, выйдите с предметом в Depot, войдите и верните
стак через окно Bank Clerk. Зафиксируйте кадры каждого состояния, оба запроса
и парные обновления паков. Затем повторите выдачу с Bag, заполненным другими
предметами. После отхода от Bank Clerk проверьте, как закрывается окно и
проходит ли запрос до закрытия.

#### Личный Depot при смене роли

В TCP-зонде две роли одного аккаунта и роль второго аккаунта положили разные стаки в одни и те же номера ячеек своего личного Depot. После перезапуска при смене первой роли на вторую в том же соединении сервер обновил слот 0 и очистил прежний слот 1. При возврате к первой роли её два стака появились снова. Второй аккаунт увидел и забрал только собственный стак через `12535`. В SQLite предметы первых двух ролей сохранили GUID, количество и привязку. Для общего склада остаётся отдельная проверка исходного Global. [Тикет #48](https://github.com/CPiracy/PWMobile/issues/48)

#### Depot в Conquest после смены роли

13 декабря 2026 года в исходном Global AppGallery 17990 / ASTC 3718 на Conquest проверили две роли одного гостевого аккаунта. У роли уровня 19 рядом с Bank Clerk в Archosaur City открыли **Speak → Open the Depot**. Одно касание привязанной стопки из четырёх предметов перенесло её в первую ячейку Depot 1.

| Шаг у владельца | Bag | Depot 1 | Количество в стопке |
|---|---|---|---|
| До переноса | 23/40 | 0/25 | 4 в Bag |
| После переноса | 22/40 | 1/25 | 4 в Depot |
| После входа другой ролью и возврата | 22/40 | 1/25 | 4 в Depot |
| После касания первой ячейки склада | 23/40 | 0/25 | 4 в Bag |

У второй роли уровня 4 в Tellus City в сумке нет вкладки Depot. Кнопка Deposit видна, нажатие даёт **The feature is not available yet**. Это отказ в доступе к функции до открытия содержимого. Для [#48](https://github.com/CPiracy/PWMobile/issues/48) остаётся проверить вторую роль с открытым складом у того же NPC. На этой паре нельзя различить личное и общее хранилища.

#### Общий склад локального аккаунта

Локальный HTTP-тест переносит непривязанный стак из сумки первой роли на склад аккаунта. После перезапуска обе роли владельца видят тот же стак, а роль другого аккаунта видит свой пустой склад. При конкурентном снятии стак возвращается ровно в одну сумку с прежним GUID и количеством. Повторный запуск подтверждает состояние обеих сумок. При заполнении приёмника или сбое записи исходный стак сохраняется. [Контракт локального API](../experiments/README.md#общий-склад-локального-аккаунта)

В ARM64 Global 17990 обычные ветки `EquipTipsButton.OnClickPutStoragePack`
(`0x367CE88`) и `OnClickTakeStoragePack` (`0x367D0DC`) формируют `10404` и
`12535` с одним `guid` типа `uint64`. В `WareHouseWindow` четыре вкладки Depot
передают индексы `0–3` в `SelectWardHouse` (`0x32EA1EC`). Эта ветка записывает
один тип `TYPE_STORAGEPACK = 3` в `0x32EA294`. `Update_StoragePack` читает
`PlayerData.StoragePack` (`0x3C3FCF8`) и берёт слоты по формуле
`25 × страница + позиция` в `0x32E807C`.

Отдельная вкладка усадьбы выбирает `TYPE_HOMEPACK = 6` в `0x32EA16C`.
`Update_HomePack` читает `PlayerData.HomePack` (`0x3C3FDA4`). Ветка помещения
проверяет доступность HomePack и пригодность предмета, затем выбирает
`11212 CG_PUT_ITEM_HOMEPACK`. `WareHouseWindow.OnClickHomePackItem` снимает
предмет через `12656 CG_TAKE_ITEM_HOMEPACK`. Среди этих веток нет выбора
области аккаунта. Серверное владение обычным Depot в исходном мире остаётся
открытым. Для проверки нужен один обычный стак и две роли одного аккаунта,
затем сравнение GUID, количества и видимости у роли другого аккаунта.
Источник ARM64 `libil2cpp.so`, SHA-256
`73e7165c0e4fd4f12fe324f46e025334ab12e031da2e4ce348c70afc8517b6bf`. [#48](https://github.com/CPiracy/PWMobile/issues/48)

Совмещённый тест держит на одной SQLite общий склад аккаунта и личный Depot. Две роли одного аккаунта и посторонняя роль кладут свои стаки в Depot. Перенос общего стака через HTTP сохраняет GUID и количество при смене роли. TCP `12535` отклоняет GUID общего склада и личный GUID другой роли. При двух одновременных запросах к общему складу один получает стак, а другой — HTTP 409. Тест обрывает соединение победителя после записи и до отправки ответа. После перезапуска победитель находит исходный GUID и весь стак в своей сумке, повтор снятия возвращает HTTP 409. Проигравшая роль забирает свой личный стак, остальные личные стаки и общий склад постороннего сохраняются. Для [#48](https://github.com/CPiracy/PWMobile/issues/48) принято [разделение по классике](self-hosted-acceptance.md#владение-складом-на-собственном-сервере). Отдельный вход в общий склад из штатного интерфейса Mobile не подтверждён. [Совмещённый тест](../prototype/tests/game/test_global_game.py)

##### Снятие после сбоя записи в сумку

Контрольный сбой вставки в `global_bag` вернул HTTP 503. Обе роли увидели исходный стак на общем складе, сумка получателя осталась пустой. После перезапуска проверка сняла стак один раз с прежним GUID и количеством, повтор вернул HTTP 409. Тест использует свой HTTP-стенд и временную SQLite.

```bash
cd experiments
uv run --directory ../prototype --locked python -B -m pytest -v tests/game/test_global_game.py::GlobalGameTest::test_account_storage_withdrawal_can_resume_after_bag_write_failure
```

#### Ручное помещение из Knapsack

В Global AppGallery 17990 / ASTC 3715 на Windows SwiftShader LabPotion открыл Depot через Bank Clerk в Archosaur City. После переключения Knapsack → Depot в правой панели появился один привязанный Crimson Stone. Штатный 10404 очистил pack 0 / slot 60 и положил 5000 в pack 3 / slot 0. GUID 7, привязка и количество сохранились. [Исходный Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-depot-from-knapsack.png) · [После переноса](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-depot-knapsack-deposited.png)

После остановки сервера и повторного входа тот же стак появился в Depot, а Knapsack был пуст. При выбранном представлении с пустым Knapsack нажатие на стак отправило 12535 с GUID 7. На том снимке сервер поместил стак в обычную Bag, pack 0 / slot 3, с прежней привязкой и количеством. В SQLite Depot и Knapsack стали пусты. Позднее [сравнение с Conquest](#возврат-crimson-stone-из-depot-в-knapsack) уточнило назначение. [Восстановленный Depot](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-depot-knapsack-reentry.png) · [Результат выдачи](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labpotion-depot-knapsack-withdraw-bag.png) · [Приёмка #95](https://github.com/CPiracy/PWMobile/issues/95)

`CommonItem[5000]` разрешает хранить Lv.1 Crimson Stone (`IsCanStorage=1`) и задаёт привязку и предел стака 999. Предмет также включён в `KitBagItem` JD. `Item.CanStorage` (`0x4E06F20`) проверяет признак хранения независимо от уровня применения предмета.

После `Speak → Open the Depot` у Bank Clerk выберите вкладку Knapsack и вернитесь к Depot. `KnapsackController.OnTabChange` (`0x32B75F0`, `0x32B7778–0x32B77B8`) сопоставляет вкладки `Knapsack_kitbag` и `Warehouse`, запоминает Knapsack и открывает склад с материалами в правой панели. В этом режиме `UpdateData_BackPackByFilter` (`0x32BE5B0`) назначает нажатию `Click_Item_BelongStoragePack` (`0x32BEC1C`, токен `0x0600C4A0`). Личная ветка проверяет допустимость предмета и отправляет `10404` с одним `uint64` GUID в поле 1 (`0x4181890`). [Вход через Bank Clerk](#вход-в-ручной-depot-через-bank-clerk)

Сервер очищает только исходную позицию сообщением `10408` с контейнером 0, индексом `размер Bag + слот Knapsack`, ID предмета −1 и `packdirty=0`. Второй `10408` с контейнером 3 ставит тот же стак в Depot. Тип 9 передаёт ёмкость Knapsack в `11606`. Для `10408` нативный `GetItemPack` (`0x3C3F4DC`) не возвращает отдельный пак типа 9. `10409` относится к `GC_GTEAM_SYNC_PRO_ORIENTATION`.

`GetBackPackIdxAndSize` (`0x4E2088C–0x4E208C4`) выделяет хвост Bag для Knapsack. Обработчик `10408` получает существующий объект по абсолютному индексу (`0x599C39C`) и передаёт его в `BuildFromProtoItem` (`0x599C434`). `set_DataID` (`0x4E09FA4`) меняет поле объекта, а `IsValid` (`0x4DFE514`) исключает отрицательный ID из списка отображаемых предметов. Физические позиции соседних стаков сохраняются.

TCP-тест проверяет перенос средних стаков из Bag и Knapsack, неизменные позиции и GUID соседей, отказ вне радиуса и сохранение обоих отсеков при полном Depot и повторном запросе. Перезапуск восстанавливает те же позиции, GUID, привязку и количество. Ошибка вставки отменяет списание. Если подготовленная база уже содержит этот GUID в двух отсеках, проверка отклоняет перенос до записи, а подключение остаётся открытым. В Classic 1.7.6 ручной перенос тоже проверяет доступ и доступность позиции назначения. Его запрос задаёт слоты и количество, а ответ сообщает фактически перенесённое количество. [Обмен в Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4371-L4433)

Критерий для Crimson Stone (5000) в [#95](https://github.com/CPiracy/PWMobile/issues/95)
требует подтвердить, куда идёт выдача 12535 при наличии места в Knapsack,
при полном Knapsack и при полном Bag. Перенос использует pack 0 для обоих
отсеков и pack 3 для личного Depot. Теперь в TCP Crimson Stone 5000 идёт
в Knapsack при наличии места, а контрольный 6000 — в Bag. Оба стака
сохраняют GUID, количество и привязку. Исходное поведение при заполненных
отсеках предстоит сверить. [Смешанный профиль](../prototype/tests/game/test_global_game.py)
· [Общий склад #48](https://github.com/CPiracy/PWMobile/issues/48).

##### Контроль обычного стака в исходном Global

Запрос `12535` передаёт серверу только GUID стака. В Global 17990 `WareHouseWindow.OnClickStoragePackItem` (`0x32E8350`) записывает GUID, а сериализатор `0x4182194` отправляет поле 1. В обратном направлении `GC_UPDATEITEM_Handler.ReceivePacket` (`0x599C0C0`) вызывает `GetItemPack` (`0x3C3F4DC`) по типу контейнера из `10408`. Клиент применяет назначение из ответа. Для проверки политики исходного сервера нужен возврат самого Crimson Stone из Depot с разной заполненностью отсеков. [Поля обновления](../experiments/protocol/global_17990_item_update.proto)

В AppGallery Global 17990 / ASTC 3718 гостевая роль 9-го уровня добралась до
Bank Clerk через Archosaur Outskirts. Метка `To [Archosaur City]` на карте
довела роль до южной точки Outskirts. Затем одноимённая строка в списке NPC
открыла переход в город. У Bank Clerk кнопка **Speak** открыла диалог,
а **Open the Depot** показала Depot 1 ёмкостью 25 и обычную Bag ёмкостью 40.
Гостевой вход и перенос проверены через штатный интерфейс.
[Диалог](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-depot-20261210/dialog.png) ·
[Пустой Depot](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-depot-20261210/before.png)

Касание стака из 108 предметов целиком перенесло его из Bag в Depot 1.
Счётчик Bag сменился с 14/40 на 13/40, Depot — с 0/25 на 1/25.
В Knapsack было 0/40. После перезапуска APK и обычного входа той же ролью
стак был на прежнем месте в Depot. Касание вернуло все 108 предметов в Bag,
а счётчики — к исходным 14/40 и 0/25. Роль ещё не получила Crimson Stone
5000. Выбор отсека и поведение при заполненных отсеках для 5000 остаются
критерием [#95](https://github.com/CPiracy/PWMobile/issues/95).
[Помещённый стак](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-depot-20261210/deposited.png) ·
[После перезапуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-depot-20261210/restored.png) ·
[Возврат в Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-depot-20261210/withdrawn.png)

В таблицах Global 17990 `CommonItem[5000].SourceId=30`. Строка
`ItemSource[30]` указывает на `ItemSourceLogic` 10, 14, 37 и 32: Market,
Redeem (Hero’s Order), Paperclip for Villa и Guild Quest. В штатном
гостевом Global / ASTC 3718 вкладка **Market → Soulstone** показала
Lv.1 Crimson Stone за 42 Silver Ingots. На этой роли баланс Silver Ingots
был нулевым. В повторной попытке 11 декабря на выделенном RTX штатный
гостевой вход остановился с `Your region is not supported (20024309)`.
В том прогоне предмет не получили. Позднее его сняли из оружия и
[проверили вывод у Bank Clerk](#возврат-crimson-stone-из-depot-в-knapsack).
[Список Soulstone](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/original-depot-20261210/crimson-market.png)

В декабрьском локальном контроле до правки вывод выбирал только Bag.
Четыре состояния SQLite подтвердили прежнее поведение при разной
заполненности обоих отсеков. Уровень и ёмкости в этом опыте были заданы
профилем стенда. Текущая [регрессия](#возврат-crimson-stone-из-depot-в-knapsack)
использует приоритет Knapsack для подходящего материала.

В сквозной регрессии роль после входа видит прежний Crimson Stone в Depot
и отходит от того же Bank Clerk. Запрос `12535` по видимому GUID сохраняет
Bag, Knapsack и оба места Depot. Тест сверяет сохранённую дальнюю позицию.
Возврат к NPC и повторный запрос возвращают исходный стак без смены GUID,
количества или привязки. Для заполненных отсеков исходное поведение
остаётся в [#95](https://github.com/CPiracy/PWMobile/issues/95).

### Выдача Amber Stone при полной Bag на Conquest

13 декабря 2026 года, US-098 Conquest, клиент 17990 / ASTC 3718. На гостевой роли в Knapsack лежал [один привязанный Lv.1 Amber Stone](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-amber.png). Перед проверкой [заполнили обычную сумку](ui-acceptance.md#покупка-при-заполненной-bag-на-conquest).

1. [Перенесли камень в Depot](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-placed.png). Справа выбрали [Bag 40/40](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-full.png). После нажатия на камень клиент показал [Removed, Depot 0/25, Bag 40/40](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-removed.png). В Knapsack [снова одна штука с привязкой](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-return.png).
2. Повторили [перенос](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-second.png) и [выдачу при открытом Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-direct.png). Слева 0/25, справа 1/40.
3. Для контроля [оставили в Depot обычный предмет из Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-food.png) и [забрали второй сундук Grand Opening](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-chest.png). При заполненной Bag выдача из Depot показала Insufficient Bag space. Cannot get the item. Это произошло и с [Bag справа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-denied.png), и с [Knapsack справа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-denied-again.png). Предмет остался в Depot. После освобождения одной ячейки [повторная выдача прошла](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1213/kit-retry.png).

В этом опыте выбранная вкладка не меняет результат. Подтверждена выдача Amber Stone при полной Bag и свободном Knapsack. Для Crimson Stone обе вкладки ранее были свободны. Заполнение самого Knapsack в оригинале ещё не проверено. Кадры не показывают GUID. [Матрица ёмкости на локальном сервере](../prototype/tests/game/test_global_game.py#L10674) · [#95](https://github.com/CPiracy/PWMobile/issues/95)

### Возврат Crimson Stone из Depot в Knapsack

13 декабря на исходном Conquest 17990 / ASTC 3718 гостевая роль сняла полученный в заданиях **Lv.1 Crimson Stone** через **Enhance → Soulstone → занятый слот → Unequip**. Клиент показал **Soulstone extracted**. Слот освободился, счётчик камней изменился с 0 на 1, серебро осталось 20 634. Снятый камень появился в Knapsack. Из **Inventory → Depot → Go** штатный маршрут привёл из Celestial Vale в Archosaur City к Bank Clerk. [Снятие](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/soulstone-extracted.png) · [Камень в Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/knapsack-after-extraction.png) · [Маршрут к банку](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/visit-banker.png)

У банкира **Open the Depot** показал пустой личный склад. При правой панели Knapsack клиент переложил один Crimson Stone из Knapsack в Depot: 2/40 → 1/40 и 0/25 → 1/25. Выдачу повторили с правыми панелями **Knapsack** и **Bag**. В обоих случаях Depot стал 0/25, Knapsack вернулся к 2/40 с одним Crimson Stone, основной Bag остался 20/40. Другой камень оставался на своём месте. Выбранная вкладка назначения не изменила. [Помещение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/stored.png) · [Вывод при открытом Knapsack](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/withdrawal-knapsack-panel.png) · [Вывод при открытой Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/withdrawal-bag-panel.png) · [Knapsack после второго вывода](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/knapsack-after-second.png)

Камень снова положили в Depot и завершили приложение. После нового запуска и входа на эту роль Bank Clerk открыл Depot 1 с тем же видимым камнем ×1. Третий вывод снова оставил Bag 20/40, опустошил Depot и вернул один красный камень в Knapsack. [Depot после перезапуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/depot-after-restart.png) · [Knapsack после вывода](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/depot-guest-1213/knapsack-after-restart.png)

Авторский сервер теперь выбирает целую свободную ячейку Knapsack для предмета из его каталога. Неподходящий предмет, отключённый или заполненный Knapsack оставляют прежний выбор Bag при наличии места. Перенос сохраняет количество, привязку и GUID. Сервер публикует очищенный слот Depot и фактическую ячейку получателя после записи. Синтетический TCP-прогон проверяет все четыре сочетания ёмкостей, отсутствие изменений при заполнении обоих отсеков, повтор снятия, прежний стак после перезапуска и отказ вне радиуса банкира. Матрица ёмкости и fallback при полном Knapsack проверены на авторском сервере. При проверке Crimson Stone на исходном Conquest оба отсека были свободны. [Amber Stone при полной Bag](#выдача-amber-stone-при-полной-bag-на-conquest) проверен отдельно. [Серверные тесты](../prototype/tests/game/test_global_game.py) · [#95](https://github.com/CPiracy/PWMobile/issues/95)

##### Четыре состояния после перезапуска

В [проверке ёмкости](../prototype/tests/game/test_global_game.py#L10667) каждая роль
прошла повторный вход после перезапуска сервера. Для всех занятых ячеек
сверены позиция, предмет, GUID, привязка и количество в сети и в базе.
Повтор снятия того же камня не изменил ни один из трёх контейнеров.

| Bag до снятия | Knapsack до снятия | Где остался камень после перезапуска |
|---|---|---|
| Есть место | Есть место | Knapsack |
| Заполнена | Есть место | Knapsack |
| Есть место | Заполнен | Bag |
| Заполнена | Заполнен | Depot |

Первую строку подтвердил и Guest. Остальные строки описывают локальный
профиль. В [классическом PW 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L4371-L4402)
операция уже получает ячейку назначения. По ней нельзя установить, как
Mobile выбирает запасной отсек без номера ячейки.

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
| Sack в Bag | Открыта Bag с четырьмя занятыми слотами. Sack A и Sack U видны в слотах 1 и 2 с нулевой нумерацией. [Состояние на сервере](screenshots/inventory/labcycle-container-fixture.json) | ![Два Sack в Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-sacks-in-bag.png?raw=true) |
| Та же роль в Knapsack | После смены вкладки отображается `0/40`. Выдача стенда помещала контрольные предметы в Bag. | ![Отдельный Knapsack у той же роли](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-sacks-knapsack.png?raw=true) |
| Sack A | В подсказке видны категория Sack, требование `Lv.109` и признак `Untradable`. | ![Sack A недоступен для торговли](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-sack-a.png?raw=true) |
| Sack U | В подсказке видны `Lv.109`, `Tradable` и кнопка `Post Item`. | ![Sack U с кнопкой выставления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/labcycle-sack-u.png?raw=true) |

Нажатие Post Item закрыло подсказку на стенде. Лот и переход владения не подтверждены. В нативном `EquipTipsButton.OnClickStall` по `0x367CCC8` есть проверка `Item.IsCanInStall`. При фактическом выставлении `CG_STALL_SELL` передаёт GUID предмета, тип, цену и количество. В исходной записи слота Sack U после нажатия сохранились GUID и количество.

### Граница поддержки KitPack в локальном сервере

В Global 17990 KitPack использует контейнер 4. Сериализаторы `11498` и `11788` передают GUID предмета как `uint64` в теге 1 и количество как `int32` в теге 2. `UnlockNewFunction[224]` задаёт уровень 109. Knapsack использует контейнер 9 и отдельный набор допустимых предметов.

В первом TCP-прогоне Sack A 36179 и Sack U 36224 пришли через `10408` в обычную Bag роли уровня 109. На команды экипировки, открытия, переноса и закрытия KitPack исходная версия локального сервера сохранила оба слота и продолжила отвечать на heartbeat. После рестарта слоты, GUID, привязка и количество совпали, экипировка осталась пуста. В исходном Global ещё требуется проверить допустимость вложения второго Sack. [Тикет #96](https://github.com/CPiracy/PWMobile/issues/96)

### Синтетический Sack через TCP

Клиент Global 17990 передаёт поля `packtype` и `packindex` из `10408`
в `PlayerData.GetItemPack` и `ItemPack.GetItem` напрямую
(`0x599C358–0x599C39C`). Тип 1 возвращает EquipPack (`0x3C3F53C–0x3C3F5DC`).
Интерфейс допуска Sack читает из того же EquipPack ячейку 14
(`0x418C544–0x418C554`).

В TCP-профиле с `native_sack_slot` роль уровня 109 надела пустой
авторский Sack по `11816`, сохранила его после рестарта и сняла по
`10657`. Событие `10408` показало ячейку 14 и прежние GUID, привязку
и количество. После второго рестарта оба Sack снова были в Bag. Открытие
KitPack, перенос содержимого и замена заполненного Sack остаются в приёмке
APK. [Профиль](../experiments/README.md#экипируемый-контейнер-локального-стенда) · [TCP-тест](../prototype/tests/game/test_global_game.py)

С флагами `native_sack_slot` и `advertise_kitpack` готовность роли теперь отправляет `11555` с её содержимым. Для заполненного Sack TCP подтвердил исходный GUID стака после рестарта без авторского запроса открытия. Запросы снятия и замены сохранили наполненный Sack. Переключение на роль без Sack очистило восемь клиентских позиций, а возврат восстановил прежнее содержимое. После переноса последнего стака пустой Sack снимается и возвращается в Bag. [Регрессия KitPack](../prototype/tests/game/test_global_game.py)

В ARM64 Global 17990 действие карточки `OnClickKitOperate` открывает KitPack, а `KitPackWindow.OnEnable` читает `PlayerKitPack`. Базовый `KitPack.BuildData` обрабатывает восемь позиций даже при `validCount=0` в `11555`. Штатный клиентский `11690` связан с действием **Enable** вложенного предмета, авторский запрос снимка с GUID Sack остаётся отдельной проверкой TCP.

#### Содержимое Sack после входа и переключения роли

10 декабря на Windows Global AppGallery 17990 / ASTC 3715 профиль уровня 109 отправил `12035[921]=1`, экипированный Sack A в `10408` и снимок `11555`. В карточке Sack клиент показал **Sack Capacity (1/2)** и подготовленный Lv.1 Attack Charm (6600). Для показа хватило снимка при входе. Штатное **Unequip** отправило `10657 {1:1}`. Sack остался экипирован, та же ячейка показала тот же Charm. [Карточка после попытки снятия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/kitpack-20261210/loaded.png)

Штатное переключение на вторую роль без Sack показало пустое место в Bag. Новый `11555` передал `validCount=0` и восемь пустых заблокированных позиций. Для полной приёмки нужны исходное поведение при заполненном Sack и штатная передача между владельцами. [Вторая роль](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/inventory/kitpack-20261210/empty-role.png) · [Пакеты](screenshots/inventory/kitpack-20261210/events.ndjson)

### Выдача из KitPack через TCP

В AppGallery Global 17990 конструктор KitPack выделяет 8 ячеек
контейнера 4. Снимок `11555` передаёт `validCount` в теге 1, предметы
по порядку ячеек в теге 2 и признаки блокировки в теге 3. Клиент читает
признак напрямую, поэтому `true` означает заблокированную ячейку.
Вывод следует из конструктора `0x418C928`, записи `0x4881CC0` и `IsLock`
по `0x418C370`. `11690` открывает KitPack по GUID экипированного Sack.

На локальном профиле с двумя доступными ячейками сервер отдаёт снимок из
восьми позиций, включая пустые и заблокированные. `11498` переносит целый
стак из Bag в KitPack, `11788` возвращает его в первую свободную ячейку
Bag. GUID, привязка и количество сохраняются. После каждого переноса
сервер отправляет `10408` и обновлённый `11555`.

TCP-тест надевает Sack штатной командой `11816`, проверяет пустой KitPack,
затем помещает и возвращает один стак. Проверены запрос без экипированного
Sack, чужой GUID контейнера, попытки вложить надетый или запасной Sack,
запрос на часть стака, откат при отказе записи в KitPack, повтор и новый
вход. Это правила авторского профиля. Показ окна и правила вложения,
частичного перемещения и смены владельца в исходном APK остаются открытыми.
[TCP-тест](../prototype/tests/game/test_global_game.py)

### Штатное окно Sack на локальном RTX

12 декабря в Global AppGallery 17990 / ASTC 3715 роль уровня 109
с `12035[921]=1` надела из Bag первый Sack A 36179 по `11816`.
**Deliver** на карточке экипированного Sack открыл окно **Sack**.
В списке **Deliver Material** отображался Lv.1 Attack Charm 6600.
Второй Sack A остался в Bag и отсутствовал среди кандидатов.

**Place** передал `11498 {1:6,2:1}`. Вместимость изменилась с
0/2 до 1/2, GUID 6 остался связан с Sack GUID 4. **Unequip**
передал `10657 {1:4}` и оставил заполненный Sack экипированным.
После перезапуска клиента и входа той же роли карточка показала тот
же Charm и 1/2. **Remove** передал `11788 {1:6,2:1}` и вернул
Charm в Bag. Следующее **Unequip** сняло пустой Sack. В SQLite
остались два отдельных Sack GUID 4 и 5 и Charm GUID 6, все
привязаны, количество каждой записи равно 1.

В исполняемом AppGallery 17990 `KitPackWindow.UpdateConvoPack`
(`0x308A3B0`) допускает в список только `IsConvoItem`
(`0x418AC5C`, класс 5/8 и запись `ConvoAttr`) или `IsXianDanItem`
(`0x418AD40`, класс 5/6 и запись `XianDanAttr`). Sack класса
1/7 отсекается. Для карточки предмета `InitOperateList`
(`0x36B42E0`) скрывает действие `KitPut` через
`IsShowPutConvoOperate` (`0x418BB74`). Та же цепочка для
допустимого предмета отправляет `11498` из `OnPutKitBindOk`
(`0x418B5F0`). Сохранённый IFix совпал с `Update.info` ASTC 3715,
в трёх привязках этих методов нет. Проверка передачи разным
владельцам и живое исходное наблюдение остаются отдельными.
[Профиль](../experiments/README.md#экипируемый-контейнер-локального-стенда) ·
[TCP-отказ снятия и замены](../prototype/tests/game/test_global_game.py#L9310) ·
[TCP-перенос и восстановление](../prototype/tests/game/test_global_game.py#L9396) ·
[#96](https://github.com/CPiracy/PWMobile/issues/96)

## Проверки вложения и передачи

Для Knapsack ограничение подтверждено таблицей `KitBagItem` Global 17990 и справкой APK о ручном переносе из Bag. Все 205 Sack отсутствуют в списке допустимых предметов Knapsack. Для v0.1 владелец проекта исключил вложение Sack в Sack. Проверки в штатном клиенте на локальном мире и по TCP достаточны. Поведение исходного сервера отдельно не подтверждено. [Knapsack #95](https://github.com/CPiracy/PWMobile/issues/95) · [Sack и KitPack #96](https://github.com/CPiracy/PWMobile/issues/96)

| Маршрут | Критерий |
|---|---|
| Получение и Knapsack | С одним ID из `KitBagItem` и одним контрольным предметом проверить выбор отсека, поведение при полном Knapsack и полном Bag, отказ ручного переноса Bag → Knapsack и состояние после входа. При попытке ручного переноса Sack проверить ожидаемый отказ и состояние слотов в обоих отсеках. |
| Knapsack ↔ Depot | Перенести допустимый стак туда и обратно, включая полный принимающий отсек и частичное количество, если интерфейс его разрешает. Сверить GUID, количество, признак привязки и состояние после разрыва. Отдельно проверить права общего склада. |
| Ячейки Sack | В [профиле уровня 109](#штатное-окно-sack-на-локальном-rtx) второй Sack исключён из списка. После отказа снять заполненный Sack и повторного входа сохранились оба Sack и Charm. TCP покрывает также отказ замены. |
| Передача Sack | На допустимых маршрутах сравнить пустой Sack, Sack со связанными ячейками и привязанный Sack. Проверить состояния отправителя и получателя после согласованной сделки, отмены и повторного входа. На продажу допускается только пустой непривязанный Sack разрешённого типа. Скрывать заполненный в списке, отклонять попытку до списания комиссии, ничего не вынимать. Показывать только подходящее штатное сообщение, если оно есть. |

### Передача пустого Sack U через две витрины

На двух локальных аккаунтах в [регрессии](../prototype/tests/game/test_sack_trade.py)
у продавца есть надетый Sack U 36224 с двумя единицами 6600 и второй,
привязанный экземпляр. Для обоих отказ на World Auction и Riverside
оставил без изменений полную базу, включая содержимое, квоту и кошельки.
Перед продажей владелец вручную вынул материалы и снял сумку.

На обоих маршрутах возврат после отмены и доставка покупателю идут
письмом. Повтор отмены, повтор покупки после открытия базы заново и
повтор получения вложения не создают дубликатов. После отмены и покупки
владелец получает пустую непривязанную сумку с исходным GUID. Её можно
выставить повторно. При совпадении GUID с предметом в хранилище
получение отклоняется, письмо остаётся доступным. Для старых незабранных
писем GUID восстанавливается по сохранившейся записи передачи.
Прямое письмо от персонажа также сохраняет GUID пустой сумки.

На [торгах со ставками](../prototype/tests/game/test_sack_trade.py) этот же экземпляр
возвращается без ставок и после повторного выставления переходит победителю.
В обоих случаях база открывалась заново до завершения торгов. У старых лотов
со ставками, созданных до сохранения GUID, известен только тип предмета.
Восстановить прошлый идентификатор для них нельзя.

При тестовом запрете перепродажи на 60 секунд после покупки в Riverside
обе формы аукциона отказали на секунде 59 и допустили предмет на секунде 60.
Отказ при создании лота со ставками сохранил базу без изменений. После отмены
у нового владельца остался исходный GUID. По умолчанию задержка равна нулю. У продавца
сохранились прежние GUID, количества и привязки материалов и запасного Sack.
Это проверка серверных операций. Экран самой продажи в двух APK не проверен.

Обычный склад и общий склад отслеживаются в [#48](https://github.com/CPiracy/PWMobile/issues/48), прямой обмен в [#57](https://github.com/CPiracy/PWMobile/issues/57), лавка и аукцион в [#18](https://github.com/CPiracy/PWMobile/issues/18), почта в [#20](https://github.com/CPiracy/PWMobile/issues/20). В классическом PW 1.7.6 торговля завершается отдельным переходом и сверкой результата у участников. [Завершение сделки в классике](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/playertrade.cpp#L434)
