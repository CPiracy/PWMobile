# Встроенный Auto Battle в Global 17990

Пути вызовов и поля пакетов сверены по `dump.cs`, ARM64 `libil2cpp.so` штатного Global AppGallery 17990 и данным JD. SHA-256 библиотеки `73e7165c0e4fd4f12fe324f46e025334ab12e031da2e4ce348c70afc8517b6bf`. На LabMint второго уровня касание Auto показало `Auto-combat is enabled at Lv.7`. В сохранённом контрольном прогоне штатного мира счётчик листьев вырос с 0/4 до 2/4 после начала боя. Запись оставляет открытым способ запуска этого боя. [Контроль игрового соединения](global-runtime.md#контроль-игрового-соединения).

## Кнопка Auto

`ChatFrameController.OnClickAutoFightBtn` (`0x30D0880`) проверяет `FunctionActive_Open(51, true)` по `0x30D0AB8`. При допуске флаг `PlayerData.IsOpenAutoCombat` переключает вызов между `OnClickAutoFight` и `OnClickStopAutoFight`. В первом случае HUD вызывает `Obj_MainPlayer.StartAutoCombat` по `0x30D0E88`. Сцена тоже может менять режим на входе. У `SceneClass[11]` поля `OpenAutoCombat` и `CancelAutoCombat` равны `-1`, поэтому `CheckSceneClassTabAutoCombate` пропускает явное включение и выключение для этой сцены.

| Сообщение | Поля и поведение клиента |
| --- | --- |
| `CG_UPDATE_AUTOCOMBAT` 11214 | `1=bAutoCombat`, `2=bIsOpenAutoCombat`, оба varint bool. `StartAutoCombat` устанавливает оба флага в `true`. Оба сеттера могут вызвать `OnAutoCombatStateChange`, который сериализует флаги и отправляет пакет по `0x3C36CF0`. При записи нужно учитывать промежуточные значения. |
| `GC_START_AUTOCOMBAT` 10919 | `1=IsOpenAutoCombat`, `2=AutoCombatState`, оба varint bool. Обработчик `0x592EE6C` при наличии главной роли и явно переданном поле 1 вызывает Start для `true` и Cancel для `false`. Поле 2 участвует в сериализации. В нативной ветке получателя читаются только признак наличия поля 1 и его значение. |
| `GC_CANCEL_AUTOCOMBAT` 11594 | Пустое сообщение. Получатель `0x58B2768` вызывает `CancelAutoCombat` для главной роли. |

## Прибытие по заданию

`MissionManager.OnMoveOverMisEvent` проверяет состояние 1 и вызывает `IsAutoBattleMis` по `0x548090C`. В этой проверке подходят типы цели `KILLMONSTER=2`, `LOOTITEM=6` и `COPYSCENE=7`, флаг `MisDictionary.AutoBattleAfterSearch=1` и, при положительном ID NPC, `NpcAttr.CombatNPC=1`. Клиент передаёт `EVENT_MIS_AUTOFIGHT` (9) с ID задания через `AutoSearchPath.FinishCallBackEvent`. У задания 321 в Global тип 6, `AutoBattleAfterSearch=1`, `SearchMove=1` и боевая цель 6191. [Условия 321](quest-runtime.md#допуск-и-создание-цели-321).

В обработчике события (`EventSystem._ProcessEvent`, ветка `0x54906DC`) клиент сбрасывает выбранную цель и вызывает `NewGuide.TryTriggerNewGuide(3, missionId, false)`. Для 321 при успешном запуске обучения и `AttackGuide=false` клиент вызывает `NewGuide.BeforeGuideSkill(false)` по `0x5490818`, открывая обучение атаке. При отсутствии сработавшего обучения переход по `0x54913B8` вызывает `StartAutoFightForNewPersForMission`. Он запускает тот же `OnClickAutoFight` напрямую, минуя проверку доступности кнопки HUD, и выставляет `PlayerAuto.m_AutoMissionTarget=1`. С этим флагом выбор может предпочитать NPC из `GetMisKillMonsterID`. `MisOption.OnStateCompleted_LogicType` вызывает `StopAutoFightForNewPersForMission` по `0x5497818` для распознанной автозадачи.

Поиск следующей точки с режимом следования отдельно может вызвать `StartAutoFightForFllowNpc(dataId)` по `0x547E894`. Этот вход устанавливает `m_FllowNpcDataID` и также вызывает `OnClickAutoFight`.

## Выбор цели и первый удар

`FixedUpdate` вызывает `UpdateAutoCombat` по `0x5535634`. Тик проверяет состояние роли и сцены, использует подходящую текущую цель либо вызывает `SeleCanAttackTar` по `0x55368FC`. `IsNeedTargetForAutoFight` проверяет живого, доступного для выбора противника и расстояние от точки автобоя. `SeleCanAttackTar` обходит локальный пул объектов, учитывает расстояние и приоритеты режима. Один живой NPC рядом позволяет наблюдать выбор однозначно.

`SelectAutoSkill` может выбрать настроенное умение. При отсутствии подходящего умения `GetBaseSkillId` (`0x5544C2C`) перебирает `MainPlayerSkillList`, извлекает базовый ID из `SkillExId`, проверяет в `SkillXmlBase` младший бит `SkillSubClass`, допустимость полёта и форму. `IsForbidSkill` проверяет выбранное умение перед возвратом. Дальше `IsSkillNeedMove` выбирает движение к цели либо `OnSelectTarget` и `ActiveCurUseSkill`. Движение уходит стандартным `CG_MOVE` 13032 с XYZ в полях 1–3. Запрос `CG_ASK_SELOBJ_INFO` 10748 с ID цели в поле 1 возможен при выборе. Вызов выбора цели и `ActiveCurUseSkill` следуют в одном тике без ожидания ответа на 10748.

Путь `ActiveCurUseSkill` → `ActiveCurUseSkillNew` → `StartSkillWithManager` отправляет обычный `CG_SKILL_USE` 12890. Поля 1 и 2 содержат varint `skillId` (`SkillExId`) и `targetId` (ID экземпляра). Поля 3–12 передают координаты и направление как fixed32. Дальнейшие ответы для анимации, HP и окончания умения описаны рядом с ручным ударом. [Базовый удар и пакеты](quest-runtime.md#базовый-удар-и-пакеты-global-17990).

## Входы и запись контрольной пробы

1. Создать копию локальной роли Blademaster (`profession=4`) с уровнем 7 и обычной формой 0. `GC_CREATE_PLAYER` 12507 читает `TransformType` из поля 50 и фракцию из вложенного поля 1.6. В пробе фракция роли равна 0. Роль должна успеть загрузить HUD и положительные характеристики здоровья. Для пробы движения ей также нужна штатная ненулевая скорость.
2. После `CG_ENTER_SCENE_OK` выдать `GC_SYN_SKILLINFO` 11754 с единственным навыком. Поля 1, 2, 7, 8, 11, 12, 13 передаются непакованными varint. Для контрольного удара значения `1=42001`, `2=0`, `7=1`, `8=0`, `11=1`, `12=1`, `13=1` означают `skillid`, индекс слота, уровень, счётчик, фактический уровень, открытие и активность. Получатель пишет `skillid` в слот `skillindex` по `0x598E8FC`. `SkillClass[401]` относится к профессии 4 и задаёт базовые ID `[420, 401]` для форм 0 и 1. У `SkillXmlBase[420]` `SkillSubClass=1025`, `TransformType=0`, `RadiusAu=2.0`. `SkillTools.GetSkillExID(420, 1)` даёт `42001`, используя множитель 100 из `.cctor`. Для формы 1 соответствующее значение `40101`. В контрольный профиль входит список навыков 11754. Синхронизацию раскладки кнопок через 12914 можно проверять отдельно.
3. Опубликовать один боевой NPC через `GC_CREATE_NPC` 10870. В поле 1 вложенный `_CHARBASEATTR` содержит поля 1 (ID экземпляра), 2 (ID шаблона), 3–5 (XYZ, fixed32), 6 (фракция), 9 (`isDie=false`), 11 (уровень), 12 и 15 (текущий и максимальный HP больше нуля). Известный шаблон `NpcAttr[6191]` имеет `CombatNPC=1`, `IsCanBeClientSel=1`, `ForceId=2`, `Level=1`. `Relation[2]` для фракции 0 даёт значение 1, которое принимает `Reputation.IsEnemy`. Для первого удара разместить цель на той же поверхности POLE в 1–1,5 м от роли. Отдельная проба с большей дистанцией может подтвердить движение к тому же экземпляру.
4. В профиле HUD оставить серверное управление режимом 10919 и 11594 выключенным. Записать исходное состояние с выключенным Auto и видимой целью. Один раз нажать Auto, записать исходящие 11214 и 12890 с временем и сверить `skillId=42001` и `targetId` с опубликованным экземпляром. Для входа должно хватать единственного касания Auto. Пакеты от ручного удара в этот интервал исключены сценарием ввода. Пробу без противника повторить с тем же HUD. Для неё ожидается переход режима без 12890.
5. Проверить квестовый вход отдельно. На роли с активной целью 321 нажать трекер и дождаться штатного прибытия. Зафиксировать экран обучения либо начавшийся Auto и сообщения до любого касания атаки. Для прохождения этого контроля важен фактический переход при прибытии, даже если обучение потребует ручной удар. Убедиться, что наступление состояния завершения снимает квестовый Auto.

В базовом сервере `66b3451` есть подтверждение входа в сцену, публикация NPC и синхронизация живых характеристик. Для контрольного боя требуются поля HP у боевого NPC и синхронизация списка навыков. Ниже приведена запись первой атаки от кнопки Auto. Движение и запуск после прибытия продолжают проверяться отдельно. [Обработчик тестового сервера](../prototype/src/pwm/game/global_game.py).

## Проверка на живом APK

Global 17990, ASTC 3715, Etherblade 11, 5 декабря 2026 года. На копии SQLite LabMint достиг уровня 7 для пробы допуска. Исходная сохранённая роль осталась второго уровня. NPC шаблона 6191 с ID экземпляра 2001314 помещён в 1,25 м на той же поверхности POLE. После подтверждения входа стенд передал 11754 для навыка 42001. Приёмник записал 11214 и 12890. В течение пробы стенд не посылал 10919, 11594, подтверждения ударов или урон.

| Фаза | Наблюдение в APK и на игровом соединении |
| --- | --- |
| Отказ на уровне 2 | На касание Auto клиент сообщил о допуске с уровня 7. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/level-2.png) |
| Исходное состояние на уровне 7 | За 72 с от подтверждения входа до включения Auto пришло 0 атак. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/level-7-before.png) |
| Одно касание Auto | `11214 {1:1,2:1}`, в ту же секунду `12890 {1:42001,2:2001314}`. С последующими тиками пришло 23 запроса до выключения, включая продолжения 42101 и 42201. На кадре видна анимация атаки. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/level-7-active.png) |
| Повторное касание Auto | `11214 {1:0,2:0}`. Один последний запрос пришёл в ту же секунду. За следующие 33 с новых атак не было. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/level-7-off.png) |

