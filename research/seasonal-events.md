# Nirvana, календарь и кнопки событий

Проверка 21 декабря 2026 года на стенде Local Lab для [#289](https://github.com/CPiracy/PWMobile/issues/289) и [#300](https://github.com/CPiracy/PWMobile/issues/300).

**У Nirvana есть отдельное состояние подготовки сезона.** При его отсутствии клиент показывает кнопку и сам выводит окно после входа. На нашем сервере сезонный сбор выключен. Для этого сервер явно передаёт закрытое состояние. Календарные акции, включая День святого Валентина, отображаются под отдельной кнопкой Fun Event. Простая проверка даты акции не предсказывает видимость этой кнопки.

В проверках использованы независимая копия базы, локальные данные владельца, текущий APK стенда и штатные действия через интерфейс. Для опытов с датой менялись часы процесса мира. Часы машины и устройства не переводились. Цифры в ссылках на снимках относятся к одной сборке приложения. Ссылки открывают кадр с отметкой рендерера, исходный снимок находится на каталог выше.

1 января 2027 года. [В Windows](windows-global/android.md) порог входа в сезонный интерфейс (2134) и порог подготовки сезона (2084) задаются разными полями. Для Android проверка влияния поля 2134 на кнопку остаётся открытой.

## Откуда берётся Nirvana

Прежний сервер при входе не передавал отдельного состояния этого события. Уже на первом уровне в [первом кадре](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/a3-first.png) есть кнопка. Следом возникает [Epoch Countdown](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/a3-delayed.png). В двух повторах подтверждения входа в сцену пришли в 18:33:07 и 18:35:27 UTC. Первые кадры с окном получены в 18:33:14.700 и 18:35:33.577. Точность ограничена частотой съёмки и округлением журнала. После [закрытия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/a3-dismiss.png) и выбора той же роли [окно возвращалось](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/brepeat-end.png).

По локализованным записям 200258–200261 и 200293 в StrDictionary это подготовка к новому сезону. Лотосы (Luminous Lotus, предмет 1398) сдаются в общий прогресс сервера. После достижения общей цели добыча заканчивается, сдача остаётся доступной до конца периода. В данных есть шесть ссылок 6140–6145 на награды. Нажатие Submit на [нулевом балансе](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/a3-nirvana-zero.png) вызывает короткое сообщение об отсутствии лотосов. В этой проверке выдачи, списания и покупок нет.

### Каким сообщением управляется окно

Штатная синхронизация 10756 (`GC_RET_PRE_SEASON_INFO`) проверена контролируемой сменой **одного** параметра там, где это указано. Для активных вариантов профиль опыта использовал локальные значения лотоса, периода и прогресса. В основной профиль они не включены.

| Поле | Роль в проверке |
|---|---|
| 1, isforopenui | При ответе на ручное нажатие с активным состоянием открывает экран сразу. Значение false само по себе не мешает автопоказу активного события. |
| 2, isopen | Явное false скрывает кнопку и предотвращает автопоказ. При true клиент может показать окно и за пределами указанных дат. |
| 3 и 4, begtime и endtime | Границы периода в секундах. Конец используется для отображаемого обратного отсчёта. |
| 5, commititemid | Сдаваемый предмет. |
| 6, nowprocess | Общий прогресс, проверены границы первой ступени и максимум. |
| 7, rewardstatus | Отметки полученных наград. Проверены значения 1 и 2. |
| 8, maxcommitonce | Ограничение количества за одну сдачу. Положительное списание не проверялось. |

| Контроль | Наблюдение |
|---|---|
| Убрать синхронизацию, передать закрытое состояние, снова убрать | В [закрытом состоянии](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/d-after-wait.png) кнопка и автопоказ пропали. [Возврат к прежнему профилю](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/e-return.png) вернул окно. |
| Активное состояние, первое поле false | [Окно с таймером](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/g-active-rejoin.png) открылось автоматически. После закрытия осталась [кнопка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/g-closed.png). |
| Нажатие этой кнопки | Запрос 12721 (`CG_PRE_SEASON_INFO`, действие 1, параметр 0). Ответ с обоими флагами true [открыл экран](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/g-open-manual.png). Запрос 10609 при открытии наблюдался следом. |
| Открытое событие до и после указанного периода | Окно открылось при [будущем начале](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/k-before-rejoin.png) и [прошедшем окончании](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/l-after-rejoin.png). При закрытом состоянии нет окна [до](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/n-preclosed-rejoin.png) и [после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/m-postclosed-rejoin.png). |
| Лотосов нет, общий прогресс меняется | При [19 999](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/o-under-rejoin.png) подсвечена первая награда, при [20 000](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/p-twenty-rejoin.png) две, при [100 000](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/j-threshold-rejoin.png) все шесть. [Submit при полном прогрессе](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/j-zero.png) всё так же сообщает о нулевом балансе. |
| Завершение без нового сообщения | Из [окна со статусом 1](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/q-ending-rejoin.png) [исчез отсчёт](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/q-ended.png). После закрытия [осталась кнопка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/q-after-close.png). |
| Запрос к устаревшей кнопке | При [статусе 2](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/r-manual-off-rejoin.png) отмечена вторая награда. После запроса и [явного закрытого ответа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/r-latest.png) устаревшая кнопка исчезла. |

### Правило локального сервера

Согласно [согласованному условию](https://github.com/CPiracy/PWMobile/issues/289#issuecomment-7923183613), отсутствие активного периода означает закрытое состояние. [Сервер](../prototype/src/pwm/game/global_game.py) посылает 10756 с двумя значениями false один раз при первом подтверждении входа в сцену и по корректному запросу на обновление. Повтор того же подтверждения не вызывает синхронизации. Нет активного календаря сбора, операций с лотосами или планировщика выдачи. Для будущего активного периода нужен явный переход в закрытое состояние по истечении времени.

[Проверка TCP](../prototype/tests/game/test_pre_season.py) включает создание, повторный выбор, перезапуск, новый день и ошибочные запросы. В APK при запуске штатного профиля и [первом входе существующей роли](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/normal-hud.png), а также при [повторном выборе](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/preseason/review/normal-again-hud.png) оба элемента скрыты. Окно анонсов до выбора мира проверяется отдельно в [#288](https://github.com/CPiracy/PWMobile/issues/288).

### Новый персонаж

Blademaster на профиле с 49 заданиями создался в 20:34:06 UTC. Сцена 11/1 подтверждена в 20:34:09. После [панорамы](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/fresh-login/review/fresh-panorama.png) и [полёта](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/fresh-login/review/fresh-landed.png) на [первом экране управления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/fresh-login/review/fresh-hud.png) виден Report In. [Спустя 48 секунд после подтверждения сцены](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/fresh-login/review/fresh-waited.png) кнопки и окна Nirvana нет. [После повторного выбора](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/fresh-login/review/fresh-second-waited.png) они не появились. [После перехода к следующему заданию](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/fresh-login/review/fresh-delivered-hud.png) виден обычный интерфейс Aid the Needy. Наблюдение с повторной панорамой при незавершённом первом задании описано в [журнале приёмки](ui-acceptance.md#повторная-панорама-etherblade).

## Календарные акции

Инструмент [inspect_season_events.py](../experiments/inspect_season_events.py) сравнивает выбранные поля смонтированных таблиц CN, EN, ES, FR, GER, KR и PT и принимает локальные календарные дату и время мира. Исходные календарные метки имеют вид `*20261125040000`. Значения результата показывают совпадение с диапазоном, ограничение уровня и наличие описания. Отсутствие описания выводится отдельно. Результат не доказывает наличие серверной реализации.

Запуск из каталога `prototype` с собственным каталогом, содержащим `UpdateResPackage`.

```sh
uv run --locked python ../experiments/inspect_season_events.py \
  --resource-root "$cdn" --at 2026-11-25T01:00:00 --level 44
uv run --locked pytest -q tests/tools/test_season_events.py tests/game/test_pre_season.py
```

| Источник | Наблюдение в проверенном наборе |
|---|---|
| HolidayTab | 494 записи. У 81 установлен признак группы времени, у 413 есть ссылка на описание. У всех EntranceId равен −1. У 25 записей есть суточные интервалы, у восьми из них два интервала. |
| Описания | Отсутствуют пять ссылок из HolidayTab. Пары «запись → описание» — 13 → 59, 46 → 84, 49 → 59, 466 → 357, 467 → 358. Выдумывать текст для них нельзя. |
| FestivalFlowerRankInfo | 62 строки с минимальным уровнем 20. Последний интервал в наборе — 21–24 ноября 2026 года. |
| DarkShadowOpen | 11 расписаний. В строке 12 старт 25 ноября в 04:00, закрытие копии 1 декабря в 03:59:59, выдача с 04:05, завершение 2 декабря в 03:55 и очистка рейтинга в 04:00. Связь со всплывающим Sweeping Shadow не доказана. |
| ActivityInfo | Из 217 записей только четыре имеют ShowInSeasonUI. У 54 есть ShowPushBtn, пересечение пустое. В строках 2096 (Epoch Mirage) и 690 (Epoch Lunar Glade) есть ссылки 285 и 288 на условия открытия функций. |
| Срез на 21 декабря 2026 года | В календарях праздников и цветов нет действующего датированного интервала. Есть будущая строка 47 в 2029 году. Именованной ссылки Nirvana в этом календаре не найдено. |

### Контрольные даты в клиенте

Одна и та же тестовая роль уровня 44 входила в мир после смены времени процесса. Отображавшееся на её экране время соответствует UTC+8. Все даты ниже даны по часам мира. Каждый раз проверялась вся полоса кнопок, поскольку соседние акции сдвигают их.

| Время и записи | Что видно |
|---|---|
| 24 ноября 2026 года, 23:40 | [До группы 4](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-early-hud.png) кнопки Fun Event нет. |
| 25 ноября, 01:00 | [Кнопка уже есть](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-gap-hud.png). Группа 4 началась в полночь, её запись 9 Wishing Pool начинается только в 04:00. |
| 28 ноября, 12:00 | [Fun Event видна](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/token-normal44.png). В [карточке Wishing Pool](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/token-fun-event.png) требуется уровень 55. На уровне 44 Go [открыла пустое окно](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/token-pool-go.png). Запрос 12249 (`CG_WISHING_REQUEST_DATA`) сервер отметил как неподдержанный. Действия с наградами не выполнялись. |
| 2 декабря, 01:00 | Оба интервала закончились 1 декабря в 23:59:59. [Кнопки нет](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-after-hud.png). |
| 10 февраля 2023 года, 03:30 | [До начала](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-valentine-before-hud.png) кнопки нет. |
| 14 февраля, 12:00 | [Кнопка появилась](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-valentine-hud.png). В группе 314 открылись [Love Letter](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-valentine-fun.png) и [Valentine’s Cubby](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-valentine-cubby.png). У записи 317 интервал с 10 февраля 04:00 по 16 февраля 23:59:59, уровень 29, код открытия окна 50. |
| 17 февраля, 01:00 | [После окончания группы](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-valentine-off-hud.png) кнопка скрыта. |
| 31 октября 2023 года | В группе 395 [показаны](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-pumpkin-fun.png) Pumpkin Brigade, Spooky Carnival и Whimsy Night. |
| 31 октября 2026 года, 12:00 | Есть датированный Halloween Gift 42 с 14 октября 04:00 по 3 ноября 23:59:59, уровень 20, код окна 127. Активной группы нет. [Fun Event не появилась](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-halloween-hud.png). |
| Декабрь 2023 года | В группе 402 [показаны](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/acceptance-20261221/calendar/review/calcheck-winter-fun.png) Winter Gleam, Fabled Adventure, Hymn of Wishes и Fresh Beginnings. |

В этих сериях видимость Fun Event следовала интервалу группы. Активная отдельная запись недостаточна. Уровень в карточке не гарантирует, что клиент заблокирует переход к функциональности. Для операций на сервере нужно отдельно проверять расписание, доступ участника, состояние события и допустимость конкретного действия.

## Границы выводов

Подтверждена связь закрытого состояния подготовки сезона с отсутствием всплывающего окна и кнопки в этом APK. Для календарных праздников подтверждено поведение нескольких групп при входе. Нельзя переносить правило на все 494 записи или считать, что публикация календаря включает выдачу наград. Не проверены активная сдача лотосов, конкурентный общий прогресс, выдача подарков и автоматическая смена всех календарных кнопок посреди игрового сеанса. Для включения каждого из этих действий нужны отдельные проверяемые правила.
