# Дополнительные ветки развития персонажа Global

Сверен Global AppGallery 1.799.0 (17990), ARM64. Для самостоятельного сценария сопоставлены экран или действие, таблицы и сообщения изменения либо синхронизации состояния. Доступность каждого пути в выбранном мире, значения и допуск требуется подтвердить в APK. [Контрольная сборка и воспроизведение](apk-content-inventory.md) · [Реестр приёмки](apk-content-coverage.md)

## Поздние ветки развития

| Ветка | Экран и ресурсы | Серверное состояние и действие | Приёмка |
|---|---|---|---|
| Starplate | `UIAstrolabeMain`, `AstrolabeMng`, `roleview/astrolabe/astrolabe_main.data`. `AstrolabeStar`, `AstrolabePersonal`, `AstrolabeDestiny` и `AstrolabeMainSkillResource`. EN 182132 и 182143 | `CG_ASTROLABE_OP` 10309 и `GC_SYNC_ASTROLABE` 11980 | Проверить открытие постоянного экрана, изменение звезды, затраты, выбранные эффекты и сохранение. Одноимённое временное событие имеет собственную доступность. |
| Constellation | `RoleViewWindow.ShowPlanetTab`, `PlanetRootController`, `roleview/planet/planetroot.data`. `Planet`, `PlanetSlot`, `PlanetLevelUp` и группы значений атрибутов. EN 182633–182642 | `CG_PLANETSLOT_LEVELUP` 12411, `CG_PLANETSLOT_RECAST` 12493, `CG_PLANETSLOT_RECAST_REPLACEATTR` 12905, `GC_PLANETSLOT_LEVELUP_RESULT` 10444 и `GC_RET_LASTRECAST_PLANETSLOT` 10621. Состояние синхронизируется через `GC_SYNC_PlANETINFO` 11138 | Проверить улучшение слота, предварительный исход и подтверждение замены. Сверить расход, эффекты и состояние после входа. |
| XiuZhen (Cultivation) | `UIXiuZhenController`, `XiuZhenInterface`, `XiuZhenLevel`, `XiuZhenLevelUp`, `MisXiuZhenLevelUp` и `XiuZhenPractice` | `CG_XIUZHEN_INCREASE` 12692, `CG_UPGRADE_PRACTICE_REQUEST` 11710 и `GC_UPGRADE_PRACTICE_RESPONSE` 10377. `GC_SYN_ATTR` и `GC_BROADCAST_ATTR` содержат `XiuZhenLevel` и `XiuZhenCamp` | Сверить доступ по этапу, подземелью и практике, успешный и неуспешный прорыв, выдачу награды и отображаемые параметры. |
| Secret Manuals и меридианы | `XinFaController`, `XinFaJingMaiController`, `xinfa/xinfaroot.data`. `XinFaBase`, `XinFaConsume`, `XinFaJingMaiSlotAttr` и `XinFaJingMaiSlotRelation`. EN 201935 и 201954 | `CG_XINFA_OPERATE` 12836, `GC_XINFA_OPERATE_RET` 11963, `GC_XINFA_SYNC_DATA` 10236, `CG_REQ_XINFAJINGMAI_ACTIVE` 12272. В `_XINFA_MIJI` есть `jingmaiSlots` | Проверить доступность по флагам профиля, получение и улучшение рукописи, активацию узла по связи и расходу, эффект и сохранение. |
| Artifacts | `GodWeaponController`, `shenqi/shenqi_root.data`, `GodWeaponBase`, `GodWeaponAttr` и `GodWeaponBaseAttr` | `CG_GODWEAPON_CONCRETE` 12010, `CG_GODWEAPON_EQUIP` 12688, `CG_GODWEAPON_BASE_LEVALUP` 12503 и `GC_SYNC_GODWEAPON_DATA` 12789 | Проверить получение, экипировку, развитие и замену. Сверить условие, материал, итоговые эффекты и сохранённое состояние. |
| Fate Chart и Fate Charms | `FazeController`, `RoleViewWindow.ShowFazeRoot`, `FaZeBase`, `FaZeLevelUp` и `FaZeResonance` | `CG_FAZE_OPT` 10134, `CG_FAZE_LEVELUP` 11331 и `GC_SYNC_FAZE_INFO` 10525 | Проверить доступ, наборы, развитие и влияние чар на роль. Зависимые эффекты перепроверить с применимым Phantom Beast и после повторного входа. |

| Guild Training | `GuildAdditionLevelUpLogic` и `GuildAddition`, `GuildAdditionType`, `GuildAdditionLevel`, `GuildAdditionLevelMax` | `CG_REQ_GUILD_ADDITION_LEVELUP` 12639, `CG_REQ_SET_GUILD_ADDITION` 11291 и `GC_RET_GUILD_ADDITION` 10152. Флаг `IsOpenGuildAddition` | Проверить личное повышение за Contribution и серебро, лимит зала, недостаток одной валюты, полученный эффект и переход в гильдию с другим лимитом. |
| Карточные формации | `SkillRootController.ShowCardUI`, `UICardRoot`, `UICardAssembly`, `card/card_root.data`. `CardBase`, `CardExp`, `CardLvUpAttr`, `CardRankUpAttr` и `CardResonanceInfo` | `CG_CARD_REQOP` 10498, `GC_CARD_RETOP` 10890, `GC_SYNC_CARD` 11656. В состоянии есть `cardInfos`, `battleArray` и `activeBattleArrIdx` | Вставить карту в формацию, проверить рост или ранг, резонанс, смену активной формации, расход, отказ и повторный вход. |