[Поля и время пакетов без данных входа](screenshots/auto-combat/level-7-trace.jsonl). Всего 24 запроса на один опубликованный экземпляр, по восемь на каждый из трёх SkillExId. Для повторяемого боевого теста можно включить Auto одним штатным касанием и дождаться 12890. Приёмку урона и наград выполнить по состоянию сервера и кадрам APK. Дополнительные пробы ниже проверяют пустой набор целей, отсутствие умения и запуск по трекеру.

## Контроль без цели и без навыка

На Windows AVD 5582 использовали Global 17990, ASTC 3715 и копию LabMint уровня 7 в Etherblade 11. В обоих случаях режим переключался касанием Auto. В журнале обе пары `CG_UPDATE_AUTOCOMBAT` 11214 имеют поля `{1:1,2:1}` при включении и `{1:0,2:0}` при остановке. В журнале нет серверных сообщений запуска либо остановки Auto и подтверждений удара.

| Условие | Длительность и игровой обмен | Кадры |
| --- | --- | --- |
| Без враждебной цели, навык 42001 в списке | Auto оставался включён 23,483 с. Запросов выбора цели 10748, атаки 12890 и движения 13032 было по нулю. | [Включён](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/5582-no-target-active.png) · [Выключен](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/5582-no-target-off.png) |
| Lil Man-eater на расстоянии 1,25 м, список навыков очищен | В той же сцене клиент получил пустой 11754, затем 10870 для NPC 6191 с ID экземпляра 2001314. До первой попытки выключения прошло 31,708 с. Предупреждение о низком FPS задержало выключение, которое зарегистрировано через 105,551 с после включения. Запросов 10748, 12890 и 13032 было по нулю. | [До](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/5582-no-skill-before.png) · [Включён](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/5582-no-skill-active.png) · [Выключен](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/5582-no-skill-off.png) |

