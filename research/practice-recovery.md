# Поражение и возрождение через Reviving Spot

9 декабря, Global AppGallery 17990 / ASTC 3715, Windows WHPX и SwiftShader. Учебная роль PracticeProbe уровня 55 вошла в локальный Archosaur City `6/1`. Начальные значения 49/49 HP, 61/61 MP, опыт 16, серебро 950 и одна привязанная Healing Pill. [Снимок SQLite](screenshots/practice-combat/windows-reviving-20261209/initial.json) · [Выбранная цель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-reviving-20261209/target-selected-ready.png)

Два удара штатной базовой атакой уменьшили HP учебной цели с 80 до 26. Ответ цели уменьшил HP роли до 24 и затем до нуля. После `12432` и `10716` клиент показал серый экран и меню возрождения. Reviving Spot → Confirm отправил `12399 {1:5}`. До добавления поддержки этого параметра состояние сохранилось при 0 HP. [24 HP](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-reviving-20261209/after-lethal-counter.png) · [Меню](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-reviving-20261209/after-lethal-settled.png) · [Подтверждение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-reviving-20261209/after-reviving-spot.png) · [SQLite после боя](screenshots/practice-combat/windows-reviving-20261209/defeated.json)

После перезапуска на той же SQLite клиент заново показал состояние поражения. Повторный штатный запрос с параметром 5 перевёл роль в точку `186,930 / 300,010 / 182,040` в той же сцене. После подтверждения входа клиент показал 49/49 HP и обычный HUD. Опыт, серебро, предмет, MP и 26 HP цели сохранились. [Меню после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-reviving-20261209/reentry-death-menu.png) · [HUD после возрождения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-reviving-20261209/revive-live-hud.png) · [SQLite после возрождения](screenshots/practice-combat/windows-reviving-20261209/recovered.json) · [Пакеты и серверные события](screenshots/practice-combat/windows-reviving-20261209/recovery-events.ndjson)