Sacred Book использует `TianshuBase` и имеет отдельную приёмку. Книги умений спутников подтверждены в `FairySkillBase` и `EidolonSkillBase`. Обычные уровни и умения образуют базовый цикл развития. [Дополнительные действия HUD](ui-acceptance.md#витрины-полёт-и-дополнительные-действия) · [Базовая прогрессия](progression.md)

### Допуск и недельный счётчик Star Devour

Для настроенного `--game-starplate` сервер публикует `IsOpenAstrolabe`
в поле 1281 пакета `12035`. Клиент проверяет `UnlockNewFunction[166]`
с порогом 115 в Global JD. Moon Starplate (37799) допускается как
привязанный предмет в слоте 16. Профиль с `weekly_limit` сообщает
предел `AstrolabeExpItemMax` полем 1280. Профиль без квоты это поле
не отправляет.

В Global 17990 тег `0x18` пакета `11980` записывает поле `weekeatcnt`
(`0x4804EB4–0x4804ED0`). `AstrolabeMng.UpdateData` сохраняет значение в
`m_WeekEatCnt` на `0x3DDF138`. `InitEatCnt` показывает использованное
число и предел `AstrolabeExpItemMax`. `CheckEat` прекращает кормление,
когда использованное число достигает предела (`0x3DE78D0`).

В профиле с `weekly_limit` поле 3 теперь отражает уже использованное
число. TCP-тест проверяет значения 1 и 2 после кормлений, 2 после нового
входа и 0 в начале следующей недели до первого кормления. Это проверка
авторского окна с понедельника UTC. Значение предела, момент штатного
сброса и показ счётчика в APK остаются открытыми.
[TCP-сценарий](../experiments/test_global_game.py) · [Приёмка #84](https://github.com/CPiracy/PWMobile/issues/84)

В стартовой таблице `AstrolabeStar` JD идентификаторы 1–5 соответствуют
True Stars, а 6–10 — Heavenly Stars. У пяти True Stars порог навыка 20
и два материала Starcore (2100) и Starcore II (2105), которые дают 40 и
400 опыта. У Heavenly Stars
в таблице этих материалов нет. EN 182467 и 182468 подписывают вкладки
Star Devour и Stargaze постоянного экрана. Отдельное событие Atlas имеет
свои строки EN 22320 и 42354 и собственный лимит.

### Накопительный опыт Star Devour

Global 17990 отображает разность между полученным опытом и накопительным
порогом текущего уровня. У True Star Metal уровня 20 порог равен 9850,
для следующего уровня требуется ещё 1350. Профиль с фиксированным
уровнем указывает `experience_feed.initial_exp: 9850`. Это поле меняет
снимок `11980`. В SQLite остаётся отдельно начисленный опыт. При двух
подачах Starcore на проводе `9850 → 9890 → 9930`, в базе `0 → 40 → 80`.
Третья подача на той же неделе сохраняет остаток и опыт.
[Реализация и регрессии](../experiments/test_global_game.py) · [#84](https://github.com/CPiracy/PWMobile/issues/84)

### Повышение Balance через Stargaze

В Global 17990 кнопка **Upgrade** для внешней звезды Balance отправляет
`10309 {1:6,2:1,3:0}`. Строка JD `AstrolabeDestiny[6002]` для уровня 2
требует Metal и Wood уровня 2 и один Five-Colored Stone (`2110`).
Авторский флаг `balance_upgrade` включает переход с уровня 1 на 2.
После списания сервер отправляет `11980[5]=1` и сохранённый уровень.
Боевой рейтинг в снимке остаётся 0. Отступление от уровня, нехватка
материала и сбой записи проверяются тем же тестом, что и новый вход.
[Серверный тест](../experiments/test_global_game.py) · [#84](https://github.com/CPiracy/PWMobile/issues/84)

### Star Devour и Stargaze в штатном Global

12 декабря роль уровня 115 экипировала Moon Starplate из Bag. Клиент
отправил `11816`, сервер подтвердил слот 16. **Stats → Moon Starplate →
Star Devour** показал пять True Stars. Два кормления True Star Metal
отправили по одному `10309` с действием 0. `11980[3]` вырос `0 → 1 → 2`.
Третье нажатие остановилось до запроса. После перезапуска на той же
роли остались пластина, 80 опыта и один из трёх Starcore. Профиль с
накопительным порогом показал **80/1350**.

Через **Select Trait → Enable** владелец выбрал **Earth>Metal**.
После нового входа экран сохранил активный эффект и его описание.
[Пересчёт характеристик](#earthmetal-в-характеристиках-и-сравнение-с-классическим-pw)

При заполненных записях пяти Heavenly Stars вкладка **Stargaze**
показала их имена и уровни. У Life отсутствовал требуемый Water Lv.2,
поэтому Upgrade не отправил запрос. У Balance были выполнены условия
Metal и Wood. Один `10309 {1:6,2:1,3:0}` повысил Balance с 1 до 2,
списал один Five-Colored Stone из двух и дал `11980[5]=1`.
После повторного нажатия строка Balance 2, расход и Star Devour
остались прежними. Повторный запуск с повышенным Balance проверен
по TCP. Недельный предел 2 и подготовленные уровни принадлежат
авторскому профилю. [TCP-сценарии](../experiments/test_global_game.py) · [#84](https://github.com/CPiracy/PWMobile/issues/84)

### Earth>Metal в характеристиках и сравнение с классическим PW

12 декабря в штатном Global 17990 / ASTC 3715 роль с Moon Starplate
`37799` и True Star Metal уровня 20 открыла **Stats → Details**.
Исходный слот Constellation давал Earth ATK 290 при Metal ATK 0.
**Starplate → Select Trait → Earth>Metal → Enable → Confirm** отправил
`10309 {1:1,2:2,3:0}`. `11980[4]=1` подтвердил выбор. Следующий
`12356 → 10333` показал те же числа, что экран **Base Stats**.
Earth ATK изменился с 290 на 261, Metal ATK с 0 на 29. После перезапуска
сервера и повторного входа **Details** показал 261 и 29. Кнопка
**Disable** восстановила Earth ATK 290 и Metal ATK 0. Указанные 10%
взяты из `LevelValue[1200]` для уровня 20. Отказы без экипировки и
для звезды ниже порога проверены по TCP. Остальные ранги и округление
дробной доли требуют отдельных данных.
[Тест эффекта](../experiments/test_global_starplate_element.py)

В классическом PW 1.7.6 астролябия хранит дополнения в экземпляре
предмета. `OnActivate` применяет их через `addon_manager`,
`OnDeactivate` снимает. Коэффициент `GetAddonRatio` использует уровень
астролябии и aptitude соответствующей позиции. В наблюдаемом Mobile
экипировка открывает выбор одной Wuxing Trait, а сервер вычисляет её
из надетой пластины и сохранённой характеристики Constellation.
[Активация в классическом PW](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_astrolabe.cpp#L181-L206) · [Коэффициент](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_astrolabe.cpp#L240-L259)

### Расход серебра при повышении Sacred Book

В Global 17990 контроллер повышения берёт цену следующего ранга из
`TianshuAttr` и вызывает `Pay` перед отправкой `12604`. Для Resolve
(8000) `TianshuAttr[12]` задаёт два Ancient Scroll (8108) и 1000
серебра. Авторский профиль `upgrade.silver_cost` позволяет проверить
ту же цену. Сервер фиксирует оба списания и новый ранг в одной
транзакции, а после успешной записи публикует остаток в `12432`.
TCP проверяет отказ при 999 серебра, откат, повтор и новый вход.
Показ цены и результата в штатном клиенте остаётся в приёмке.
[TCP-проверка](../experiments/test_global_sacred_book_upgrade.py) · [#77](https://github.com/CPiracy/PWMobile/issues/77)

### Допуск к Artifacts и Sync

В Global 17990 `12035` передаёт `IsOpenGodWeapon` полем 942 и
`IsOpenGodWeaponCoord` полем 957. Клиент дополнительно проверяет
`UnlockNewFunction[124]` на уровне 79 и `[183]` на уровне 119.
Сервер объявляет Artifacts для настроенного Pack, Sync при наличии
артефакта с настроенным `initial_sync_level`. TCP сравнивает обычный
вход, профиль Pack и Pack с Sync, включая повторный вход.
Показ вкладок, цену и изменение характеристик нужно сверить в APK.
[TCP-проверка](../experiments/test_global_artifact_sync.py) · [#88](https://github.com/CPiracy/PWMobile/issues/88)

## Вход в испытание XiuZhen

В Global AppGallery 17990 запрос `12692 CG_XIUZHEN_INCREASE` содержит одно поле `1 int32 nXiuZhenLevel`. ARM64-сериализатор пишет ключ `08` на `0x45F70C0`. `OnClickGoToIncreaseXiuZhenCopyScene` берёт ID следующей ступени на `0x583C7E0`, записывает его на `0x583C7F4` и отправляет пакет на `0x583C808`. Перед отправкой `OnXiuZhenIncreaseLevel` проверяет текущую сцену и допуск. `CanIncreaseXiuZhenLevel_2` может показать уведомление через `CentreNotice` на `0x583BF40`.

Обычный `10954 GC_ENTER_SCENE` назначает сцену. Его обработчик на `0x58CF284` обновляет экземпляр и запускает загрузку. Статус прохождения приходит через `11994 GC_UPDATE_XIUZHEN_COPYSCENE_DATA`, который обновляет состояние испытания и интерфейс. Синхронизация `12432 GC_SYN_ATTR` обновляет `XiuZhenLev` в поле 43 и `XiuZhenLevel` в поле 126 через разные сеттеры. В сохранённых сессиях есть исходные снимки значений. Ответ исходного сервера на `12692`, порядок обновлений после победы и форма серверного отказа ещё требуют живого наблюдения. [Пакет назначения сцены](map-destinations.md)

Прорыв практики использует `10393 CG_XIUZHEN_PRACTICE_BREAK` и `12955 GC_XIUZHEN_PRACTICE_BREAK_OP_RESULT`. В ответе поля 1–4 передают `XiuZhenLevel`, `OpType`, `Ret` и `XiuZhenPracticeId` соответственно. Обработчик на `0x59BAD50` показывает эффект прорыва при `OpType=2` и `Ret=0`, если открыт узел практики. При ненулевом `Ret` обработчик этой ветки завершает работу до вызова эффекта.

## Условия получения артефакта на Conquest

13 декабря 2026 года, Global 17990 / ASTC 3718. С гостевого персонажа 20-го уровня кнопка Artifact открывает [Seven Sacred Treasures](screenshots/conquest-1213/artifact-start.png). По [справке](screenshots/conquest-1213/artifact-help.png) нужно получить все семь наград за сертификаты. Итоговый артефакт зависит от класса. Счётчики в строках различаются.

| Сертификат | Цель в интерфейсе | Прогресс | Проверенное ограничение |
|---|---|---|---|
| Strength | Paperclip for Villa | 0/7 | Уровень 25 |
| Wisdom | 100 Affection с двумя друзьями | 0/1 | Взаимодействие с друзьями не проверяли |
| Courage | Divine Valley | 0/4 | [Уровень 30, указан интервал 12:00–12:45](screenshots/conquest-1213/artifact-valley.png) |
| Speed | Monster Massacre ×10 | 0/2 | Уровень 30 |
| Endurance | Stone of Madness | 0/7 | Уровень 40 |
| Technique | Cultivation Run | 0/10 | Уровень 29 |
| Valor | Dusk: Eventide | 0/2 | Порог не установлен |

У Strength нажатие на [сундук](screenshots/conquest-1213/artifact-preview.png) показывает содержимое Strength Pack. [Значок сертификата](screenshots/conquest-1213/artifact-path.png) ведёт к [списку Daily](screenshots/conquest-1213/artifact-events.png) с [порогами допуска](screenshots/conquest-1213/artifact-gates.png). В [карточке Paperclip for Villa](screenshots/conquest-1213/artifact-paperclip.png) указаны одиночный режим и сброс в 04:00. На уровне 20 нажатие Go дало [отказ](screenshots/conquest-1213/artifact-denied.png).

На уровне 25 гость запустил Paperclip for Villa и [завершил десять обменов](ui-acceptance.md#награда-celestial-guidance-за-paperclip). На уровне 43 в Seven Sacred Treasures [Strength стал 1/7](screenshots/conquest-1213/div25-strength.png), остальные шесть целей остались на нуле. После смены персонажа и нового входа [сохранился 1/7](screenshots/conquest-1213/div25-strength-reentry.png). Таким образом, для проверенной цепочки в Daily засчитали десять обменов, а для Strength одно выполнение события. Отдельно в Celestial Guidance получили три Mirage Stone. Момент изменения Strength внутри цепочки не фиксировали.

Подтверждён первый шаг Strength. Получение артефакта, влияние на BR и рост Pact или Sync требуют отдельной проверки. Для этой проверки в [#88](https://github.com/CPiracy/PWMobile/issues/88) достаточно персонажа с уже открытым артефактом и материалами.

## Проверенные серверные профили

| Действие | Авторский профиль и проверка | Остаётся в приёмке |
|---|---|---|
| Войти в испытание XiuZhen | `--game-cultivation` связывает ступень из `12692` с принятым заданием и использует существующее назначение копии сцены. Проверены отказы, подтверждение входа, выход и повторный вход. [TCP-тест](../experiments/test_authored_cultivation.py) | Штатный допуск, завершение испытания, изменение ступени, экран исхода и награда. |
| Повысить узел практики | `--game-practice` принимает `11710`, сохраняет расход серебра и ранг вместе, отправляет `10377` и восстанавливает `11515` при входе. Проверены отказ, откат и общий бонус удачи. [TCP-тесты](../experiments/test_global_practice.py) | Условия исходного прорыва, выдача наград, исходный бонус. |
| Активировать книгу | При непустом `--game-sacred-books` сервер включает штатный вход полем `12035[1461]`. Пустой профиль сохраняет прежний конфиг. Профиль сопоставляет уже выданный предмет Bag и ID книги: `11657` сохраняет первый ранг, `12638` возвращает и восстанавливает активные пары. В авторском профиле бонус складывается с титулом и практикой. [TCP-тесты](../experiments/test_global_game.py) · [экран и границы доказательства](sacred-book.md#авторский-tcp-и-экран-resolve-mastered) | Исходный сервер, сборка книги, цена и развитие. |
| Активировать узел меридиана | `--game-meridians` проверяет уровень, зависимость узлов и материал, затем одной транзакцией сохраняет активный узел и расход. Сохранённые пустые `10236` подтвердили форму снимка и флаги, встроенный обработчик различает типы инициализации и обновления. [TCP-тесты](../experiments/test_authored_meridians.py) | Штатное получение рукописи, изменение атрибутов и ответ оригинала после активации. |
| Повысить слот Constellation | `--game-constellation` проверяет уровень и материал по `12411`. После покупки сервер выдаёт `10444`, затем восстанавливает состояние через `11138` при входе. [TCP-тесты](../experiments/test_global_constellation.py) | Штатный порог, состав материалов и эффект. |
| Подтвердить Star Shift | В авторском профиле `12493` создаёт предварительную замену, `10621` её возвращает, `12905` подтверждает. Выход сбрасывает черновик, подтверждённая замена переживает разрыв и перезапуск. [TCP-тесты](../experiments/test_global_star_shift.py) | Цена, исходная генерация результатов, влияние на роль и окно подтверждения. |
| Повысить личный ранг Guild Training | `--game-guild-training` принимает `12639`, атомарно списывает Contribution и серебро и возвращает `10152`. В новом зале сохраняется личный ранг и в игре сразу действует новый лимит. Глава может открыть и закрыть настроенное направление. Состояние видно в следующем снимке зала, закрытие сохраняет личный ранг. [TCP-тесты](../experiments/test_authored_guild_training.py) | Штатные цены и боевой эффект на исходном сервере. |
| Экипировать и повысить артефакт | `--game-artifacts` использует авторский Pack, подтверждает экипировку `12673` и обновляет `11127` по `12503` после списания настроенного материала. Проверены владелец, откат, выбранная позиция и SQLite предыдущей версии. [Экипировка](../experiments/test_global_artifacts.py) · [Повышение](../experiments/test_global_artifact_upgrade.py) | Штатное получение, цена, Pact, Sync, эффекты и экран. |
| Повысить ранг уже активированной книги | Авторский `12604` принимает идентификатор `TianshuBase`. Клиент применяет изменения через `12638`. Проверены расход материала, обратная совместимость, сумма бонусов, повтор и откат. [TCP-тесты](../experiments/test_global_sacred_book_upgrade.py) | Штатный набор материалов и цены, синтез и экран. |
| Добавить опыт Starplate | `experience_feed` в `--game-starplate` связывает расход материала с опытом звезды. `10309` принимает один предмет, `11980` восстанавливает опыт и применённый талант. [TCP-тесты](../experiments/test_global_game.py) | Уровни, исходный опыт предмета, недельный лимит и экран. |
| Выбрать пресет Fate Chart | `--game-fate-presets` принимает `12723 {1:индекс}`. Индексы 0–2 читаются из логики списка `FazeController`. `10525` передаёт поле 5 и сохраняет выбор в SQLite отдельно по ролям. В авторском профиле значения Fate Chip и стадии нулевые. [TCP-тесты](../experiments/test_global_game.py) | Условия открытия, наполнение пресетов, эффекты и оригинальный исход. |
| Поставить карту в формацию | `--game-card-formations` принимает JSON с `role_id`, `guid`, `card_id` и списком обычных `slots`. `additional_cards` задаёт остальные карты с собственными позициями. `10498` с `OP_EQUIP` перемещает одну карту в выбранной формации. `11656` передаёт карты в повторяемом поле 1, позиции в поле 2 и вид обновления в поле 5. [TCP-тесты](../experiments/test_global_game.py) | Резонанс, его условия и влияние на характеристики. |
| Повысить уровень Secret Manual | `--game-meridians` с `upgrade_cost` обрабатывает `12836 {1:2,2:manual_id}` для заранее доступной рукописи. При успешной записи `10236` возвращает новый уровень и сохраняет прежние меридианы. Проверены миграция, повтор, расход и откат. [TCP-тесты](../experiments/test_authored_meridians.py) | Штатный чип, цены, отдельный ответ `11963` и эффекты. |
| Повысить уровень звезды Starplate | `experience_feed.level_up_at` включает подтверждённую форму `10309` с действием 4. Авторский уровень, опыт и Bag меняются одной транзакцией, а `11980` восстанавливает данные при входе. [TCP-тесты](../experiments/test_global_game.py) | Исходный порог, цена и недельный лимит. |
| Изучить Secret Manual | `learn_material_id` в `--game-meridians` включает `12836 {1:1,2:manual_id}` для первого уровня. После списания материала `10236` типа 2 добавляет рукопись. До изучения активация меридианов и повышение закрыты. Профиль без настройки сохраняет прежний стартовый доступ. [TCP-тесты](../experiments/test_authored_meridians.py) | Штатные фрагменты, кнопка и отдельный `11963`. |

### Обновление списка Secret Manuals после операции

В Global AppGallery 17990 сериализатор `11963` записывает `optype` в
поле 1 и необязательный `result` в поле 2 (`0x4C34234`). В обработчике
`0x59BA28C` операции 1 и 2 вызывают `UpdateMiJiList`, а операция 2
может запустить `PlayLevelUpEffect` для сохранённого в клиенте ID.
Обе ветки используют тип операции и обходятся без поля `result`.

После успешного авторского изучения или повышения сервер отправляет
изменения Bag, снимок `10236` и затем `11963` с операцией 1 или 2.
Так обновление списка получает уже сохранённые данные. Нативный
запрос активации узла `12272` по-прежнему обновляет узлы через `10236`.
Отказ, повтор изучения и откат записи не отправляют подтверждение.

В TCP-проверке `XinFaBase[1]` задаёт ID Crimson Book и связанный
предмет 9550 из JD. Vital Powder 9531 — материал меридиана в
`CommonItem`. Допуск и стоимость в тесте задаёт авторский профиль.
Для исходного Global остаются открыты материал и стоимость изучения,
цены повышения, коды отказов, порядок ответа оригинала и фактический
показ эффекта в APK.
[TCP-сценарии](../experiments/test_authored_meridians.py) · [#87](https://github.com/CPiracy/PWMobile/issues/87)

Для узла 5 Crimson Book в Global AppGallery 17990
`XinFaJingMaiSlotRelation[105]` перечисляет соседей 1, 2
и 3. Клиент в `CheckJingMaiActiveCondition` (`0x582B674`)
останавливается на первом активном соседе. На первом уровне
`XinFaJingMaiSlotAttr[10105]` требует 12 Vital Powder
`9531`. В `--game-meridians` укажите для узла
`"requires_any": [1, 2, 3]`. Один активный сосед открывает
активацию. Для прежних профилей сохраняется `requires`.
TCP проверяет отказ без связи, списание и восстановление
снимка с узлами 1 и 5 после входа. Применение табличной
прибавки крита и граф остальных узлов требуют приёмки.

| Снять карту с ячейки | В том же профиле `10498` с `OP_UNEQUIP=1` и текущей парой индексов очищает только размещение. `11656` с `SYNC_UNEQUIP=5` оставляет карту в коллекции. [TCP-тест](../experiments/test_global_game.py) | Отображение, спорные ячейки и чистый APK. |

Для уже изученного узла авторский профиль `--game-practice` обрабатывает обычный прорыв через `10393`. Сервер списывает отдельно заданную цену и сохраняет отметку прорыва и прежний обычный ранг. `10481` отдаёт состояние окна, `10698` восстанавливает `BreakLevel`, а `12955` публикует обновление после записи. Проверены запрос до изучения, недостаток серебра, отказ записи, повтор, отдельные роли и рестарт. Штатные значения, вероятность и доступность кнопки требуют приёмки. [TCP-тесты](../experiments/test_global_practice.py)

### Рейтинг крита узла Crimson Book

В стартовой JD `XinFaJingMaiSlotAttr[10105]` задаёт +59 к рейтингу
крита у узла 5 Crimson Book R1. По `ProfessionConfigCom` выбран
Physical Critical (тип 17) или Magical Critical (тип 18). Stats
читает целое поле `10333[1][21]` или `10333[1][71]` для соответствующей
профессии. Параметр `critical_bonus` в авторском `--game-meridians`
включает вклад только для настроенного узла. Вклад вычисляется из
сохранённого списка активных узлов. Повтор активации сохраняет
сумку и рейтинг, повторный вход восстанавливает +59. В проверку
включены физический Blademaster и магический Vulpine.
Параметр используется для снимка рейтинга Stats. Формула шанса и урона
крита, вклад в BR и эффекты остальных узлов требуют отдельных данных.
[Серверная проверка](../experiments/test_authored_meridians.py) · [#87](https://github.com/CPiracy/PWMobile/issues/87)

#### Активация двух узлов в штатном Global

12 декабря 2026 года в Global 17990 / ASTC 3715 окно **Enlighten**
было доступно на A1 Lv58, а кнопки Meridian ещё не было. На A1 Lv59
кнопка открыла граф Crimson Book R1. Попытка открыть узел 5 без связи
показала **The previous Meridian has not been activated**. Узел 1
отправил штатный `12272` и списал 6 из 17 Vital Powder. С 11 из
12 единиц узел 5 показал **Insufficient items to activate this Meridian**.

В контрольную копию добавили одну единицу. Новый вход показал 12/12.
Узел 5 отправил `12272 {1:1,2:5,3:0,4:0,5:0}`. Обновление `10236`
отобразило оба активных узла. В сумке не осталось Vital Powder.
В **Character → Stats → Details** PCrit вырос с 0 до 59, PATK
сохранил значение 100. **Settings → Characters → Enter** снова показал
оба узла в `10236` и PCrit 59 в Stats и `10333[1][21]`.
В этом прогоне рукопись R1 была заранее подготовлена.

В [TCP-сценарии получения](../experiments/test_authored_meridians.py#L153) Blademaster и Vulpine начинают без рукописи. До получения предмета изучение недоступно. Каждая роль сдаёт задание у NPC, получает одну книгу 9550 и 18 единиц Vital Powder. Изучение расходует книгу и открывает R1. Узлы 1 и 5 расходуют 6 и 12 порошка. Рейтинг физического или магического крита вырастает с 0 до 59. После перезапуска повторная сдача и повторное изучение не меняют остатки и рейтинг.

Для [#87](https://github.com/CPiracy/PWMobile/issues/87) принят игровой способ получения на собственном сервере. Задание тестовое. Источник книги на сервере издателя этим прогоном не установлен.

| Состояние | Кадр Global |
|---|---|
| Узел 5 без связи и после активации узла 1 | [Нет связи](screenshots/meridian-87/b-node-needs-link.png) · [Не хватает порошка](screenshots/meridian-87/b-node-one-and-shortage.png) |
| Узлы 1 и 5 после добавления одной единицы в контрольную копию | [Активированы](screenshots/meridian-87/b-node-five-activated.png) |
| PCrit при неизменном PATK 100 | [До — 0](screenshots/meridian-87/b-pcrit-baseline.png) · [После — 59](screenshots/meridian-87/b-pcrit-after.png) · [Повторный вход — 59](screenshots/meridian-87/b-pcrit-reentry-confirmed.png) |

#### Предусловия Mobile и классического PW

PW 1.7.6 передаёт исторический максимум уровня в `CheckMeridianCondition`.
Начальная ступень доступна с исторического 40-го. Порог растёт на два
уровня за ступень до 100-го. Следующую ступень даёт достаточное число
успешных Life Gates. В Mobile Global 17990 вкладка Meridian открывается
на A1 Lv59 (JD 179). Узлы относятся к выбранной рукописи. Для узла 5
Crimson Book R1 достаточно одного активного узла из 1, 2 или 3 и
12 Vital Powder. [Порог Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/meridianmanager.cpp#L247-L251) · [Проверка уровня персонажа](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L22056-L22072) · [Следующая ступень](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/meridianmanager.cpp#L157-L172)

### Допуск к вкладке Constellation

В Global 17990 `PlanetInterface.IsPlanetOpen` (`0x4837694`) проверяет
активность функции 161 и `IsOpenPlanet`. Сериализатор `12035`
(`0x42CED54–0x42CEDBC`) записывает `IsOpenPlanet` в поле 1463.
Локальный сервер объявляет его при `--game-constellation`. TCP проверяет
наличие поля со значением 1 с профилем, его отсутствие без профиля и
последующую синхронизацию `11138`. [Регрессия](../experiments/test_global_star_shift.py)

`UnlockNewFunction[161]` указывает уровень 92 для вкладки.
`Planet[1]` ведёт к **Horn Mansion**, `PlanetSlot[100]` — к **HN1**.
Для HN1 таблица задаёт уровень 99 и XiuZhen 75. Штатный обработчик
Star Shift проверяет наличие предмета 1216 и доступность 20 000
серебра перед `12493`. Эти правила клиента задают условия прогона.
Расход серебра на исходном сервере и распределение новых свойств
остаются в приёмке. [#85](https://github.com/CPiracy/PWMobile/issues/85)

#### Штатные Shimmer и Star Shift на HN1

12 декабря роль уровня 109 с XiuZhen 75 вошла в Global 17990 / ASTC
3715 на RTX. Стенд объявил функцию 161 в `10433` и флаг в
`12035[1463]`. Путь **Stats → Const. → Constellation → Horn Mansion**
показал HN1. Без объявленного баланса **Shimmer** показал
**Insufficient Silver Coins** и не отправил запрос.

При 25 000 серебра штатная кнопка отправила `12411 {1:100,2:0}`.
Локальный сервер списал один предмет 1201 и передал ранг 1 в
`11138`. `10444 {1:1,2:100}` подтвердил результат. Клиентский
предпросмотр цены составлял 2 000 серебра.

**Star Shift** отправил `12493 {1:100}`, получил
`10621 {1:100,2:129,3:26}` и показал **Wood ATK 13 / Stun Level 1**.
Действующие **Metal ATK 13 / Hit 4** сохранились при предпросмотре и
после **Cancel**. **Apply Stats → Confirm** отправил один `12905`
и списал один 1216. После нового входа HN1 сохранил ранг 1 и
**Wood ATK 13 / Stun Level 1**. Серебро осталось 25 000. Это
детерминированная замена из авторского профиля. Исходная цена,
распределение свойств и эффекты вне карточки требуют своей проверки.
[#85](https://github.com/CPiracy/PWMobile/issues/85)

#### Платный Shimmer и граница HN2

В отдельной копии на той же роли HN1 начал с ранга 1, одного
предмета 1201 и 25 000 серебра. HN2 показал выполненный уровень 99
и закрытое условие **HN1 reaches Lv.6**. Штатный **Shimmer** отправил
`12411 {1:100,2:0}` и показал ранг 2. Сервер списал один 1201 и
2 000 серебра. Экран и SQLite показали остаток 23 000 и ранг 2.
HN2 остался закрытым.

Таблица `PlanetSlot[101]` требует у предыдущего HN1 ранг 6.
TCP-контроль использует два сохранённых состояния. При HN1 +5
повышение HN2 отклонено без расхода. При HN1 +6 HN2 получил
первый ранг за один предмет и 2 000 серебра. После рестарта
восстановились ранг, сумка и баланс. Повтор уже исполненного кадра
в той же сессии проверен отдельно. Получение HN1 +3…+6, страховка
и случайные неуспехи остаются в приёмке. [Профиль и регрессия](../experiments/README.md#ранги-и-допуск-узлов-constellation)

## Три узла Inspired у Blademaster

10 декабря исходный Conquest на AppGallery 17990 / ASTC 3718. Гостевой Blademaster уровня 9 прошёл Disturbance и Headless Rider, сдал результат Old Mayor, вернулся к Void Seeker по Guidance: Inspired и выбрал **To Tower of Origin**. В Tower был доступен Inspired с 0/3, следующий этап Attuned оставался закрыт до уровня 19. Внутри каждый следующий узел открывался после покупки предыдущего. Серебро изменилось с 17 858 до 16 358, затем 14 858 и 13 358. Экран показал 3/3 и все три ранга 1/1. [До первой покупки](screenshots/progression/conquest-inspired-20261210/max-hp.png) · [Следующий узел](screenshots/progression/conquest-inspired-20261210/max-patk.png) · [Итог 3/3](screenshots/progression/conquest-inspired-20261210/three-ranks.png)

Встроенные JD-таблицы `XiuZhenPracticeBaseInfo` и `XiuZhenPracticeLevelInfo` сборки 17990 дают следующие значения для профессии 4 и ступени Inspired (1).

| Узел | Условие предыдущего узла | Серебро | Прибавка первого ранга |
| --- | --- | ---: | --- |
| 5020 | Нет | 1500 | Max HP +15 |
| 5021 | 5020, ранг 1 | 1500 | Max PATK +15 |
| 5022 | 5021, ранг 1 | 1500 | Min PATK +15 |

Локальный профиль запускается через `--game-practice` и проверяет сдачу Guidance: Inspired (2273), уровень 9, профессию 4 и цепочку рангов. Он отвечает `10377` на допустимый запрос `11710`, сохраняет расход серебра, ранг и прибавку максимума HP вместе, а `11515` восстанавливает список при входе. TCP проверяет отказ до сдачи и до предыдущего ранга, отказ для другой профессии, откат при отказе записи HP, диапазон PATK и однократное списание. Штатная выдача ступени, её награда, отдельный прорыв и проход локальным APK остаются в приёмке [#86](https://github.com/CPiracy/PWMobile/issues/86). [Профиль](../experiments/progression_profiles/global-17990-inspired-blademaster.json) · [TCP-тест](../experiments/test_global_practice.py)

### Допуск к Inspired в локальном APK

В Windows AVD на Global AppGallery 17990 / ASTC 3715 Blademaster 9 уровня вошёл в Etherblade с 17 858 серебра и записью задания 2273 на стадии 3 в SQLite. Штатное меню **Cultivation → Legendary Book → Inspired** открылось и показало **Not Promoted**. Сервер передал пустой список рангов `11515`.

В контрольном сеансе при тех же начальных условиях добавили только атрибут ступени `12432`, поле 126 со значением 1 для этой роли. Экран сохранил **Not Promoted** и три закрытых позиции. Карточка первого узла показала **Max HP +15** и цену 1500 серебра. Нажатие **Locked** не отправило `11710`, баланс остался 17 858. [Исходное окно](screenshots/progression/practice-local-20261210/baseline-locked.png) · [Закрытый узел после поля 126](screenshots/progression/practice-local-20261210/field126-node-locked.png)

В третьем сеансе передали поле 43 со значением 1 вместо поля 126. Inspired показал **Current**, у первого узла появилась кнопка **Upgrade**. Штатные нажатия отправили `11710` для 5020, 5021 и 5022. Сервер подтвердил каждый ранг через `10377`, UI показал **3/3**, на сервере и в клиенте осталось 13 358 серебра. В `CanUpgradeXiuZhenPracticeLevel` (`0x583DF9C`) клиент читает `Obj_MainPlayer.get_XiuZhenLev` (`0x554EB30`). Поле 43 сообщения `12432` обновляет это значение. Ступень в данном прогоне задана стендом. Переход на неё через исходное задание, награда и прорыв остаются в приёмке. [Кнопка Upgrade](screenshots/progression/practice-local-20261210/field43-first-node.png) · [Три ранга](screenshots/progression/practice-local-20261210/three-ranks.png) · [События сеансов](screenshots/progression/practice-local-20261210/native-gate.ndjson)

После **Settings → Characters → Confirm** и нового входа той же ролью сообщение `11515` вернуло ранги трёх узлов. В Legendary Book восстановились **3/3** и 13 358 серебра. На HUD максимум HP сохранился на 357, до покупки он составлял 342. [Повторный вход](screenshots/progression/practice-local-20261210/reentry-three-ranks.png)

#### Вход в Tower of Origin после Guidance Inspired

10 декабря в Windows AVD на Global AppGallery 17990 / ASTC 3715 сравнили две авторские роли Blademaster 9 уровня у Void Seeker. В профилях активно задание 2274. Первая роль с завершённой, ещё не сданной Guidance: Inspired (стадия 2 задания 2273) увидела два пункта диалога. Выбор **Inspired** вернул HUD и оставил роль в Etherblade с целью поговорить с Void Seeker. [Диалог до сдачи](screenshots/progression/practice-local-20261210/inspired-guidance-ready.png)

После переключения персонажа роль со сданной Guidance (2273 на стадии 3) открыла диалог действием **Speak**. Штатное **Continue** перевело её в Tower of Origin 237/1. `10954` назначил точку `206,42 / 323,20 / 201,00`, клиент подтвердил сцену и показал **Raise Your Cultivation Stage 0/1**. Штатный **Leave** вернул роль к Void Seeker, откуда повторное **Speak** снова открыло башню. Наблюдатель записал назначения сцен. Для исходного сервера остаются сопоставление условий 2273 и точного запроса входа, а для локального испытания — завершение и награда. [В башне](screenshots/progression/practice-local-20261210/inspired-tower-entry.png) · [Переходы](screenshots/progression/practice-local-20261210/inspired-tower-events.ndjson)

У `MisBase[2274]` тип Exploration и ссылка на `MisExploration[168]`. Эта запись не задаёт цель боя или координату завершения. Из таблиц подтверждены требование уровня 9 и сданная 2273, связь 2274 со ступенью Inspired в `MisXiuZhenLevelUp[8]` и титул 151 в награде.

Клиент ищет живого NPC по `XiuZhenCopySceneLogic.m_nBossDataId`. В двух сохранённых пакетах `cj_3jie_yy_*` и трёх соседних блоках Etherblade этого компонента нет. Для `zc_jianxiancheng_base.data`, `zc_jianxiancheng_block_10_b.data` и `zc_jianxiancheng_block_10.data` проверены MD5 из индекса ASTC 3715 и компоненты сцен. Четыре найденные зоны в базовом блоке относятся к заданиям 699, 311 и 312. Модель из записи `XiuZhenLevel[1]` используется для предпросмотра. Целевой NPC и штатный признак успешного завершения остаются открытыми.
[#86](https://github.com/CPiracy/PWMobile/issues/86)

### Переход на Attuned в исходном Conquest

13 декабря на исходном Conquest 17990 / ASTC 3718 гость Blademaster 19-го уровня проверил две вкладки Legendary Book. В **Cultivation Stage** свечение и отметка Current были у Inspired, пройденные узлы показывали 3/3. Attuned показывал **Not Promoted** с требованием уровня 19 и задания **Dual Balance**. Вкладка **Cultivation Level** одновременно показывала **Base Lv.1** и 2800/3360 Divinity. [Inspired](screenshots/cultivation-guest-1213/inspired-current.png) · [Закрытый Attuned](screenshots/cultivation-guest-1213/attuned-locked.png) · [Числовой уровень](screenshots/cultivation-guest-1213/base-before.png)

Маршрут **Cultivation Guide → Guru of Wisdom → Scarlet Eye → Moral Pivot** привёл в **Cave Lucent**. Бой со Snowfox 20-го уровня, 18 387 HP, завершился штатным **Challenge Successful**. После возвращения через Wuxing Stone появилась цель **Dual Balance** у Guru. Следующий шаг **Attuned → To Tower of Origin** открыл башню. После её заставки роль получила **Attuned**, четыре узла стали видны, первый — доступен. Клиент показал открытие **Steel Aura** и вернул роль к Guru с выполненной целью **Raise Your Cultivation Stage**. После сдачи целью стало **Review how to upgrade skills**, серебро изменилось с 24 879 до 26 879. [Вход в испытание Snowfox](screenshots/cultivation-guest-1213/snowfox-intro.png) · [Маршрут в Tower](screenshots/cultivation-guest-1213/tower-entry.png) · [Стадия после заставки](screenshots/cultivation-guest-1213/tower-promotion.png) · [Сдача Guru](screenshots/cultivation-guest-1213/hand-in.png) · [Текущий Attuned](screenshots/cultivation-guest-1213/attuned-current.png)

В карточке **Max HP 2** практика предлагала +15 HP за 1500 серебра. Одно **Upgrade** изменило ранг 0/1 → 1/1, серебро 26 879 → 25 379, HP 1754 → 1769 и открыло следующий узел **Hit 1**. Числовой Cultivation Level после перехода и практики остался Base Lv.1 с 2800/3360 Divinity. Для прорыва нужен отдельный исходный контроль. Список источников Divinity включает Archaic Realm, Paperclip for Villa и Guild Chain Quest. [Цена](screenshots/cultivation-guest-1213/practice-cost.png) · [Исход](screenshots/cultivation-guest-1213/practice-paid.png) · [Divinity после этапа](screenshots/cultivation-guest-1213/base-after.png) · [Источники Divinity](screenshots/cultivation-guest-1213/divinity-sources.png)

После **Settings → Characters → Confirm** и нового входа Guru снова показал **To Tower of Origin**. При нажатии клиент остался в Celestial Vale и показал **No new Cultivation Level available**. Повторный вход сохранил Attuned 1/4, максимум HP 1769 и 25 379 серебра. [Отказ повторного входа в башню](screenshots/cultivation-guest-1213/repeat-denied.png) · [Стадия и баланс после нового входа](screenshots/cultivation-guest-1213/stage-after-reentry.png)

### Divinity и практика после Paperclip

13 декабря 2026 года, US-098 Conquest, Global 17990 / ASTC 3718. На уровне 25 гость открыл [источники Divinity](screenshots/conquest-1213/div25-source.png) и прошёл десять обменов [Paperclip for Villa](ui-acceptance.md#награда-celestial-guidance-за-paperclip) от [Mopey Lee](screenshots/conquest-1213/div25-lee.png) до [возврата к нему](screenshots/conquest-1213/div25-final.png). На старте сервер показывал уровень 79 и бонус Divinity 360%. При седьмом обмене клиент сообщил о 5174 Divinity. На кадре есть чужой чат, поэтому он не опубликован. По одному начислению нельзя установить формулу для остальных шагов.

| Что измерили | До | После цепочки | После повторного входа |
|---|---|---|---|
| Числовой Cultivation Level | [Base Lv.1, 2800](screenshots/conquest-1213/div25-before.png) | [Inspired Lv.2, 5686](screenshots/conquest-1213/div25-after.png) | [Inspired Lv.2, 5686](screenshots/conquest-1213/div25-restored.png) |
| Практика стадии Attuned | [1/4 после начала цепочки](screenshots/conquest-1213/div25-stage.png) | [1/4 до оплаты узлов](screenshots/conquest-1213/div25-after-stage.png) | [4/4 после трёх улучшений](screenshots/conquest-1213/attuned-restored.png) |

Число справа от косой черты зависит от выбранного узла. При одном остатке 5686 и текущем Inspired Lv.2 страницы показывают [Base 3200](screenshots/conquest-1213/div25-base.png), [Inspired 5746](screenshots/conquest-1213/div25-inspired.png) и [Attuned 9704](screenshots/conquest-1213/div25-after.png). Для сравнения прогресса нужно фиксировать и страницу, и текущий уровень.

На [активной стадии Attuned](screenshots/conquest-1213/div25-current.png) последовательно оплатили три узла по [1500 серебра](screenshots/conquest-1213/attuned-price.png).

| Узел | Серебро после | Карточка и итог в Stats | BR после |
|---|---:|---|---:|
| [Hit 1](screenshots/conquest-1213/attuned-hit.png) | 202140 | Hit +8, показано 66 → 74 | 10405 |
| [Max HP 3](screenshots/conquest-1213/attuned-hp.png) | 200640 | HP +15, показано 3954 → 3969 | 10420 |
| [EVA 1](screenshots/conquest-1213/attuned-eva.png) | 199140 | Evasion +8, показано 92 → 100 | 10436 |

Кадры анимации Hit и Evasion показывают промежуточные 72 и 98. В [Stats после нового входа](screenshots/conquest-1213/attuned-stats.png) итоговые 74 и 100 совпали с обещанной прибавкой. Баланс снизился с 203640 до 199140. После [4/4](screenshots/conquest-1213/attuned-full.png) EVA 1 показал Max Level, а [Blessed](screenshots/conquest-1213/attuned-blessed.png) осталась Not Promoted с требованиями уровня 29 и прохождения Crypt of Shadows. После Settings → Characters и входа той же ролью сохранились баланс, стадия и [BR 10436](screenshots/conquest-1213/celestial-restored.png).

Для [#86](https://github.com/CPiracy/PWMobile/issues/86) подтверждены рост числового уровня и отдельная плата за практику. Обычная кнопка Upgrade на этих узлах не показала отдельного прорыва практики. [Стендовый тест](../experiments/test_global_practice.py) проверяет его на условном профиле.

### Допуск и выдача ступени в классическом сервере

В PW 1.7.6 [условие задания](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/task/TaskTempl.inl#L874-L891)
проверяет текущую ступень персонажа. Для требований с 20 по 39
дополнительно должна совпасть ветка развития. В [награде задания](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/task/TaskProcess.cpp#L1330-L1336)
новая ступень задаётся отдельным полем, независимо от денег и опыта.
[Обработчик задания](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/task/taskman.cpp#L302-L322) передаёт
значение [персонажу](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player_imp.h#L3309-L3331), который
обновляет состояние и сообщает ступень клиенту.

Для [#86](https://github.com/CPiracy/PWMobile/issues/86) из этой сверки
важно отдельно наблюдать допуск, уровень персонажа в Cultivation
и зачисление награды. В Global переход на Attuned виден до выплаты у Guru.
Номера веток классики и правила прорыва Divinity в Mobile по этому
сравнению установить нельзя.

### Раздельная выдача этапа и награды

В авторском TCP-профиле `--game-cultivation` принятие задания оставляет роль у NPC. Вход в испытание выполняется отдельным действием. После последнего события сервер читает сохранённое состояние задания и сообщает достигнутый этап в поле 43. Завершение и сдача дают одинаковый этап. Если у роли уже задан более высокий этап практики, он сохраняет приоритет. Проверка допуска к Sync использует то же значение.

В [тесте перехода](../experiments/test_authored_cultivation.py) у вернувшейся роли уже есть этап 2 и ещё нет серебра. Сдача добавляет 2 000 серебра. После перезапуска повторный вход в пройденное испытание, повтор события и повтор сдачи не увеличивают баланс. Для второй роли этап не открывается. В WSL прошли 18 тестов испытания, практики, артефактов и сюжетных переходов.

Номера задания и события в тесте условные. Для [#86](https://github.com/CPiracy/PWMobile/issues/86) остаются проверка штатного перехода Attuned на локальном сервере и исходный результат отдельного прорыва практики.

Для уже принадлежащего артефакта `initial_sync_level` в `--game-artifacts` включает один авторский шаг Sync. `11520` принимает ID базового артефакта и следующий уровень, `12789` публикует изменение и восстанавливает уровень при входе. Проверены неверный уровень запроса, отсутствие артефакта, отказ записи, повтор и перезапуск. Профиль без цены сохраняет бесплатный шаг. Для War Drum из Global AppGallery 17990 можно подключить цену шага Sync 2 → 3:

```json
{"sync_cost": {"item_id": 130021, "quantity": 1, "silver_cost": 5000, "minimum_xiu_zhen": 100}}
```

`GodWeaponBase[13]` ссылается на `GodWeaponCollectAttr[999–1002]`.
`UIGodWeaponCoordPanel.UpdateCost` (`0x2E64E78`) берёт цену,
материал, количество и порог Cultivation по текущему уровню Sync
с нулевой индексацией. Для уровня 2 это один Bronze Sync Order
`130021` и 5000 серебра. Клиент сравнивает Cultivation с 100
(`0x2E654C4`). В авторском профиле роль получает это значение
из `--game-practice` через `xiu_zhen`. Сохранение Sync и расход
проходят в одной транзакции. Pact, фактические свойства и
клиентский проход остаются в приёмке. [TCP-тест](../experiments/test_global_artifact_sync.py)

### Активная карточная формация

В ARM64 Global 17990 `UICardRoot.OnClickBattleFlag` (`0x5861D64`) сравнивает выбранный и активный индексы. Подтверждение вызывает `CardUtil.ReqOpenBattleArray` (`0x585C41C`) для другого индекса или `ReqCloseBattleArray` (`0x585C584`) для уже активного. В `10498` поле 1 содержит действие 7 или 8, поле 4 передаёт индекс массива. `GC_SYNC_CARD` (`11656`) обновляет активный индекс и содержимое формаций. Для состояния массива предусмотрен `synctype=6`.

Профиль `--game-card-formations` по умолчанию открывает формацию 0. Параметр `array_count: 2` позволяет одной подготовленной карте занимать независимую ячейку в каждом массиве. Действие 7 выбирает указанный массив, а действие 8 закрывает активный массив и переводит индекс в `-1`. Активный индекс и обе позиции восстанавливаются при входе и перезапуске, а старые позиции переносятся в массив 0. При отказе записи сохраняется прежнее состояние. Переключение двух формаций подтверждено [в Global](#штатное-повышение-harpy-a). Резонанс и изменение атрибутов остаются открытыми. [Проверка TCP](../experiments/test_global_game.py) · [#91](https://github.com/CPiracy/PWMobile/issues/91)

### Допуск к пресетам Fate Chart

Global 17990 проверяет `OpenFaZe` и `UnlockNewFunction[294]` перед
отправкой `12723`. Порог Global JD — 239. В профиле `--game-fate-presets`
сервер объявляет `12035[2135]=1`. Параметр `--game-fate-min-level 239`
дополнительно ограничивает чтение и выбор пресета по сохранённому уровню
роли. На уровне 238 сервер не публикует снимок и не записывает выбор.
На 239 выбор доступен. Временное понижение уровня блокирует смену,
но сохраняет прежний выбор. После рестарта на 239 он снова виден.
Без порога сохраняется прежний учебный доступ. TCP проверяет также
независимость пресетов двух ролей.
Открытие соседних операций и значения атрибутов в этот профиль не входят.
[Сценарий TCP](../experiments/test_global_game.py) · [#89](https://github.com/CPiracy/PWMobile/issues/89)

### Разблокировка Rune и снимок ранга

В Global AppGallery 17990 английская таблица `UnlockNewFunction[174]`
называет систему **Rune**. В стартовом JD `NeedLevel=[145,145]`,
в HJ — `[119,119]`. Кнопка в Skills вызывает
`CardMng.IsFuncOpen` из `SkillRootController.InitCardTabBtn`
(`0x3474C88`). Проверка требует открытой функции `FUNCTION_Card=174`
(`0x585A834`) и флага `IsOpenCard` (`0x585A868`).
`GC_SYNC_GAMECONFIG` (`12035`) сериализует `IsOpenCard` в поле 1306
(`0x42CAD34–0x42CAD9C`), следующий флаг `IsOpenCardAttr` — в поле 1307.
Локальный профиль карточных формаций передаёт поле 1306 со значением 1
выбранному владельцу и 0 другим ролям. Клиент проверяет свой порог
уровня отдельно. Поле 1307 остаётся за сценарием с расчётом атрибутов.
Штатная вкладка подтверждена прогоном на JD, описанным ниже.

В том же клиенте вложенный `_CARD_DATA` пакета `11656` передаёт ранг
через поле 3 (`0x47FFE68–0x47FFE84`). Снимок для авторского профиля с
`upgrade` передаёт текущее сохранённое значение. TCP проверяет ранг 0
при входе и размещении, затем ранг 1 после оплаченного HTTP-повышения и
перезапуска. Ранг подготовленной карты в профиле без `upgrade` остаётся 1.

Штатный `CardUtil.ReqCardRankUp` (`0x585D084`) принимает GUID
повышаемой карты и список GUID карт-материалов. Для нативной проверки
на роли JD с уровнем 145+ сверить видимость вкладки и входящий `12035`,
затем сохранить `10498` с действием 4, ответ `10890` и обновление
`11656` при успешной попытке и отказе с недостающей картой-материалом.
После входа сверить ранг сохранённой карты и её позицию. Авторский HTTP
расходует предмет из Bag по заданному профилю.
[TCP-сценарий](../experiments/test_global_game.py) · [#91](https://github.com/CPiracy/PWMobile/issues/91)

### Штатное повышение Harpy A

12 декабря роль JD уровня 145 открыла **Skills → Rune**. В начальном
авторском профиле лежали две Harpy A ранга 0, GUID 410001 и 410002.
**Equip** отправил `10498 {1:0,2:410001,4:0,4:0}` и поставил
первую Harpy A в верхнюю ячейку формации 0. **Advance** с выбранным
дубликатом отправил `10498 {1:4,2:410001,3:410002}`. Авторский
`11656` синхронизировал сохранённую карту. В окне появился первый
ранг, рейтинг карты вырос с 3600 до 5401, число карт уменьшилось с
2 до 1. Повторный запуск восстановил ранг и ту же ячейку.

| Кадр | Что установлено |
|---|---|
| [Карточка](screenshots/rune-91/card.png) | Arrow Set 1/5. Список бонусов в подсказке не подтверждает их активацию |
| [До повышения](screenshots/rune-91/before.png) | Слева BR 3600, Rune Base Stats +0%, Weeping Agony Lv.1. В хранилище 2/200 |
| [Повтор без дубликата](screenshots/rune-91/repeat.png) | Слева BR 5401, +50%, Lv.2. Осталось 1/200, стоимость Harpy A показана как 0/1. Справа предпросмотр BR 7200. Повторного повышения и текста ошибки на кадре нет |
| [Первая схема](screenshots/rune-91/first.png) | Harpy A занимает верхнюю ячейку, BR схемы 5401 |

В том же APK выбрали вторую формацию и подтвердили её применение.
Клиент отправил `10498 {1:7,2:0,4:1}`. Поле 2 несёт пустой GUID
карты для операции над формацией. Ответ `11656[3]=1`, `[5]=6`
обновил активный индекс. Вторая формация осталась пустой, а Harpy A
сохранила ячейку первой. После нового входа интерфейс показал
**Scheme 2** в состоянии **applied**. [Сразу после применения](screenshots/rune-91/applied.png)
и [после входа](screenshots/rune-91/reopened.png) у пустой схемы BR 0.
Общую силу роли по этим кадрам определить нельзя.

### Получение пары карт за задание

В профиле `--game-card-formations` поле `reward_mission_id` связывает
основную карту и её дубликат с заданием из `--game-quest`. Без поля
сохраняется стартовый набор. До сдачи недоступны просмотр карт,
экипировка и повышение. При отказе записи сдачи карта не появляется.
После успешной сдачи владелец сразу получает обе карты в `11656`.

На авторском TCP-стенде роль уровня 145 получила пару за задание,
установила основную карту и потратила дубликат на повышение до ранга 1.
После перезапуска сохранились ранг и позиция. Повтор сдачи отклонён,
второе повышение без дубликата не изменило состояние. Ранее сделанные
кадры показывают экипировку и повышение с подготовленной парой.
Исходный источник выдачи, резонанс и изменение боевых параметров
персонажа остаются открытыми. [TCP-сценарий дубликата](../experiments/test_native_rune_rank.py) · [#91](https://github.com/CPiracy/PWMobile/issues/91)

### Экипируемые карты классики и формации Mobile

Для [#91](https://github.com/CPiracy/PWMobile/issues/91) сверили
локальный PW 1.7.6, ревизия `c0992a2`, и результаты Global 17990.
У двух версий различаются данные, по которым можно судить об усилении.

| Проверка | PW 1.7.6 | Global Mobile |
|---|---|---|
| Состав | [Сервер перебирает шесть мест](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/player.cpp#L5149-L5199). В зачёт набора идут активные карты в подходящих позициях. | У роли сохраняются несколько схем и индекс применённой схемы. Harpy A осталась в первой при выборе пустой второй. |
| Бонус | [Настройки набора](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/generalcard_set_man.cpp#L7-L30) задают число требуемых карт и усиление. При потере условия сервер пересчитывает эффект. | В данных есть `CardResonanceInfo`. Одна улучшенная Harpy A и пустая схема не позволяют определить условие резонанса. |
| Характеристики | [При активации](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_generalcard.cpp#L91-L124) учитываются класс персонажа, позиция, бонус набора и перерождение. | Рейтинг карты вырос с 3 600 до 5 401 при повышении ранга. У пустой схемы BR 0. Изменение характеристик персонажа отдельно не измерено. |

На собственном сервере [проверены две карты](../experiments/test_global_game.py) в одной схеме и одна из них во второй. Попытка занять чужое место сохраняет обе схемы. После перемещения и перезапуска обе карты восстановились. [Миграция](../experiments/test_card_formation_slots.py) сохраняет размещение каждой роли. В этом опыте нет бонусов за состав.

### Проверка бонуса активной формации

[Отдельный TCP-сценарий](../experiments/test_global_game.py) запрашивает Stats в одной и той же роли после каждого действия. Набор задаёт авторский профиль. По примеру Classic учитываются только подходящие позиции активной схемы. Сохранённые базовые характеристики не меняются.

| Состояние | Прибавка к магическому криту |
| --- | ---: |
| Пустая схема или только карта 501 | 0 |
| Первая схема с картами 501 и 502 | 17 |
| Переключение на вторую схему с одной картой | 0 |
| Возврат на первую схему | 17 |
| Повторный вход после перезапуска | 17 |
| Снятие первой карты | 0 |

Числа 501, 502 и 17 служат входными данными теста. Проверка не устанавливает пару, тип эффекта и величину бонуса для Global. Параметр доступен только при явной настройке. [Проверка входных данных](../experiments/test_card_formation_slots.py)

Для v0.1 по [#91](https://github.com/CPiracy/PWMobile/issues/91) приняты
вместе переключение на пустую схему и сохранение выбора в APK, сравнение
с Classic и замер на сервере. Обратный переход и прибавка 17 подтверждены
только в TCP-сценарии.

Для отдельной сверки резонанса в Mobile нужны две схемы одной роли с одинаковыми
рангами карт. В первой выполнено условие из таблицы Mobile, во второй
отсутствует одна требуемая карта. Сравнить показатели персонажа до
переключения, после него, после обратного переключения и повторного входа.
Отдельно измерить вклад снятой карты вне набора, чтобы отличить её
собственный бонус от резонанса. Коэффициенты классики для этого не нужны.

## Сравнение с классикой и граница готовности

В PW 1.7.6 и 1.7.2 есть реализации астролябии в `cgame/gs/item/item_astrolabe.cpp` и экипируемых карт в `cgame/gs/item/item_generalcard.cpp`. Классические механики культивации и меридианов дают варианты проверки переходов и состояний. Для Mobile сверяются собственные таблицы, сериализация и доступность. [Astrolabe в PW 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/item/item_astrolabe.cpp) · [Сравнение версий и метод](classic-scenario-crosscheck.md)

Разработку базового цикла можно вести по отдельным проверяемым критериям. Для выпуска требуется связать обязательные экраны и действия с тикетами и доказательствами, подтвердить условия появления поздних и региональных функций и сверить результаты с эталоном. В реестре остаются несопоставленные таблицы, сообщения и UI. Каждая такая запись остаётся кандидатом на разбор до подтверждения её роли в профиле. [Базовый сквозной цикл #47](https://github.com/CPiracy/PWMobile/issues/47) · [Приёмка релиза #31](https://github.com/CPiracy/PWMobile/issues/31) · [Сохранение новых находок](apk-content-coverage.md#как-сохранять-новые-находки)

Повторный прогон инвентаризации связал с реестром 208 из 2 566 объектов таблиц JD/HJ и 114 из 3 082 сообщений. 2 358 объектов и 2 968 сообщений остаются без прямой привязки. Это очередь разбора на уровне каталога. Готовность измеряется по приёмке наблюдаемых сценариев.

## Eidolon на поле боя

В AppGallery Global 17990 `OnClickSummonEidolon` (`0x31471D0`) выбирает
следующего доступного спутника через `GetNextEidolonFightGuid`. Для
выбранного GUID `SendSummonEidolon` (`0x2E30BF4`) отправляет `10365` с
`uint64` в поле 1. Если результат выбора равен `ulong.MaxValue`, HUD
пропускает отправку. В интерфейсе отзыв выполняет Recall. Форму запроса отзыва не проверяли.

В обработчике `11999` (`0x58CCE3C`) тип лежит в поле 1, GUID в поле 2.
`SYNC=0` обновляет активный GUID, `REQ_CALLBACK=1` передаёт управление
призывному умению. В девяти сохранённых сессиях есть четыре входящих
`11999`. Исходящий выбор `10365` и обучение `11276`/`12923` в них отсутствуют.
Запись о выборе обычного питомца через `10990` относится к отдельной
коллекции. [Обычный питомец](../experiments/README.md#призыв-и-отзыв-обычного-питомца)

В [локальном профиле](../experiments/README.md#выбор-eidolon-за-задание) выбор через `10365` после сдачи задания возвращает `11999` с типом SYNC. При первом подтверждении сцены сервер восстанавливает выбор по той же паре GUID и задания. [TCP-тест](../experiments/test_eidolon_selection.py) проверяет замену, идентификатор выше максимального знакового int64, отказ до сдачи, раздельные роли и смену профиля. Выбор момента SYNC — решение для нашего сервера. Время вызова REQ_CALLBACK, выдача списка клиенту и отзыв остаются открытыми.

Для приёмки нужны список принадлежащих роли Eidolon, один штатный выбор
с парой `10365`/`11999`, наблюдатель и повторный вход. Отзыв со стороны владельца проверен ниже. [#23](https://github.com/CPiracy/PWMobile/issues/23)

### Призыв и отзыв Mount Spirit на Conquest

13 декабря 2026 года, Global 17990 / ASTC 3718. На гостевой роли в [Archive](screenshots/conquest-1213/moon-archive.png) у Mount Spirit указан класс C, тип PATK, Level 30 и [источник Quest](screenshots/conquest-1213/moon-source.png). После Pleasant Surprise у торговца спутниками роль уровня 44 получила [Mount Spirit с рейтингом 48](screenshots/conquest-1213/eidolon-owned.png). В шапке указан Level 30, на шкале развития Lv.1 и 0/8. Базовое умение [Attack](screenshots/conquest-1213/eidolon-attack.png) отображается отдельно от изучаемых книг.

- [Fight](screenshots/conquest-1213/eidolon-fight.png) сменил кнопку на Recall и поднял BR с 11131 до 11179. [Recall](screenshots/conquest-1213/eidolon-recall.png) вернул Fight и BR 11131. Спутник остался в списке. Release не использовали.
- После второго Fight, выхода в выбор персонажей и входа той же ролью [на экране появился Mount Spirit](screenshots/conquest-1213/eidolon-hud.png). В [карточке](screenshots/conquest-1213/eidolon-restored.png) сохранились активный статус Recall, рейтинг 48, Growth Rate 0.871 и исходные параметры.

Это наблюдение со стороны владельца. Для [#23](https://github.com/CPiracy/PWMobile/issues/23) видимость у другого игрока и сетевое сообщение отзыва не проверены. [Локальная проверка группы](../experiments/test_local_party.py) использует учебного спутника.

### Mount Spirit у Albus на локальном сервере

14 декабря, два клиента Global 17990 / ASTC 3715. Владелец и второй персонаж находились у Albus в Archosaur City. Уровень обоих на стенде 55. Порог 30 и переход через него проверены [на сервере](../experiments/test_mount_spirit.py). Условие взято из MisLimit для Pleasant Surprise. В MisBase включён AutoAccept. В FairyBase у Mount Spirit источник 108 ведёт к Quest.

1. После перезапуска у первого персонажа [осталась кнопка Recall](screenshots/mount-spirit-1214/gift-a-restored.png). У второго без заранее принятого задания в [трекере появился Pleasant Surprise](screenshots/mount-spirit-1214/gift-b-tracker.png). Нажатие на строку открыло [разговор с Albus](screenshots/mount-spirit-1214/gift-b-albus.png). После Continue сервер принял сдачу 522 через сообщение 12895 у NPC 2647.
2. У второго персонажа в [Eidolon появился Mount Spirit](screenshots/mount-spirit-1214/gift-b-earned.png) с кнопкой Fight. Класс C, PATK, Level 30, шкала Lv.1 0/8, рейтинг 48, Growth Rate 0.871 и [описание Attack](screenshots/mount-spirit-1214/gift-b-attack.png) соответствуют [наблюдению на Conquest](#призыв-и-отзыв-mount-spirit-на-conquest). Начальные характеристики воспроизводят один образец. Правило генерации характеристик не установлено.
3. [Fight](screenshots/mount-spirit-1214/gift-b-fight.png) отправил 11280 с идентификатором 9308 внутри роли. [Recall](screenshots/mount-spirit-1214/gift-b-recall.png) отправил тот же запрос с максимальным uint64. Ответ 11906 сменил состояние кнопки, карточка сохранилась. Источник владения на сервере — сданное задание. Отдельно хранится только выбор для боя.

Для чтения списка клиенту нужны размер 12828, список 10397 с записью эволюции, тремя ячейками основных и восемью ячейками пассивных умений. Выбор 10365 с ответом 11999 относится к другой коллекции. Изменение боевого рейтинга персонажа, применение Attack в бою и модель рядом с другим игроком здесь не проверялись.

### Servant в интерфейсе Global

В таблице ServantBase запись 1 указывает на предмет 13012. В CommonItem это Snowfox Shard категории Pneuma Shard. У ServantResource для этой записи указан Cultivation Run. [Руководство по Pneuma](https://official-perfect-world-mobile.fandom.com/wiki/Pneuma) относит Snowfox к классу C и описывает бонусы коллекции. Призыв питомца Huggles и выдача Mount Spirit этот сценарий не проверяют.

### Snowfox из свитка

В Global у задания Pneuma: New Start (1938) минимальный уровень 40. В MisBonus указан один предмет 13000, в UnlockNewFunction открывается функция 108. Задание проходит в сцене 93 с тремя целями. На стенде сдачу подготовили через обработчик заданий без прохода этой сцены. Из двух ролей уровня 55 только первая получила награду.

| Шаг | Что подтверждено |
| --- | --- |
| До применения | В [сумке владельца](screenshots/pneuma-1214/gift-a-scroll.png) лежит один привязанный свиток Snowfox класса C, уровень 40. [У второго персонажа](screenshots/pneuma-1214/gift-b-bag2.png) сумка пуста. |
| Use | Запрос 10894 на один предмет открыл [Pneuma Revived](screenshots/pneuma-1214/gift-a-revived.png) с одной звездой и рейтингом 73. [Свиток израсходован](screenshots/pneuma-1214/gift-a-after.png). |
| Повторный вход | После перезапуска сервера и обоих клиентов флаг 1445 передан обоим. Только владелец получил функцию 108 и снимок 11109 с картой 1, одной звездой и нулём осколков. |
| Отказы | [TCP-тест](../experiments/test_global_pneuma.py) проверяет уровень 39, отсутствие задания, попытку применить два свитка сразу, повтор с пустой сумкой и откат при отказе записи в сумку. |

При повторном входе в [основном меню](screenshots/pneuma-1214/gift-a-restored-menu.png) кнопки Pneuma не видно. Для отдельной проверки на стенде отправили 108 также перед входом в сцену и выдали второй свиток. В меню результат тот же, поэтому повторная отправка в сервер не включена. Через [Details второго свитка](screenshots/pneuma-1214/gift-a-detail.png) видны одна звезда, уровень 1, BR 73, HP 36 и Evasion 19. После Use сервер вернул изменение запаса осколков и сохранил 50 у владельца, без второй карты. Повторный вход с 50 проверен по TCP.

Характеристики на карточке не подтверждают их применение к персонажу. Назначение в строй, усиление и прохождение трёх целей задания в клиенте не проверены. У [Snowfox класса C](https://official-perfect-world-mobile.fandom.com/wiki/Pneuma) нет ведущего умения.

## Штатный Train у участника гильдии

11 декабря Global AppGallery 17990 / ASTC 3715 открыл **Guild → Benefits
→ Guild Benefits** на подготовленном участнике. При наличии только
`12035[40]=1` кнопка Train вернула **Guild Training is not available
yet**. С `12035[319]=1` открылось окно Guild Training. Поле `319`
`IsOpenGuildAddition` записывает сериализатор Global `0x42B1B2C`
с ключом `F8 13`. Уровень зала приходит в `11279[26]`.

В профиле LabTrainMember штатная кнопка **Train** отправила
`12639 {1:4,2:1,3:0}` для Pugnacity. Профиль списал 8 Contribution
и 20000 серебра, совпавшие с ценой на проверенном экране. Ответ
`10152` перевёл панель с Lv.0 и +0 на Lv.1 и +7. На повторном
входе после перезапуска локального мира клиент снова показал Lv.1,
12 Contribution и 7 серебра. При следующем нажатии показано
**Insufficient Silver Coins**. Новый `12639` не отправлялся.

Первое повышение выполнено с диагностическим флагом, повторный вход
проверил отправку `40=1` и `319=1` самим `--game-guild-training`. Для
отрисовки состава тест использовал полный авторский снимок членов.
Global считает максимум как минимум лимита уровня зала из
`GuildAddition` и лимита направления из `GuildAdditionLevelMax`.
Для Pugnacity лимит направления равен 120, а залы 1–4 дают
максимумы 2, 4, 6 и 8. Это соответствует `Guild.GetGuildAdditionMaxLv`
по адресу `0x3D05EB0` в Global 17990.

В повторном прогоне настроили зал 2 / лимит 4 для первой гильдии
и зал 1 / лимит 2 для второй. Train поднял Pugnacity до Lv.2 и +15,
списав 8 Contribution и 20000 серебра. После смены членства через
HTTP стенда и повторного входа штатный клиент показал Lv.2, +15
и Max Level 2. Нажатие Train при достаточном остатке не отправило
`12639`. SQLite сохранила вторую гильдию, ранг 2, 20 Contribution и
20007 серебра. TCP-тест отдельно подтверждает серверный отказ
повышения при достижении предела. Цены всех рангов и боевой эффект
на исходном сервере остаются открытыми.
[Перед Train](screenshots/guild-training/rtx-20261211/before.png) ·
[После перезапуска](screenshots/guild-training/rtx-20261211/restored.png) ·
[Нехватка серебра](screenshots/guild-training/rtx-20261211/insufficient.png) ·
[Пакеты](screenshots/guild-training/rtx-20261211/events.ndjson) ·
[Состояние SQLite](screenshots/guild-training/rtx-20261211/state.json) ·
[TCP-тесты](../experiments/test_authored_guild_training.py)

### Уровень слота и спутник Fate Chart

14 декабря 2026 года. [Руководство по Phantom Beast](https://game.xiaomi.com/viewpoint/1517424951_1713789072115_16) описывает развитие и мутации спутников. Условия активации Fate Chart при пустом месте в нём нет. Для следующего поиска использовали название системы из китайского меню — 命图.

В локальных данных клиента проверены две разные операции.

- Доступность позиции (`IsActiveFaze`) зависит от уровня персонажа и порога позиции в `FaZeUnit`. Для групп 0–3 в обоих наборах JD и HJ все восемь позиций каждой группы имеют одинаковый порог внутри группы. Пороги по группам составляют 239, 259, 319 и 339. В JD им соответствуют функции 294, 296, 297 и 298 без обязательной миссии.
- Выбор спутника (`GetEidolonByFazeUnitType`) для групп 1–3 относится к местам 0–2 соответственно. Отдельный расчёт `GetEidolonAttrRate` использует данные спутника и степень мутации. Выбор одного активного спутника не устанавливает состав всех трёх мест. Эти наблюдения не доказывают, что отсутствие спутника закрывает слот или обнуляет весь бонус.

В универсальном профиле порог настраивается для каждой позиции через `slot_levels`. Привязки к издателю, региону и номеру клиента нет. [Проверка HTTP и характеристик](../experiments/test_global_game.py) на уровнях 258 → 259 → 258 → 260 даёт прибавку 3 → 11 → 3 → 11 без повторной установки предмета. Значения бонусов заданы тестовым профилем. Зависимость от спутника проверена отдельно.

### Чары при смене спутника

[Описание системы 命图](https://game.xiaomi.com/viewpoint/1594471359_1729084608099_100) связывает число открытых позиций с уровнем персонажа, а долю эффекта — с мутацией спутника. Само описание не уточняет судьбу предмета при освобождении места. В локальной справке `StrDictionary` запись 201086 запрещает установку без спутника на нужной позиции, 201078 связывает действие характеристик с его размещением. Запись 200986 описывает раздельный резонанс группы персонажа и трёх групп спутников.

Универсальный профиль сервера позволяет назначать долю для каждого полученного спутника. Процент берётся из настроек, не из запроса игрока. Состав на трёх местах не зависит от выбора активного спутника. Если место освободить, сохранённый чарм временно перестаёт действовать. Он снова учитывается после назначения подходящего спутника. Снятие доступно и с пустой позиции.

В тестовом профиле каждая заполненная группа даёт 3 единицы силы и 5 за резонанс. При 30% группа спутника добавляет 2, при 80% — 6. С группой персонажа получаем 10 и 14. Округление вниз после суммирования группы, сохранение неактивной раскладки и конкретные числа бонусов — решения локального сервера. Формула округления оригинала и управление расстановкой из меню APK не проверены. [Модульные проверки](../experiments/test_fate_dependent_slots.py) · [Проверка с сервером](../experiments/test_fate_companion_deployment.py)