Кадры показывают состояние Auto, персонажа и NPC. Земля в Windows AVD отрисовалась частично. Время и поля сообщений сохранены без данных входа. [Журнал обеих проб](screenshots/auto-combat/5582-controls.jsonl)

## Офлайн-проверка сохранённых прогонов

```bash
python3 -B experiments/verify_auto_battle_archive.py
uv run --directory prototype --locked python -B -m pytest tests/tools/test_verify_auto_battle_archive.py -v
```

У прогона с целью в архиве 23 запроса атаки между строками включения и остановки. Строка ещё одного запроса идёт сразу после строки остановки с той же секундной отметкой. Порядок строк проверяется отдельно от времени. До записанного конца наблюдения через 33 секунды дальнейших запросов нет. В контролях без цели и без навыка зафиксировано по нулю запросов за 23,483 и 105,551 секунды соответственно. В контрольных записях нет отдельной отметки времени наблюдения после остановки.

Проверка читает опубликованные очищенные JSONL. Для свежих записей используйте отдельную проверку ниже.

### Проверка нового прогона

Передайте три очищенных журнала из одного локального стенда в отдельном каталоге `autorun`. Файлы называются `with_target.jsonl`, `without_target.jsonl` и `without_skill.jsonl`.

```bash
python3 -B experiments/verify_auto_battle_archive.py --live autorun
```