В авторском профиле типы 2 и 5 используют одну настроенную точку. TCP-тест проверяет отказ для других типов, поражение после повторного входа и общий откат HP, MP и позиции при ошибке восстановления. Для [#13](https://github.com/CPiracy/PWMobile/issues/13) остаются исходные правила добычи NPC и результат группового боя. [Тест](../prototype/tests/game/test_global_game.py)


## Лечение до победы над целью

Global AppGallery 17990 / ASTC 3715 на `emulator-5622` (SwiftShader)
атаковал цель модели 22964 в авторской сцене Archosaur City 6/1.
Для контроля три удара снизили HP цели `110 → 83 → 56 → 29`, а HP
PracticeProbe `120 → 95 → 70 → 45`. В открытой Bag лежала одна
Healing Pill. **Use** отправило `10894 {1:0,2:1,3:1}`, сняло предмет
из слота 0 и восстановило 120/120 HP при ещё живой цели с 29 HP.

Два следующих удара уменьшили HP цели `29 → 2 → 0`. Сервер подтвердил
поражение в `10716`. SQLite сохранила пустую сумку, 95/120 HP роли,
ноль HP цели и прирост опыта с 16 до 24. Значения HP, урона и награды
заданы авторским профилем. В сохранённых исходных событиях эта модель
наблюдалась в Tellus 592/0.
Состав добычи и выдача между аккаунтами остаются в приёмке.
[Исходные точки Tellus](respawn-slot-comparison.md) ·
[HP перед лечением](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261211-healing/heal-after-attack.png) ·
[Healing Pill](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261211-healing/heal-item.png) ·
[Живая цель после лечения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261211-healing/heal-after.png) ·
[Добивание](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261211-healing/heal-kill.png) ·
[События](screenshots/practice-combat/rtx-20261211-healing/heal-events.ndjson) ·
[Результат SQLite](screenshots/practice-combat/rtx-20261211-healing/heal-final.json)

## Возрождение на месте за серебро

На RTX меню поражения Global 17990 / ASTC 3715 предлагает **Revive Onsite**
за 500 Silver Coins. Штатное подтверждение отправляет `12399 {1:0}`
(`RELIVE_ORIGINAL`). В обычной ветке **Reviving Spot** тот же клиент
отправил `12399 {1:5}`, получил назначение 6/1 и восстановил 49 HP.

В авторской сцене с `practice_recovery` и серебряным кошельком платный
запрос восстанавливает HP и MP на сохранённой точке поражения. В одной
транзакции сервер проверяет поражение и остаток, списывает 500 серебра
и меняет состояние роли. После фиксации `12643` сообщает ID роли и три
координаты, `12432` и `10716` обновляют ресурсы и состояние персонажа.
Теги `12643` сверены по сериализатору `0x41BBCB8`, общий обработчик
местоположения расположен по `0x591C00C`.
Исходная доля восстановления и порядок ответов оригинального сервера
остаются открытыми.

TCP-контроль отказал при 499 серебра, откатил списание при сбое
восстановления HP, затем один раз возродил роль и показал прежнюю точку
с 600 серебра при повторном входе. Повторный платный запрос от уже
живой роли оставил тот же баланс.

В повторном прогоне Global на `emulator-5622` (SwiftShader) роль
PracticeProbe получила два ответных удара, её HP изменились
`49 → 24 → 0`. После **Revive Onsite → Confirm** клиент восстановил
49/49 HP, кошелёк стал 450 из 950 серебра. SQLite сохранила
ту же точку в 6/1, а в записи платного ответа отсутствует новое
назначение сцены. Размер урона и награда цели в этом прогоне
заданы авторским профилем.
[Подтверждение цены](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261211-revival/paid-confirm.png) ·
[После платного возрождения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261211-revival/paid-after.png) ·
[Пакеты](screenshots/practice-combat/rtx-20261211-revival/paid-events.ndjson) ·
[Итог SQLite](screenshots/practice-combat/rtx-20261211-revival/paid-final.json) ·
[Бесплатный контроль](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261211-revival/spot-alive.png) ·
[Пакеты бесплатного контроля](screenshots/practice-combat/rtx-20261211-revival/free-events.ndjson) ·
[Регрессии возрождения](../prototype/tests/game/test_global_game.py) · [#13](https://github.com/CPiracy/PWMobile/issues/13)

## Временный эффект и Healing Pill в Etherblade

В отдельном профиле Etherblade 11/1 на Windows Global AppGallery 17990 роль Blademaster 15 уровня атаковала выбранного противника 2006667. Два обычных удара уменьшили HP цели со 120 до 110. Авторский ответный урон снизил HP роли с 49 до 38 и затем до 27. После `11412` с эффектом 8049 на 2000 мс клиент показал оранжевый щит. После `11858` с тем же экземпляром 2 щит исчез. Проверка подтверждает доставку и отображение эффекта. Условие его применения и урон заданы профилем. [Первый удар и эффект](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-effect-20261209/effect-direct-b.png) · [После окончания](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-effect-20261209/effect-direct-final.png) · [События](screenshots/practice-combat/windows-effect-20261209/effect-events.ndjson)

После боя кнопка Use для одной привязанной Healing Pill 6000 восстановила HP с 27 до 49 и освободила ячейку сумки. MP остались на 61. Отдельно проверяются правила исходной фазы, добычи и группового опыта. [Подсказка и Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-effect-20261209/effect-potion-open.png) · [HP после Use](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/windows-effect-20261209/effect-healed.png) · [Снимок роли и сумки](screenshots/practice-combat/windows-effect-20261209/effect-final.json)

## Бой, смена цели и лечение в фазе Tellus

12 декабря штатный Global AppGallery 17990 / ASTC 3715 на RTX
вошёл в Tellus `592/0`. Сервер отправил `sceneactivation=[0]` и
`OpenDynamicLevel=-1`. Две цели модели 22964 стояли на исходных
точках SceneNpc 6667 и 6671. Старт роли `82.9 / 299.72 / 96.95`
проверен на POLE.

У первой цели обычная цепочка `95101 → 95201 → 95301` снизила HP
`80 → 53 → 26 → 0`. Ответный урон снизил HP роли `49 → 38 → 27`.
Клиент показал оранжевый щит. `11412` указал эффект 8049 на 4000 мс,
а `11858` снял тот же экземпляр 2. **Use** для одной Healing Pill
отправил `10894 {1:0,2:1,3:1}`, очистил ячейку и восстановил
49/49 HP при неизменных 61 MP.

Повторный **Auto** выбрал вторую цель. Три удара уменьшили её HP
`55 → 28 → 1 → 0`. Опыт вырос с 16 до 32, конечное состояние роли
27/49 HP, сумка пуста. Урон, длительность щита и опыт заданы
лабораторным профилем. Состав и правила выдачи добычи оригинала
остаются открытыми.
[Исходная фаза](respawn-slot-comparison.md) · [#13](https://github.com/CPiracy/PWMobile/issues/13)

## Опыт и добыча в архиве исходной фазы

6 декабря штатный Global AppGallery 17990 / ASTC 3715 на Conquest
зафиксировал две победы роли второго уровня в Tellus `592/0`.
Цели модели 22964 стояли в точках SceneNpc 6671 и 6667. В каждом
бою `10639` и `11739` связывают последний удар умением 95301
с той же ролью и целью. `12937` показал «Get EXP» и 7, `11468`
передал 7 основного опыта, а `12432[9]` подтвердил `51 → 58 → 65`.
После сдачи задания 5603 отдельно начислено ещё 43 EXP.

В полном отрезке этой фазы проверены CRC 506 входящих кадров и
50 запросов. Объект добычи (`11292`), запрос и подтверждение подбора
(`10483`, `12749`) и изменение сумки (`10408`, `11606`, `11678`)
в обеих победах не наблюдались. `NpcAttr[22964]` указывает на
`DropListID=22000`, содержимое строки не найдено во встроенных
таблицах и в сохранённом индексе ASTC 3715. Для приёмки правил
добычи нужна победа с выпадением, видимость у второго участника
и результат подбора того же объекта. [#13](https://github.com/CPiracy/PWMobile/issues/13)

## Четыре победы в исходном Tellus City

13 декабря на исходном Conquest 17990 / ASTC 3718 ранее созданная гостевая Blade Soul 4-го уровня вошла в Tellus City, канал 1, с открытым заданием **Wine and Memory**. Штатный путь **карта → Monster → Lil Man-eater (Lv.1)** привёл к группе рядом с точкой `78 / 302 / 101` на карте. Номер серверного экземпляра по одному HUD установить нельзя. [Список целей](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/monster-list.png)

Ближайшую цель выбирали прицелом и поражали обычной серией Blade Soul. В четырёх боях из четырёх HUD показал **Get EXP 10**. Видимого предмета на земле или уведомления о получении предмета не появилось. Bag осталась 8/40 с теми же стаками, Knapsack — 0/40, серебро — 361. Роль получила ответный урон, здоровье после серии составило 454/470. [Bag до](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/bag-before.png) · [Bag после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/bag-after.png) · [Knapsack до](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/knapsack-before.png) · [Knapsack после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/knapsack-after.png)

В архивном прогоне роли 2-го уровня было +7 EXP. Здесь подтверждено значение для этой роли и этих четырёх побед. Правило выбора размера опыта и право подбора конкретной добычи остаются открытыми. [#13](https://github.com/CPiracy/PWMobile/issues/13)

## Reviving Spot после Ghostfire на исходном Conquest

Та же роль 4-го уровня выбрала **Ghostfire (Lv.5)** из списка Monster. После одной серии Blade Soul перестала атаковать, а Ghostfire продолжил ответные удары. При поражении клиент показал **Reviving Spot** и **Novice Revive**. Выбор **Reviving Spot → Confirm** вернул роль к Aedra Guide в Tellus City, канал 1, в точку HUD `311 / 308 / 84`. После возврата HP и MP были 470/470 и 411/411. Серебро осталось 361, а Bag — 8/40 с теми же стаками. Novice Revive отдельно не проверяли. [Поражение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/defeat.png) · [Подтверждение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/reviving-spot.png) · [Координаты](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/revived-map.png) · [Bag после возврата](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/tellus-guest-1213/revived-bag.png)

На RTX без эмулятора прошли четыре серверные регрессии. Покрыты сохранение поражения и откат при возрождении, возрождение на месте с одним списанием, однократное начисление опыта и повтор подбора после заполнения Bag и разрыва. Они используют собственные тестовые данные проекта. В [#13](https://github.com/CPiracy/PWMobile/issues/13) остаётся проверка фактического выпадения и права подбора в исходном мире. [Тесты](../prototype/tests/game/test_global_game.py)

## Смена физической цели в Tellus

10 декабря два Global AppGallery 17990 / ASTC 3715 вошли в авторский Tellus City `592/1` на RTX/KVM. Стенд поставил двух NPC в сохранённые координаты точек 6667 и 6671 из исходной фазы `592/0`. Урон 27 и стартовые 80/55 HP заданы в профиле.

Роль 18201 выбрала модель NPC 2006667 и обычной кнопкой атаки отправила `12890` с умением 42001. После удара она пешком дошла до второй точки, выбрала NPC 2006671 и отправила ещё один запрос с тем же умением. Обе сессии получили по одному обновлению `10672` на каждый удар. Первая цель потеряла 27 HP (80 → 53), вторая тоже 27 HP (55 → 28). Эффекты, смерть и подбор в этой фазе в прогон не входили. Условия исходного `592/0` и право на добычу остаются в приёмке [#13](https://github.com/CPiracy/PWMobile/issues/13). [Первая цель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261210-targets/first.png) · [Вторая цель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/practice-combat/rtx-20261210-targets/second.png) · [События двух сессий](screenshots/practice-combat/rtx-20261210-targets/target-switch.ndjson)
