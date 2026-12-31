# Приглашение в обычную группу Global 17990

Целевой профиль — Global AppGallery 1.799.0 (17990), ARM64, ASTC 3715.
Контекстное **Invite** у выбранной роли вызывает
`PopMenuController.OnClickInviteTeam` (`0x2DDFFF8`), затем
`GameInterface_Team.InviteOtherJoinMyTeam` (`0x57B4160`) и
`Obj_MainPlayer.SendTeamInvitePak` (`0x5586304`).
[Критерии #9](https://github.com/CPiracy/PWMobile/issues/9)

## Поля и обработчики клиента

| Пакет | Поля обычной группы | Основание в APK |
|---|---|---|
| 11649 `CG_REQ_TEAM_INVITE` | 1 — GUID адресата (повторяемый varint), 2 — цель, 3–4 — уровни | Сериализатор `0x412B3A4`; контекстное меню передаёт один GUID. `Team..ctor` задаёт для новой группы цель `-1` и минимум `1`. |
| 11422 `GC_JOIN_TEAM_INVITE` | 1–3 — GUID, имя и код пригласившего, 4–5 — класс и экземпляр сцены, 7 — цель, 8–9 — GUID и имя лидера, 10–11 — ID отряда и приглашение полным составом | Сериализатор `0x413EAC0`; `ReceivePacket` `0x58E7C6C` копирует данные приглашения и открывает диалог на 30 секунд. |
| 12720 `CG_JOIN_TEAM_INVITE_RESULT` | 1 — решение, 2 — системный ответ, 3–5 — GUID, имя и код пригласившего, 6–7 — ID отряда и флаг полного состава | Сериализатор `0x413FA70`. `AgreeTeamInvite` `0x58E9140` выставляет решение 1 и системный ответ 0. `DisagreeTeamInvite` `0x58E8ED8` выставляет решение 0. |
| 11665 `GC_TEAM_SYNC_TEAMINFO` | 1–4 — ID, цель, диапазон уровней. 5–17 — параллельные списки GUID, имени, уровня, профессии, HP, максимума HP, класса и экземпляра, трёх координат (fixed32), состояния и пола. 20 — ориентация каждого участника, 21–22 — по шесть значений основной и дополнительной ориентации, 26 — ID отряда | Сериализатор `0x4138628`, `Team.UpdateTeamInfo` `0x57BBB20`. Клиент берёт лидера из первого слота, проверяет шестой слот на заполненность и не учитывает состояние 2 в счётчике участников в сети. ID группы `-1` сбрасывает состав. При сбросе клиент читает все шесть значений полей 21 и 22. |
| 10936 `GC_TEAM_RET_ACCEPT` | 1 — GUID участника, 2 — ID группы | Сериализатор `0x441FF68`, `ReceivePacket` `0x5991968`. Для своего GUID клиент открывает экран группы, когда состав с этим ID уже загружен. |
| 10775 `CG_REQ_TEAM_LEAVE` | Пустое тело | Сериализатор `0x412CC14` сразу возвращает управление. Базовый обработчик 11748 `GC_TEAM_LEAVE` использует только ветку IFix. |

Адреса можно сверить по соответствующим `dump.cs` и `libil2cpp.so` с
[`trace_il2cpp_arm64.py`](../experiments/trace_il2cpp_arm64.py). В девяти
сохранённых гостевых сессиях Conquest с квестами, навыком и торговлей
кадры перечисленных команд группы не обнаружены.

`TeamMemberItem.SetData` (`0x35CC800`) показывает обычного участника с
состоянием 0, значок следования при 1 и отметку отсутствия при 2.

## Сервер стенда и сверка

В режиме `--game-scene-players` сервер выдаёт приглашение готовой роли
и проверяет ID пригласившего, получателя и код по SQLite. Код в протоколе
содержит локальный ID приглашения, а срок его действия соответствует
30 секундам клиентского диалога. После принятия сервер публикует полный
состав обеим ролям. После выхода он сбрасывает состав ушедшей роли и
публикует оставшийся состав. После подтверждения сцены при новом входе
сервер читает состав из той же базы. Приглашение разрешено в обычную
группу без выбранной цели.

PW 1.7.6 на ревизии `c0992a29c0848de4de139a8958ceb11edcf2d38b`
проверяет ожидающее приглашение и его номер перед вступлением, удаляет его
при отказе и обновляет состав. При выходе лидера из группы с тремя и
более участниками классика сначала назначает преемника, а группу из
двух ролей распускает. Стенд использует существующие SQLite-правила
группы, включая сохранение оставшейся роли как лидера. Порядок
назначения лидера, поведение группы из одной роли, отказы и срок на
штатном сервере Global требуют проверки.
[Приглашение и отказ в 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/playerteam.cpp#L222)
· [Выход лидера в 1.7.6](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/playerteam.cpp#L897)

### Откат передачи лидерства

При выходе лидера по `10775` SQLite раньше могла сохранить удалённое членство, если обновление лидера было пропущено. В TCP-регрессии теперь оба участника, прежний лидер и ожидающее приглашение сохраняются при откате. Ни один участник не получает подтверждение нового состава.

После перезапуска лидер видит прежний отряд. Штатный повтор передаёт роль лидера оставшемуся участнику в том же отряде, отзывает ожидающее приглашение и не меняет состав при следующем повторе. Нативная очередь подземелья остаётся открытой. [Тесты](../prototype/tests/game/test_global_game.py) · [#81](https://github.com/CPiracy/PWMobile/issues/81)

### Присутствие при переподключении

В TCP-тесте на Windows два аккаунта образуют группу на временной SQLite.
После закрытия соединения участника лидер получает прежний состав с
состояниями `0, 2` в поле 16. После повторного входа участника в тот же
процесс оба получают `0, 0` с тем же ID группы и порядком ролей.
Живой прогон позже подтвердил обе отметки на двух APK. [Снимки и журнал Party](world-chat.md#party-при-смене-состава-на-rtx)
[Тест](../prototype/tests/game/test_global_game.py) · [#9](https://github.com/CPiracy/PWMobile/issues/9)

## Проверки

TCP-тест с тремя аккаунтами проверяет приглашение, истечение, отказ,
чужой и повторный ответ, лидера в первом слоте, оба списка после
вступления и выхода, повторное вступление и восстановление после
перезапуска. [Сценарий TCP](../prototype/tests/game/test_global_game.py)

### Два локальных клиента

6 декабря 2026 года LabPartyB и LabPartyA вошли в Tellus City (592/1)
на Global 17990 / ASTC 3715. LabPartyB создал группу через **Create Party**.
LabPartyA отправил сообщение в **World**, а LabPartyB выбрал **Invite**
из меню автора. LabPartyA нажал **Agree**. Оба клиента показали
LabPartyB первым в составе. После **Leave → Confirm** на устройстве
лидера оставшаяся роль получила управление **Rally** и **Unfollow**.
У вышедшей роли снова доступна кнопка **Create Party**.

[Создание](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/create-party.png) ·
[Приглашение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/invitation.png) ·
[Состав A](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/roster-a.png) ·
[Состав B](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/roster-b.png) ·
[Передача лидерства](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/leader-after-leave.png) ·
[После выхода](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/former-leader-left.png) ·
[Пакеты](screenshots/native-party/protocol.jsonl)

Правило исходного Global при выходе лидера из группы из двух ролей остаётся открытым.
[Приёмка #9](https://github.com/CPiracy/PWMobile/issues/9)

### Жизненный цикл группы в трёх Global APK

8 декабря 2026 года три Global AppGallery 17990 / ASTC 3715 вошли в Tellus City (592/1) на RTX и сервере `9eb6fb5`. На отдельной SQLite все три синтетические роли начали без группы. A и B нажали **Create Party** и получили разные группы. Приглашения отправляли командой **Invite** у автора обычной реплики World. Время в таблице указано в UTC.

| Время | Действие | Состояние после действия |
| --- | --- | --- |
| 12:52–12:53 | B и A создали группы. C снял галочку десятиминутного ограничения и нажал **Decline** у приглашения B. [Группа B](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/b-created-party.png) · [Группа A](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/a-created-party-confirmed.png) · [Отказ C](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-decline-unchecked.png) | Клиент отправил явный отказ. У C не появилось членство, соответствующее приглашение удалено. |
| 12:54:28–12:54:59 | C оставил приглашение A без ответа. После 30 секунд окно исчезло, приложение само отправило отказ. [Отсчёт](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-expiry-countdown.png) · [После истечения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-expiry-after.png) | Членство не изменилось. Срок строки уже истёк, следующее приглашение удалило её при очистке. |
| 12:55:49–12:56:02 | A и B отправили приглашения C с интервалом две секунды. Одно окно у C сначала показало A, затем B. C нажал **Agree** для B, прежнее окно больше не появилось. [Приглашение A](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-competing-first.png) · [Приглашение B](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-competing-second.png) | Обе записи были активны до ответа. После ответа C состоял только в группе B, обе записи закрыты. A по-прежнему один. B и C показали одинаковый порядок состава. [Состав A](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/a-competing-roster.png) · [Состав B](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/b-competing-roster-confirmed.png) · [Состав C](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-competing-roster-confirmed.png) |
| 12:57:03–12:59:07 | C вышел и повторно принял новое приглашение B в ту же группу. Затем B вышел через **Leave → Confirm**. [Выход C](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-left-group.png) · [Повторное вступление](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-rejoined-same-group.png) · [Лидер C](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-leader-transferred.png) | Сохранился ID группы. После выхода B роль C осталась единственным участником и получила управление лидера. |
| 12:59:58–13:00:17 | C пригласил свободного B, затем сам вышел. У B ещё было открыто окно, он нажал **Agree** до срока приглашения. [Роспуск у C](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-disbanded.png) · [Старое окно B](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/b-stale-dialog.png) · [После Agree](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/b-stale-answer-refused.png) | Выход C удалил группу и ожидающее приглашение. Сервер получил запоздалое согласие и сохранил B и C без группы. |
| Повторный вход | B и C получили свежие локальные билеты и заново выбрали те же роли. [B](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/b-relogin-no-party.png) · [C](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261208-lifecycle/c-relogin-no-party.png) | Оба APK показали **Create Party**. В SQLite осталась только независимая группа A без ожидающих приглашений. |

Прогон подтверждает групповой сценарий #9 и восстановление для #58. Отказ запоздалому согласию после роспуска проверен отдельным действием в том же прогоне. В Global показано одно окно и одно согласие. Обработка конкурирующих запросов проверена ниже. [События и состояния](screenshots/native-party/rtx-20261208-lifecycle/lifecycle-evidence.json) · [#9](https://github.com/CPiracy/PWMobile/issues/9) · [#58](https://github.com/CPiracy/PWMobile/issues/58)

## Конкурирующие приглашения в трёх APK

9 декабря три Global 1.799.0 / ASTC 3715 на RTX вошли в Tellus City `592/1` на стенде `90ae28225bf7`. Две отдельные группы отправили приглашения одному персонажу через World. SQLite перед ответом содержала оба приглашения. Две доставки `11422` разделили 964,973 мс. На экране получателя имя в одном приглашении сменилось с LabInviteA на LabInviteB. Вкладка System не показала списка приглашений. [Первое приглашение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261209-competing/current-a-then-b-c-first.png) · [Второе приглашение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261209-competing/current-a-then-b-c-second.png)

Две команды касания Agree начались с интервалом 42,75 мс. Клиент отправил один `12720` для второго приглашения. LabInviteB и LabInviteC получили одинаковый `11665`, LabInviteA остался один. В SQLite у получателя было одно членство, ожидающих приглашений 0. В дополнительном прогоне второе приглашение дошло за 228,3 мс до согласия и также заменило первое. Отдельное подтверждение вытесненного приглашения в проверенных экранах недоступно. Два автоматических сценария на той же ревизии проверили конкурирующие ответы и одно членство. [Состав A](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261209-competing/a-current-roster.png) · [Состав B](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261209-competing/b-current-roster.png) · [Состав C](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-20261209-competing/c-current-roster.png) · [Касания](screenshots/native-party/rtx-20261209-competing/current-a-then-b-input.log) · [Пакеты](screenshots/native-party/rtx-20261209-competing/events-90ae.ndjson) · [SQLite](screenshots/native-party/rtx-20261209-competing/state-observations.jsonl) · [#58](https://github.com/CPiracy/PWMobile/issues/58)

Согласованная приёмка учитывает штатную замену окна в трёх APK и обработку двух конкурирующих подтверждений в TCP. После успешного вступления сервер удаляет оставшиеся ожидающие приглашения. Доставка извещения первому инициатору при замене окна в этих проверках отсутствует. Клиентский `12720` с решением `0` наблюдался при ручном Decline и при истечении времени окна, а замена окна сама по себе такого запроса не послала. В английском словаре обычной группы строка `9006` описывает отказ игрока, `9002` и `9015` сообщают о состоявшемся членстве в группе. Для автоматической замены до решения пригодна нейтральная причина недоступности приглашения. В ARM64 `12409 GC_ACTIVITYNOTICE` выводит бегущее уведомление, `12387 GC_MSG_BOX` открывает окно с подтверждением. Какой канал использует обычная группа для этого случая, ещё предстоит подтвердить. [Критерии #58](https://github.com/CPiracy/PWMobile/issues/58) · [Серверные переходы](../prototype/src/pwm/game/global_party.py)

## Серверная очередь приглашений

Локальный игровой сервер держит до 16 приглашений получателя в памяти и
отправляет их по одному в порядке поступления. Ожидание ограничено пятью
минутами. С начала отправки `11422` у получателя есть 30 секунд на ответ.
Отказ продвигает очередь сразу. Истечение срока или роспуск группы
обрабатывает серверная проверка подключений, которая проходит каждые пять секунд.

Согласие сохраняет членство и удаляет оставшиеся HTTP-приглашения в одной
транзакции SQLite, после чего сервер очищает игровую очередь. При новом входе
снимается прежнее показанное приглашение, а действующие ожидающие остаются.
После перезапуска игровая очередь пуста. Локальные TCP-тесты проверяют
в том числе запоздалый ответ и разрыв до отправки. [Сценарии TCP](../prototype/tests/game/test_global_game.py)

На Windows `emulator-5582` в Global AppGallery 17990 / ASTC 3715
два TCP-отправителя LabQueueA и LabQueueB пригласили получателя в штатном APK
с интервалом 3,60 с. Пока B ожидал, открытое окно A сохранилось. Нажатие
Decline открыло B, а Agree показало состав B и получателя. В очереди в памяти
наблюдались обе записи, SQLite в этот момент вернула ноль приглашений
получателя. B получил тот же состав по TCP. [Первое окно](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/windows-fifo-20261209/02-a-while-b-queued.png) · [Второе окно](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/windows-fifo-20261209/03-b-after-decline.png) · [Состав](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/windows-fifo-20261209/04-c-roster-v3.png) · [События](screenshots/native-party/windows-fifo-20261209/queue-wire.ndjson) · [Получение TCP](screenshots/native-party/windows-fifo-20261209/senders.ndjson) · [Сохранённое состояние](screenshots/native-party/windows-fifo-20261209/group-result.json)

### Проверка Guest на сервере издателя

9 декабря исходный AppGallery APK с кодом версии 17990 на отдельном Android
прошёл штатную загрузку и показал ревизию `1.799.0.3718`. После нажатия
Sign in with Guest издатель вернул `Your region is not supported (20024301)`.
До выбора мира и обмена приглашениями прогон не дошёл. [Ответ Guest](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-party/rtx-guest-20261209/guest-region.png)

## Серверная очередь заявок в группу

Обычная заявка `10058` указывает одного участника. Сервер находит действующего лидера и хранит до 16 заявок в памяти в порядке поступления. Только на первую допустимую заявку он отправляет лидеру `11993`, а заявителю `12563` с активным состоянием. Срок ответа составляет 30 секунд с постановки запроса на отправку. Остальные заявки ожидают до восьми минут. Штатная кнопка отказа закрывает окно локально, поэтому следующий запрос после неё появляется по истечении срока.

Согласие `12994` сверяется с показанной заявкой, подтверждёнными входами обоих персонажей и сохранённой ревизией лидерства. Сервер сначала фиксирует членство в SQLite, затем рассылает состав `11665`, снимает активное состояние `12563` и продвигает очередь. После ошибки записи лидер может повторить ответ. TCP-тесты проверяют FIFO, истечение срока, повторный вход, смену лидера туда и обратно, откат при фиксации и одинаковый состав у участников. Нажатия в штатном APK остаются в приёмке. [Сценарии TCP](../prototype/tests/game/test_global_game.py) · [#9](https://github.com/CPiracy/PWMobile/issues/9) · [#81](https://github.com/CPiracy/PWMobile/issues/81)