В каждом журнале отметьте подготовленную цель и навык в `lab_autobattle_fixture` до включения. У отсутствующей цели или навыка поле опущено либо равно `null`. У переключений `game_auto_probe_state` запишите `active`, у всех попыток `game_auto_probe_attack_attempt` — `target_id`. Завершите журнал событием `lab_trace_observation_end` через не менее 33 секунд после Stop. В опыте с целью учитывается фактическое число запросов внутри активного интервала, оно должно быть больше нуля. В двух контролях ожидается ноль. Порядок строк определяет границу Stop, включая строки с одной временной отметкой.

Синтетический тест проверяет новый формат, случай с одной допустимой атакой, позднюю атаку, отсутствие конечной отметки и слишком короткое наблюдение. [Офлайн-проверка](../prototype/tests/tools/test_verify_auto_battle_archive.py)

#### Свежий прогон Auto 9 декабря

Использованы Global AppGallery 17990, ASTC 3715 и выделенный Windows AVD с сетью только loopback. Во всех случаях LabCycle уровня 7 вошёл в Etherblade 11. Для каждого опыта использовалась отдельная SQLite. Перед измерением проверяли наличие цели и доступного умения. В измеряемом окне нажимали только Auto и Stop. Монотонный таймер наблюдал каждый случай не менее 34,2 с после серверной отметки Stop.

| Условия | `12890` до Auto / при Auto / после Stop | Попадания при Auto / после Stop | Доказательства |
| --- | ---: | ---: | --- |
| Цель и умение | 0 / 22 / 2 | 8 / 0 | [Трасса](screenshots/auto-combat/live-20261209/with_target.jsonl) · [Попадания](screenshots/auto-combat/live-20261209/target-hits.ndjson) · [Auto](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/live-20261209/target-active.png) · [Первый кадр после Stop](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/live-20261209/target-stop-first-frame.png) · [Конец окна](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/live-20261209/target-observation-end.png) |
| Без цели | 0 / 0 / 0 | 0 / 0 | [Трасса](screenshots/auto-combat/live-20261209/without_target.jsonl) · [После Stop](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/live-20261209/no-target-stop.png) |
| Без навыка | 0 / 0 / 0 | 0 / 0 | [Трасса](screenshots/auto-combat/live-20261209/without_skill.jsonl) · [После Stop](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/live-20261209/no-skill-stop.png) |
| Цель и умение, отдельный повтор | 0 / 21 / 0 | 7 / 0 | [Трасса](screenshots/auto-combat/live-20261209/with_target_repeat.jsonl) · [Попадания](screenshots/auto-combat/live-20261209/target-repeat-hits.ndjson) · [После Stop](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/live-20261209/target-repeat-stop.png) |

В первом опыте два запроса записаны в 03:35:08 МСК через одну секунду по времени журнала после Stop. На первом кадре после выключения Auto ещё подсвечен и видна анимация. В конце окна кнопка серая. В отдельном повторе цель и навык были прежними, но после Stop новых запросов не было. Это расхождение сохраняет критерий Auto открытым. Скрипт проверки возвращает код 2 для первых трёх файлов с сообщением `with_target: attack request outside the Auto interval`.

```bash
python3 -B experiments/verify_auto_battle_archive.py --live research/screenshots/auto-combat/live-20261209
```

