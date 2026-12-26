# От профиля 1779 к профилю 2480

26 декабря 2026 года · [#306](https://github.com/CPiracy/PWMobile/issues/306) · [предыдущая сборка](quest-wave-v7.md)

Сервер загрузил 64 сцены и **2444 из 2747 заданий серверного каталога**. Для запуска с полной проверкой остаются 303 пропуска. Обычный запуск со специально подобранными профилями пригоден для проверки доступных веток. Строгий запуск завершился кодом 2 до открытия базы.

| Что считали | Было | Стало | Изменение |
| --- | ---: | ---: | ---: |
| Все правила сервера | 1779 | 2480 | +701 |
| Уникальные серверные ID каталога | 1762 | 2444 | +682 |
| Дополнительные правила для клиентских шагов | 16 | 35 | +19 |
| Локальное правило 7115 вне каталога | 1 | 1 | 0 |
| Не назначено в каталоге | 985 | 303 | −682 |
| Первые пропуски на стартовых путях | 9 | 2 | −7 |
| Прочие пропуски | 976 | 301 | −675 |

В таблице источника 3667 строк. Для счётчика серверных заданий исключены клиентские строки. Идентификаторы сравнивались как множества в двух отчётах [реестра](../experiments/quest_impact_ledger.py). Для каждого промежуточного отчёта проверено, что ранее подключённые серверные ID не пропали. Команды выдачи наград, появления в мире и переноса в комнату проверяются отдельно от покрытия каталога.

Сравнение разобранных правил обычного мира выявило 193 изменённых старых назначения. Чаще всего меняются условия входа, развилки и составы личных боёв. Прежние базовые выплаты опыта, серебра и Spirit сохранены. Изменились предметные награды 468 и 5121 и маршрут 652. В живом профиле торговая ротация заменяет 40 обычных правил с теми же ID. Исправленная зависимость 7335 от торгового шага 7310 сохранена. Из 2440 правил вне ротации 61 повторяется по игровым суткам.

## Состав новых назначений

Классификация использует основной тип цели из исходного списка пропусков. Задание учитывается один раз, даже когда его прохождение затрагивает несколько механик.

| Группа | Новых ID | Проверка |
| --- | ---: | --- |
| Уровень, развитие и накопление опыта | 225 | [Пороги](quest-progression-levels26.md), [лагеря](quest-cultivation-camps.md), [мост к 2212](quest-rank-bridges.md) |
| Бой, победа, зачистка и оборона | 209 | [Составы боёв](quest-encounter-episodes.md), [приватные цели](quest-frontier-private-encounters.md), [суточные охоты](quest-daily-hunts.md) |
| Прибытие, осмотр, переходы и наблюдения | 117 | [Маршруты](quest-campaign.md), [переходы](quest-ascended-journeys.md) |
| Развилки и подтверждения | 59 | [Ранние](quest-early-choice-frontier.md) и [поздние решения](quest-ascended-choices.md) |
| Диалоги и письма | 25 | [Чтение и выдача письма](quest-letters.md) |
| Задания из календарной группы | 8 | [Четыре TCP-сценария по всем 25 заданиям](quest-architecture.md#контроль-всей-группы-в-профиле-2480) |
| Вставка камня, гравировка, заточка, перековка, сигил | 12 | [Вставка](quest-socket-objectives.md), [гравировка](quest-engraving-objectives.md), [кольцо и оружие](quest-ring-refinement-levels26.md) |
| Поиск сокровищ, рыбалка, кулинария, алхимия | 13 | [Охоты](quest-treasure-hunt-admission.md), [наставник](quest-mentor-task-admission.md) |
| Захват, выход, передача предмета и результат занятия | 14 | [Захват](quest-capture.md), [побег](quest-frontier-private-escape.md), [выбор и расход](quest-collection-choices.md) |
| **Всего** | **682** | |

## Что взято из таблиц и что выбрано для этого мира

- В [Теллус-Сити](../prototype/config/acceptance/quest-tellus-notes.toml) сохранены последовательность письма, числовые точки подхода, порог уровня, длительность наблюдения и число противников. Роль предводителя, место видения и две точки воспоминания выбраны в доступной геометрии. Внешнее действие с письмом не создаёт вторую награду.
- В [мастерской](../prototype/config/acceptance/quest-hammer-defense.toml) оставлены условия действия из таблицы, но оно привязано к уже работающему местному мастеру в том же городе, где игрок получает материал. Победа оплачивается после отдельного боя.
- У [побега 2307](../prototype/config/acceptance/quest-frontier-private-escape.toml) взяты исходная личная карта 82, вход и целевая область. Допуск в городе привязан к действующему NPC. Ранний выход разрешает повторную попытку. Для зачёта персонаж должен запросить выход, находясь внутри указанной области, и подтвердить возврат. Обычное движение по публичной карте не проверяет область личной комнаты.
- В [развитии](../prototype/config/acceptance/quest-ascension-levels26.toml) использованы доступные пороги и четыре ступени. Боевые выплаты и размещение учебных целей относятся к локальному испытательному миру. Один и тот же персонаж прошёл эти ступени и заработал уровень 799. Выдача опыта в боях проверена отдельно от расчёта опыта за квесты.

## Узкие места

| Первая причина в реестре | ID | Что нужно доказать |
| --- | ---: | --- |
| Нет проверенного допуска | 97 | Состав группы, членство, период или действие, открывающее ветку |
| Не настроен серверный предшественник | 92 | Прохождение предыдущего задания с сохранением нужного исхода |
| Нет подтверждения игрового события | 69 | Нужный вид действия и его результат на сервере |
| Между заданиями есть непроверенный клиентский шаг | 39 | Состояние, которое разрешает продолжение после шага |
| Требуется авторская привязка | 6 | Доступный контакт, точка или источник события, условия сдачи |

Это взаимоисключающие первые причины. Отдельно у 26 из тех же 303 записей исходный порог выше достигнутого потолка 799. У 20 он равен 999, у одной 9999, у пяти 99999. Эти значения не снижались автоматически. Для четырёх развилок 5651, 5654, 5655 и 5657 остаётся порог 999. Подключены 50 из 54 развилок рассматриваемого пакета и все девять подтверждений.

1. В стартовой ветке после 2308 нужен подтверждаемый шаг 2309 и рецепт 2310. Связать ингредиенты, место изготовления и сдачу результата. Проверить, что пропуск шага и повторная сдача отклоняются.
2. Вторая стартовая ветка остановилась после 8138. Для 8139 требуется правило наступления события. Источник не подтверждает смену суток. В число 25 календарных заданий этот шаг не входит.
3. Для наставника 5261 нужен действительный гильдейский круг из десяти подтверждённых этапов. Для 5262 требуется результат события `CRAZY_STONE`. Простого прохождения одноимённого поручения недостаточно. Пороги 4233 и 4235–4239 связаны со строительством барьера. Они требуют измерения вклада, а не уровня персонажа.

## Проверка собранного мира

На Windows прошли 20 TCP-сценариев и проверка ассортимента. Для подсчёта сдач использованы серверные события `game_mission_turned_in` и идентификаторы заданий. Повторные прохождения, разные роли и пересечения между прогонами не увеличивают число уникальных заданий.

| Группа проверок на профиле 2480 | Тестов | Разных сданных ID | Из 682 новых серверных ID |
| --- | ---: | ---: | ---: |
| Главы, охоты, лагеря, захват, бои, письма и допуски | 9 | 475 | 384 |
| Прежние календарные задания | 1 | 17 | 0 |
| Шесть дней учёного, сигил и ожидание у зеркала | 3 | 20 | 12 |
| Повышения до 799-го уровня | 3 | 140 | 119 |
| Мастерская и улучшения экипировки | 5 | 19 | 6 |
| **Объединение** | **21** | **665** | **517** |

В этих пяти наборах есть 698 событий сдачи. Из 665 уникальных ID два относятся к новым клиентским шагам и 146 были настроены ранее. Четыре из новых серверных ID встречаются в нескольких наборах. Проверки с разных сохранений не образуют непрерывное прохождение одной ролью.

Два прежних сценария требуют разной подготовки. При включённой [торговой ротации](quest-paperclip-live.md) нельзя начинать 7335 у получателя без оплаченного шага 7310. До него проверены отказы 7335 и 7336. В старом линейном пути к 4789 теперь встречается автоматическое письмо 4481 с порогом 92. Его нельзя получить как обычный разговор с NPC на уровне 45. Доступ через выбор 4787 проверяется отдельно от миграции старых сдач 4788 и 4789.

Для побега 2307 ранний выход не принёс награду. Повторный вход, выход из нужной области и переход к 2308 прошли на собранном мире. В поздних ветках отдельно проверены оба ответа, сохранение выбора, переходы и подтверждения вплоть до уровня 799.

Отдельно на итоговой сборке проверены [все 20 охот за сокровищами](quest-treasure-hunt-admission.md#ротация-в-профиле-2480), задания наставника по изготовлению предметов, рыбалке и раскопкам, повтор на следующие сутки, перековка и обе стороны развития. Две роли заработали обычный уровень 69, подтвердили разные ответы 2268, сдали 2250 и 2251 и получили ранги 71 и 72 соответственно. После перезапуска у каждой сохранились выбранная сторона и собственное продолжение.

В журналах завершённых прогонов всех этапов есть событие сдачи для каждого из 682 новых серверных ID. При сверке учитывались только прогоны с успешным результатом pytest, нулевым кодом выхода или конечным подтверждением сценария. Журналы с ошибкой исключены. Эта проверка отражает результат каждой группы на момент испытаний.

На Linux проверена версия кода `be67498a`. Прошли 7168 тестов и 2291 вложенная проверка без пропусков. В отдельной проверке установленного пакета прошли 120 тестов. При предыдущем запуске тест ремесла зависел от полного набора колонок таблицы. Теперь он читает только проверяемые значения и учитывает отсутствие счётчика рыбалки, ноль и ненулевое значение.

## Ограничения проверки

[Балансировщик](quest-balancer.md) сравнил 29 моделей создания и 18 контрольных целей. Проверены отсутствие потери ID, различия условий и отдельные истории допуска. Для всех моделей поиск опыта по веткам достиг лимита в 1024 состояния. Непрерывная достижимость всего каталога, баланс предметных затрат и отсутствие потерь альтернативных маршрутов пока не доказаны.

Запуск через TCP использует собственный сервер и подмену часов. Там, где тест готовит уровень или предыдущие сдачи заранее, он доказывает сценарий с этого места. Число назначений нельзя считать числом полностью пройденных от создания персонажа квестов. Эмулятор и реальное устройство в измерение не входят.

## Как повторить проверку

Используйте Bash и Python из окружения `prototype`, запущенные в корне проекта. Нужен собранный внешний каталог v7. Переменная `V7` указывает на его рабочую копию, `MASK` на `mask.toml`, `VENDOR` на `vendor-trade.toml`, `EXTRA_SHOPS` на `acceptance-extra-shops.toml`, `STONE_EXCHANGES` на `acceptance-stone-exchanges.toml`. Пути абсолютные. Карта указывает на отдельную сумку `bag-v7-quests-2472.toml`. При переносе сохраняйте её рядом с картой и оставьте доступными остальные зависимости каталога.

Для готового мира используйте следующие шесть слоёв в указанном порядке. Внешний файл наставника здесь уже не нужен. Приоритет ежедневных торговых заданий задан последним этапом сборки.

```bash
export PYTHONPATH="$PWD/prototype/src:$PWD/experiments:$PWD/prototype/tests/game:$PWD/prototype/tests"
profiles=("$V7/maps-v7-quests-2480-paperclip.toml" "$V7/lab-missions-v7-quests-2480.toml"
          "$MASK" "$VENDOR" "$EXTRA_SHOPS" "$STONE_EXCHANGES")
PWM_ACCEPTANCE_PROFILE=$(IFS=:; printf '%s' "${profiles[*]}")
export PWM_ACCEPTANCE_PROFILE
python -m pytest -q prototype/tests/game/acceptance_{hammer_defense,tellus_notes,field_chapters,daily_hunts,cultivation_camps,encounter_episodes,captures,rank_bridges,letters}.py
python -m pytest -q prototype/tests/game/acceptance_{four_calendars,scholar_calendar}.py
```

Две проверки с сохранения 75-го уровня требуют дополнительной переменной, описанной в [проверке календаря](quest-architecture.md#контроль-всей-группы-в-профиле-2480). Для остальных уровней см. [порядок передачи сохранений](quest-progression-levels26.md).

Для строгой проверки используйте пустой путь к временной базе. В этом снимке ожидается отказ до открытия хранилища. На Windows разделитель переменной `PWM_ACCEPTANCE_PROFILE` равен `;`.

```bash
config=()
for file in "${profiles[@]}"; do config+=(--config "$file"); done
check=$(mktemp -d)
python -c 'from pwm.cli import app; app()' "${config[@]}" --database "$check/check.sqlite3" \
  --api-port 0 --game-port 0 --check-acceptance-profile
```

## Порядок сборки

Исходный слой карт — обычный `maps-v7-quests-1779.toml`, боевой — `lab-missions-v7-quests-1774.toml`. Для новой сборки используйте отдельную копию v7 без выходных файлов этой серии. Нужны также `APK` и `SCHEMA` с путями к подключённому локальному пакету и соответствующей числовой схеме. Файлы ресурсов и сохранения в репозиторий не входят.

Сборщики работают с несколькими слоями. Первые два аргумента `stage` выбирают карту и бой. Имена выходных файлов нужны для точного перехода к следующей команде. Номер сам по себе не описывает полный набор входов. Например, после 2084 наставник входит в профиль мира. В 2463 добавляется перековка, а заточка кольца применяется после неё. Торговая ротация применяется один раз в самом конце.

<details>
<summary>Показать 50 команд сборки</summary>

```bash
set -euo pipefail
: "${V7:?}" "${MASK:?}" "${VENDOR:?}" "${EXTRA_SHOPS:?}" "${STONE_EXCHANGES:?}" "${APK:?}" "${SCHEMA:?}"
export PYTHONPATH="$PWD/prototype/src:$PWD/experiments"
Q=prototype/config/acceptance
M="$V7/maps-v7-quests"
B="$V7/lab-missions-v7-quests"
S="$V7/bag-v7-quests"
P=$(mktemp -d "$V7/quest-packs.XXXXXXXX")
assets=(--apk "$APK" --schema "$SCHEMA")
mentor=(--config "$Q/mentor-unlisted-world.toml")
layers=(--config "$MASK" --config "$VENDOR" --config "$EXTRA_SHOPS" --config "$STONE_EXCHANGES")

stage() {
  local maps=$1 combat=$2 generator=$3
  shift 3
  python "experiments/attach_$generator.py" --config "$M-$maps.toml" --config "$B-$combat.toml" \
    "${layers[@]}" "${mentor[@]}" "$@"
}

combine_packs() {
  local target=$1 part
  shift
  for part in "$@"; do
    sed -e 's/\r$//' -e '/^menus = \[\]$/d' "$Q/quest-$part.toml"
    printf '\n'
  done > "$P/$target.toml"
}

combine_packs collection-combined-choices26 collection-choice-outcomes cooking-choice-outcomes
combine_packs choice-2417 ascended-choices-{199,245,329,369,389,489}
combine_packs choice-2432 ascended-confirmations-{411,571,669}
combine_packs choice-2447 ascended-{choices-4522,choices-4608,confirmations-549,choices-4963}

stage 1779 1774 quest_defeats --clears "$Q/quest-patrol.toml" --output "$M-1784-patrol.toml" \
  --combat-output "$B-1784-patrol.toml"
stage 1784-patrol 1784-patrol quest_sockets --pack "$Q/quest-socket-pack.toml" \
  --output "$M-1784-patrol-socket26.toml" --bag-output "$M-1784-patrol-bag-socket26.toml"
python experiments/attach_level_nine_choices.py --world "$M-1784-patrol-socket26.toml" \
  --pack "$Q/quest-level-nine-choice-frontier.toml" --output "$M-1795.toml"

stage 1795 1784-patrol quest_defeats --clears "$Q/quest-field-chapters.toml" --output "$M-2044.toml" \
  --combat-output "$B-2044.toml"
stage 2044 2044 quest_progression_levels "${assets[@]}" --pack "$Q/quest-progression-levels26.toml" \
  --world-output "$M-2044-training.toml" --combat-output "$B-2044-training.toml"
stage 2044-training 2044-training quest_attuned "${assets[@]}" --pack "$Q/quest-attuned-levels26.toml" \
  --world-output "$M-2050.toml" --combat-output "$B-2050.toml"
stage 2050 2050 quest_choice_outcomes --pack "$Q/quest-choice-outcomes.toml" --battle-config "$Q" \
  --output "$M-2065.toml" --combat-output "$B-2065.toml"
stage 2065 2065 quest_stations --pack "$Q/quest-scholar-calendar.toml" --output "$M-2071.toml"
stage 2071 2065 quest_attuned_vein "${assets[@]}" --pack "$Q/quest-attuned-vein-levels26.toml" \
  --world-output "$M-2073.toml"
stage 2073 2065 quest_progression_levels "${assets[@]}" --pack "$Q/quest-progression-late-levels26.toml" \
  --world-output "$M-2073-level80.toml" --combat-output "$B-2073-level80.toml"
stage 2073-level80 2073-level80 quest_choice_outcomes --pack "$Q/quest-advanced-choice-outcomes.toml" \
  --battle-config "$Q" --output "$M-2076.toml" --combat-output "$B-2076.toml"
stage 2076 2076 quest_choice_outcomes --pack "$Q/quest-late-choice-outcomes.toml" --battle-config "$Q" \
  --output "$M-2078.toml" --combat-output "$B-2078.toml"
stage 2078 2078 mentor_crafts --pack "$Q/mentor-craft-pack.toml" --output "$M-2084.toml" \
  --bag-output "$S-2084.toml"

mentor=()
stage 2084 2078 quest_captures --pack "$Q/quest-captures.toml" --output "$M-2089.toml"
stage 2089 2078 mentor_digs --pack "$Q/mentor-dig-pack.toml" --output "$M-2092.toml" \
  --bag-output "$S-2092.toml"
stage 2092 2078 quest_rank_ladder "${assets[@]}" --pack "$Q/quest-rank-ladder-levels26.toml" \
  --world-output "$M-2096.toml"
stage 2096 2078 quest_progression_levels "${assets[@]}" --pack "$Q/quest-progression-veteran-levels26.toml" \
  --world-output "$M-2096-level120.toml" --combat-output "$B-2096-level120.toml"
stage 2096-level120 2096-level120 quest_choice_outcomes --pack "$Q/quest-choice-trial-outcomes.toml" \
  --battle-config "$Q" --output "$M-2101.toml" --combat-output "$B-2101.toml"
stage 2101 2101 quest_choice_outcomes --pack "$Q/quest-veteran-choice-outcomes.toml" --battle-config "$Q" \
  --output "$M-2104.toml" --combat-output "$B-2104.toml"
stage 2104 2104 quest_veteran_reports "${assets[@]}" --pack "$Q/quest-veteran-reports-levels26.toml" \
  --world-output "$M-2117.toml" --bag-output "$S-2117.toml"
stage 2117 2104 quest_daily_hunts "${assets[@]}" --pack "$Q/quest-daily-hunts.toml" \
  --world-output "$M-2146.toml" --combat-output "$B-2146.toml"

stage 2146 2146 quest_collection_route "${assets[@]}" --output "$M-2146-route92.toml"
stage 2146-route92 2146 treasure_hunts --pack "$Q/treasure-hunt-pack.toml" --output "$M-2166-safe.toml" \
  --combat-output "$B-2166-safe.toml" --bag-output "$S-2166-safe.toml"
stage 2166-safe 2166-safe quest_middle_reports "${assets[@]}" --pack "$Q/quest-middle-reports-levels26.toml" \
  --world-output "$M-2177-r2.toml" --bag-output "$S-2177-r2.toml"
stage 2177-r2 2166-safe quest_ascension "${assets[@]}" --pack "$Q/quest-ascension-levels26.toml" \
  --world-output "$M-2295-r2.toml" --combat-output "$B-2295-r2.toml" --bag-output "$S-2295-r2.toml"
stage 2295-r2 2295-r2 quest_cultivation_choice --pack "$Q/quest-cultivation-choice.toml" "${assets[@]}" \
  --output "$M-2298-r2.toml"
stage 2298-r2 2295-r2 quest_cultivation_camps --pack "$Q/quest-cultivation-camps.toml" "${assets[@]}" \
  --output "$M-2372-r2.toml"
stage 2372-r2 2295-r2 quest_collection_choice --pack "$P/collection-combined-choices26.toml" \
  --battle-config "$Q" "${assets[@]}" --output "$M-2381-r2.toml" --combat-output "$B-2381-r2.toml" \
  --bag-output "$S-2381-r2.toml"

stage 2381-r2 2381-r2 quest_encounter_episodes "${assets[@]}" --pack "$Q/quest-encounter-episodes.toml" \
  --output "$M-2391.toml" --combat-output "$B-2391.toml"
stage 2391 2391 quest_engraving_route --pack "$Q/quest-engraving-route.toml" --output "$M-2395.toml" \
  --combat-output "$B-2395.toml"
stage 2395 2395 quest_engraving --pack "$Q/quest-engraving-pack.toml" --output "$M-2398.toml" \
  --bag-output "$S-2398.toml"
stage 2398 2395 quest_choice_outcomes --pack "$P/choice-2417.toml" \
  --battle-config "$Q/quest-choice-battles.toml" --output "$M-2417.toml" --combat-output "$B-2417.toml"
stage 2417 2417 quest_timed_trials --pack "$Q/quest-cultivation-timed-trials.toml" --output "$M-2421.toml" \
  --combat-output "$B-2421.toml"
stage 2421 2421 quest_rank_bridges "${assets[@]}" --pack "$Q/quest-rank-bridges.toml" \
  --output "$M-2422.toml"
stage 2422 2421 quest_choice_outcomes --pack "$P/choice-2432.toml" \
  --battle-config "$Q/quest-choice-battles.toml" --output "$M-2432.toml" --combat-output "$B-2432.toml"
stage 2432 2432 quest_sigil_timing "${assets[@]}" --pack "$Q/quest-sigil-timing-levels26.toml" \
  --output "$M-2434.toml" --bag-output "$S-2434.toml"
stage 2434 2432 quest_mirror_wait "${assets[@]}" --pack "$Q/quest-mirror-wait-levels26.toml" \
  --combat-output "$B-2438.toml" --world-output "$M-2438.toml" --bag-output "$S-2438.toml"

stage 2438 2438 quest_choice_outcomes --pack "$P/choice-2447.toml" "${assets[@]}" \
  --battle-config "$Q/quest-choice-battles.toml" --output "$M-2447.toml" --combat-output "$B-2447.toml"
stage 2447 2447 quest_letters "${assets[@]}" --pack "$Q/quest-letters.toml" --output "$M-2455.toml" \
  --bag-output "$S-2455.toml"
stage 2455 2447 mentor_fishing --pack "$Q/mentor-fishing-pack.toml" --output "$M-2458.toml" \
  --bag-output "$S-2458.toml"
stage 2458 2447 quest_choice_outcomes --pack "$Q/quest-ascended-confirmation-records.toml" \
  --battle-config "$Q/quest-choice-battles.toml" --output "$M-2460.toml" --combat-output "$B-2460.toml"
stage 2460 2460 quest_choice_outcomes --pack "$Q/quest-ascended-journeys.toml" \
  --battle-config "$Q/quest-choice-battles.toml" "${assets[@]}" --output "$M-2462-safe.toml" \
  --combat-output "$B-2462-safe.toml"
stage 2462-safe 2462-safe quest_recast --pack "$Q/quest-recast-pack.toml" --output "$M-2463.toml" \
  --bag-output "$S-2463.toml"

stage 2463 2462-safe quest_defeats --clears "$Q/quest-tellus-notes.toml" --output "$M-2470.toml" \
  --combat-output "$B-2470.toml"
stage 2470 2470 quest_ring_refinement "${assets[@]}" --pack "$Q/quest-ring-refinement-levels26.toml" \
  --world-output "$M-2471.toml" --bag-output "$S-2471.toml"
stage 2471 2470 quest_general_refinement "${assets[@]}" --world-output "$M-2472.toml" \
  --bag-output "$S-2472.toml"
stage 2472 2470 quest_choice_outcomes --pack "$Q/quest-frontier-private-encounters.toml" \
  --battle-config "$Q/quest-choice-battles.toml" "${assets[@]}" --output "$M-2476.toml" \
  --combat-output "$B-2476.toml"
stage 2476 2476 quest_choice_outcomes --pack "$Q/quest-hammer-defense.toml" \
  --battle-config "$Q/quest-choice-battles.toml" "${assets[@]}" --output "$M-2478.toml" \
  --combat-output "$B-2478.toml"
stage 2478 2478 quest_choice_outcomes --pack "$Q/quest-frontier-private-escape.toml" \
  --battle-config "$Q/quest-choice-battles.toml" "${assets[@]}" --output "$M-2480.toml" \
  --combat-output "$B-2480.toml"

python experiments/attach_quest_trade.py --profile "$M-2480.toml" --profile "$B-2480.toml" \
  --profile "$MASK" --profile "$VENDOR" --profile "$EXTRA_SHOPS" --profile "$STONE_EXCHANGES" \
  --policy-dir "$Q" --route "$Q/quest-trade-v7-route.toml" --output "$M-2480-paperclip.toml"
```

</details>

Сборки выполнялись поэтапно с проверками между группами. Для сводной инструкции проверены синтаксис Bash, аргументы всех 50 команд и существование 94 выходных файлов. Содержимое четырёх составных TOML совпало с использованными пакетами при разборе. Из отдельной локальной копии кода повторены этапы 2478 → 2480 и применение торговой ротации. SHA-256 всех трёх выходов совпали. Весь путь от 1779 повторно одним запуском не выполнялся.

| Итоговый файл | SHA-256 в проверенном окружении |
| --- | --- |
| `maps-v7-quests-2480.toml` | `186e8e5b1a22d96f99e84d28c47e4c0fbc713a4821515df5855a2c16f5a59672` |
| `lab-missions-v7-quests-2480.toml` | `ec9b1ea5c9c75508836c8750a18fb654918f18af2a1e5a935fe335ce16406325` |
| `maps-v7-quests-2480-paperclip.toml` | `5fe29af330785fa3a144eb712b0560734ebefa4fb680a7843d3a1deeb6caf85c` |
