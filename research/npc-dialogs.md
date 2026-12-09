# Обычные диалоги NPC в Global

Сверка сделана без эмулятора по Global AppGallery 1.799.0 (17990), ARM64 и английским таблицам ASTC 3715. Из 1677 записей `NpcDialog_JD` 237 помечены `DIALOGTYPE_OPTION=0`, остальные 1440 относятся к `DIALOGTYPE_MISSION=1`. Во всех строках `NpcAttr_JD` нашлись 2241 положительная ссылка на 1596 разных диалогов. Каждая ссылка разрешилась. Из 206 связанных с NPC функциональных записей в 175 есть текст хотя бы одного варианта, 152 из этих 175 имеют именованный ID в `DIALOGID_OPT`. Наличие записи и текста показывает состав данных. Доступность конкретному персонажу определяется в клиенте и, для сетевых действий, проверяется при выполнении операции.

| Семейство | Запись и NPC | Действие после выбора |
| --- | --- | --- |
| Хранилище | `381`, Bank Clerk `3419`, General Qin `5683` | `OnStoragePackOpen` открывает окно. Перенос предмета отправляется отдельно (`10404`, `12535`). `Farewell!` закрывает разговор. [Проверка Bank Clerk](inventory.md#личный-depot-на-стенде) |
| Торговля | `1408`, Forger `22505`; `645`, Jaxon `1567`; `668–673`, City War NPC | Пункты ведут в штатные экраны соответствующих магазинов. У Forger покупка прошла по выделенной операции магазина. [Проверка Forger](ui-acceptance.md#вход-от-forger-в-global-17990) |
| Перемещение | `114`, Jackal `5422`; `814`, Plato `3600`; `1014`, Payload Receptionist | Выбор маршрута или выхода пересылает действие соответствующей системе. Для AirBus уже есть отдельный сценарий приёмки. [AirBus](ui-acceptance.md#посадка-у-arne-в-tellus-city) |
| Гильдия и совместные действия | `80`, Guild Hall Manager `3385`; `81`, Depot Manager `3386`; `290`, Tree of Circle `3481`; `517`, Moon Cupid `11091` | Строительство, организация круга и брак. Требования к роли, членству и правам проверяются отдельно по операциям. |
| События и матчи | `314`, Patriot `3415`; `318`, Claudius `3416`; `319`, Conrad `3417` | Регистрация, описание, вход и получение награды. У Claudius отдельные пункты регистрации соло, в группе и входа в зал. |
| Сюжет и задания | `NpcDialog.MisID1…100`, записи `MisBase` и состояние задания | `NpcDialog.ShowMission` и `PopNpcDialog` выбирают доступные принятие, сдачу и вход в сцену. Штатный клиент может затем открыть функциональные пункты. [Проверка трекера](quest-runtime.md#пакетный-прогон-трекера) |

## Как сервер может управлять видимостью

`NpcDialog.ShowDialog` (`0x44C3604`) проверяет специальные ветки и возможность открыть окно, затем пробует сюжетное действие и функциональный вариант. `NpcDialog.ShowOption` (`0x44C3958`) вызывает `OptionLogic.Check_ShowOption` (`0x4389514`) перед `ShowOptionUI`. Для действий предусмотрены четыре отдельных обработчика `OptionLogic.OnOpt_1…4`.

| Сообщение | Поля protobuf | Проверенное поведение ARM64 |
| --- | --- | --- |
| `GC_DIALOG_OPTION_TOGGLE` `12794` | `1 dialogId` (`int32`), `2 optionId` (`int32`), `3 isActive` (`bool`) | Обработчик `0x58C45BC` вызывает `EnableOption` или `DisableOption`. `OptionOverride` хранит булевы состояния четырёх исходных позиций по ID диалога и уплотняет видимые подписи в `OverrideOpt`. |
| `CG_DIALOG_OPTION_CLICK` `10922` | `1 dialogId` (`int32`), `2 optionId` (`int32`) | `OptionOverride.OnOpt` (`0x44C692C`) отправляет запрос, когда для диалога есть переопределение и выбранная видимая позиция сопоставлена исходной. Например, для разрешённых исходных позиций 2 и 4 нажатие второго видимого пункта кодируется исходной позицией 4. Для диалога без переопределения этот метод завершает работу до формирования `10922`. |

`OnOpt_1` после вызова `OptionOverride.OnOpt` продолжает штатный поиск локального обработчика `OptionLogic`. Серверные операции магазина, склада или задания имеют собственные пакеты. `10922` сообщает выбор, а его поля сами по себе не подтверждают допуск или результат любой из этих операций. Для реализации динамического правила нужно наблюдение первого реального `12794` у конкретного NPC, связанного `10922` и результата. Отдельно стоит проверить повторное открытие, смену сцены и новый вход. Нужен также сценарий, где скрытие первого пункта позволяет отличить видимый индекс от исходного.

Ближайший проверяемый аналог в Classic 1.7.6 — `vendor_executor::SendRequest`. Перед обращением к NPC-сервису он проверяет запрос, средства и сумку, а на этапе выдачи проверяет условия повторно. Это подтверждает разделение кнопки и серверной операции. Идентификаторы и переопределение видимости здесь взяты из Global. [Исходник Classic](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/serviceprovider.cpp)

## Воспроизведение

1. В `ResData/EN/Table` взять строки с числовым `Id` из `NpcDialog_JD.txt` и `NpcAttr_JD.txt`. Соединить по `NpcAttr.DialogID = NpcDialog.Id`. Для `Type=0` посчитать непустые `OptionText1…4` и сопоставить ID с `DIALOGID_OPT` в `dump.cs`.
2. Сверить ARM64-библиотеку. SHA-256 исходного `libil2cpp.so` — `73e7165c0e4fd4f12fe324f46e025334ab12e031da2e4ce348c70afc8517b6bf`.
3. Прогнать [ARM64-трассировщик](../experiments/trace_il2cpp_arm64.py) на RVА `0x44C3604`, `0x44C3958`, `0x4389924`, `0x58C45BC`, `0x44C692C`, `0x44C6B2C`, `0x4C3FEC0` и `0x4C40974`. Два последних адреса проверяют номера полей сериализаторов.

## Bank Clerk после повторного входа

9 декабря 2026 года LabForger вошёл в Archosaur City 6/1 на Windows AVD с Global AppGallery 17990 / ASTC 3715 и локальным сервером. У Bank Clerk (NPC 3419, диалог 381) клиент показал «Do you have a magic cube?» и два варианта. «Farewell!» вернул в HUD. При повторном обращении «Open the Depot» открыл пустой личный склад на 25 ячеек. [Диалог](screenshots/npc-dialogs/bank-clerk-20261209/bank-dialog.png) · [После Farewell](screenshots/npc-dialogs/bank-clerk-20261209/farewell-hud.png) · [Пустой Depot](screenshots/npc-dialogs/bank-clerk-20261209/depot-empty.png) · [Начальное состояние](screenshots/npc-dialogs/bank-clerk-20261209/before-deposit.json)

Касание Healing Pill ×4 вызвало запрос 10404. Привязанный стак с GUID 3 переместился из Bag в Depot. Затем процесс клиента остановили, локальный сервер перезапустили на той же SQLite и через экраны Start и Enter заново вошли той же ролью по новому локальному билету. После второго ACK сцены 6 клиент показал стак в Depot. Касание стака отправило 12535 и вернуло его в исходный слот Bag с тем же GUID, количеством и привязкой. River Journey в соседнем слоте сохранился. [После переноса](screenshots/npc-dialogs/bank-clerk-20261209/depot-deposited.png) · [После входа](screenshots/npc-dialogs/bank-clerk-20261209/depot-after-reentry.png) · [После возврата](screenshots/npc-dialogs/bank-clerk-20261209/depot-after-withdraw.png) · [Нормализованный журнал](screenshots/npc-dialogs/bank-clerk-20261209/native-trace.ndjson)

SQLite подтверждает состояние [после переноса](screenshots/npc-dialogs/bank-clerk-20261209/after-deposit.json), [после перезапуска сервера до входа](screenshots/npc-dialogs/bank-clerk-20261209/after-restart-before-entry.json), [после повторного входа](screenshots/npc-dialogs/bank-clerk-20261209/after-reentry-before-withdraw.json) и [после возврата](screenshots/npc-dialogs/bank-clerk-20261209/after-withdraw.json). Перенос и восстановление покрывает TCP-регрессия `test_bank_clerk_moves_a_whole_stack_and_restores_the_depot_after_restart`. Прогон подтверждает одну ветку обычных диалогов. Для полной приёмки остаются остальные семейства и проверка условий доступности. [#73](https://github.com/CPiracy/PWMobile/issues/73)

## Forger после закрытия диалога и повторного входа

9 декабря 2026 года свежая Blade Soul LabShopEs вошла в Tellus City 592/1 на локальном стенде Global AppGallery 17990 / ASTC 3715 с Español. Forjador 22505 показал функциональную реплику и единственный пункт Comprar arma из ES NpcDialog[1408]. Касание фона закрыло разговор. Повторный выбор Comprar arma открыл Forge Store, а закрытие витрины сохранило пустую сумку и 100 серебра. Ни один из этих шагов не отправил запрос покупки. В этом обычном диалоге отдельный `10922` не наблюдался.

При следующем открытии одно нажатие Comprar вызвало `12131 [8,0,1]`. Сервер списал 50 серебра и положил один привязанный Viaje por el Río, item 96568 / GUID 1, в слот 0. После перезапуска локального сервера и повторного входа по новому билету клиент показал тот же предмет и 50 серебра. SQLite сохранила GUID, слот, количество и привязку. По новому входу зарегистрирована выдача остатка без новой покупки. [Контракт витрины и TCP-регрессии](ui-acceptance.md#статический-магазин-npc) · [#73](https://github.com/CPiracy/PWMobile/issues/73)

[Диалог Forjador](screenshots/npc-dialogs/forger-20261209/dialog-first.png) · [Возврат в HUD](screenshots/npc-dialogs/forger-20261209/dialog-dismiss-attempt.png) · [Витрина](screenshots/npc-dialogs/forger-20261209/store-first.png) · [Инвентарь после повторного входа](screenshots/npc-dialogs/forger-20261209/bag-reentry.png) · [Начальное состояние](screenshots/npc-dialogs/forger-20261209/before.json) · [После закрытия](screenshots/npc-dialogs/forger-20261209/after-store-close.json) · [После покупки](screenshots/npc-dialogs/forger-20261209/after-buy.json) · [После повторного входа](screenshots/npc-dialogs/forger-20261209/after-reentry.json) · [События](screenshots/npc-dialogs/forger-20261209/trace.json)

## Разговор Arne и условие посадки

На той же роли в Tellus City `592/1` испанский клиент показал Arne из `ClientNpc[3106]` при принятом задании `5635/1`. `NpcDialog[1410]` задаёт варианты «A Valle Celestial» и «¡Adiós!». Без `5637` выбор маршрута показал штатный отказ и не отправил запрос посадки `12343`. Повторный разговор и «¡Adiós!» вернули HUD. За вычетом координат подхода состояние сохранилось. [Варианты](screenshots/npc-dialogs/arne-20261209/arne-dialog-locked.png) · [Отказ](screenshots/npc-dialogs/arne-20261209/route-locked-3.png) · [Выход](screenshots/npc-dialogs/arne-20261209/farewell-hud.png) · [До разговора](screenshots/npc-dialogs/arne-20261209/locked-before.json) · [После выхода](screenshots/npc-dialogs/arne-20261209/farewell.json)

Для контроля в отдельную SQLite добавили `5637/3` между двумя входами. Новый вход сохранил оба квеста, а у Arne появился жёлтый маркер. После контрольного подхода Hablar оставил HUD, посадка `12343` и начало полёта `11348` в этой ветке не подтверждены. [NPC после нового входа](screenshots/npc-dialogs/arne-20261209/arne-npc-selection.png) · [Состояние после входа](screenshots/npc-dialogs/arne-20261209/reentry.json) · [#73](https://github.com/CPiracy/PWMobile/issues/73)

TCP-проверка авторского профиля открывает маршрут на той же роли после заданного условия и нового входа. Преждевременный `12343` не открывает посадку. После допуска сервер отправляет один `11348` для линии 4. [Проверка TCP](../experiments/test_global_game.py)

## Выдача жемчужины у Conrad

В таблицах Global 17990 / ASTC 3715 `NpcAttr[3417]` связывает Conrad с `NpcDialog[319]`, где `Claim Pearl` занимает первый слот. `OptionLogic.OnPvPTournamentLottery` (`0x4394368`) вызывает `ReqLottery` (`0x33749B8`). Он отправляет пустой `CG_TOURNAMENT_REQ_LOTTERY` (`12993`). `GC_TOURNAMENT_RET_LOTTERY` (`11229`) содержит `stoneId` в поле 1 (`int32`). Обработчик `0x599953C` открывает окно результата через `OnRetLottery`. `Pt_LotteryWindow.RefreshUI` (`0x336E7A0`) использует `stoneId` как ID предмета для подписи `StrDictionary[152433]`.

Для авторского профиля передайте `--game-tournament-lottery` с объектом JSON, например `{"scene_class": 41, "radius": 2, "stone_id": 870319}`. В выбранной сцене нужен NPC с `data_id` 3417, а `stone_id` должен присутствовать в каталоге `--game-bag`. Для отображения имени в APK клиенту нужна запись этого предмета. Значения сцены и предмета в TCP-тесте синтетические.

В профиле подтверждённая роль рядом с Conrad получает один предмет за всё время. Запись выдачи и обновление сумки сохраняются одной транзакцией. Повторный вход восстанавливает предмет, а повторная заявка, дальняя попытка и непустой запрос оставляют состояние прежним. Для исходного профиля остаются открыты условия допуска, периодичность, состав жемчужин, серверный отказ и фактическое изменение сумки. Для динамической видимости `12794` по-прежнему требуется штатный прогон с `10922` и проверкой эффекта.