После прогона временный AVD и сервер остановлены. Порты прогона освобождены, а SHA-256 исходных образа AVD, SQLite и APK совпали до и после. Отдельный проход Forge Store подтвердил отрицательный код, повторный вход с прежним балансом и завершение временного устройства. Тогда в #121 осталось расхождение запросов Auto после Stop. [Восстановление Forge Store](ui-acceptance.md#отказ-записи-в-forge-store) · [#121](https://github.com/CPiracy/PWMobile/issues/121)

### Строгий повтор трёх сценариев Auto

9 декабря на штатном Global 17990 / ASTC 3715 выполнили три новых входа с независимыми SQLite на изолированном Windows AVD. Каждая роль отдельно подтвердила сцену 11. В двух сценариях умение 42001 было доступно. Цель 2212101 размещалась рядом с ролью только в положительном контроле и опыте без доступного умения. В опыте без цели та же цель существовала только в другой сцене. Таймер Auto не управлялся сервером. В журнал вошли все запросы Auto от тестовой роли, включая отказы.

| Условия | Auto → Stop, МСК | Запросы 12890 до / между / после | Наблюдение после Stop | Материалы |
| --- | --- | --- | --- | --- |
| Цель и умение | 06:11:06 → 06:11:18 | 0 / 21 / 0 | 34,411 с | [Трасса](screenshots/auto-combat/strict-20261209/with_target.jsonl) · [Auto](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/strict-20261209/with_target-active.png) · [Stop](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/strict-20261209/with_target-stopped.png) · [Попадания](screenshots/auto-combat/strict-20261209/target-hits.ndjson) |
| Без цели | 06:15:30 → 06:15:42 | 0 / 0 / 0 | 34,962 с | [Трасса](screenshots/auto-combat/strict-20261209/without_target.jsonl) · [Auto](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/strict-20261209/without_target-active.png) · [Stop](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/strict-20261209/without_target-stopped.png) |
| Без навыка | 06:20:41 → 06:20:53 | 0 / 0 / 0 | 35,202 с | [Трасса](screenshots/auto-combat/strict-20261209/without_skill.jsonl) · [Auto](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/strict-20261209/without_skill-active.png) · [Stop](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/auto-combat/strict-20261209/without_skill-stopped.png) |

В положительном контроле сервер принял семь попаданий, HP цели снизились с 200 до 193. В обоих отрицательных контролях запросов не было. Строгая проверка трёх полных трасс возвратила код 0. Критерий прежний. Проверка отклоняет любой запрос вне интервала Auto, включая запрос после Stop в ту же секунду журнала. Архив первого опыта с двумя поздними запросами сохраняется. [Результат проверки](screenshots/auto-combat/strict-20261209/verification.json) · [Правила проверки](../experiments/verify_auto_battle_archive.py) · [#121](https://github.com/CPiracy/PWMobile/issues/121)

```sh
python3 -B experiments/verify_auto_battle_archive.py --live research/screenshots/auto-combat/strict-20261209
```

После прогона в 06:23:13 МСК выделенные AVD, локальная служба, пробросы и ADB остановлены. Хэши исходной SQLite, базового диска и проверяющего инструмента совпали до и после. [Журнал завершения](screenshots/auto-combat/strict-20261209/cleanup.txt)

## Прибытие и бой по трекеру 321

На Mesa у LabMint второго уровня нажатие активной строки `Man-Eater Leaf` привело к NPC и открыло штатное обучение. После синхронизации слота 0 через 12914 повторное нажатие трекера запустило 12890 до отдельного касания кнопки удара. HUD Auto оставался выключенным, в этой серии 11214 отсутствовал. Сервер принял два удара, а цель стала `2/4`. На втором NPC отдельно подтверждена ручная атака, после которой 11827 отметил цель выполненной.

Тест с доступной целью и изученным умением можно запускать штатной кнопкой Auto на допущенной роли. Для новой роли трекер сначала может открыть обучение, поэтому в тесте нужно наблюдать эту ветку и боевые пакеты. Сервер здесь подтверждает урон, прогресс и награду. Следующие работы по бою охватывают ответ NPC, лечение, смерть и совместную добычу. [Кадры и трасса 321](quest-runtime.md#живой-цикл-задания-321)

[#117 — автономный выбор цели](https://github.com/CPiracy/PWMobile/issues/117) · [#114 — обычный бой и добыча](https://github.com/CPiracy/PWMobile/issues/114)
