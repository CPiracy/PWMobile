# Приёмка 303 заданий профиля 2815

К [плану подключения](quest-wave-27.md) и [повторной сборке](quest-world-replay-v7.md). Срез на 27 декабря 2026 года. Исходная выборка содержит 303 уникальных серверных ID из остатка профиля 2480. В таблицу не входят добавленные по ходу работы клиентские связи и вспомогательные правила.

## Что удалось проверить

Для каждого ID выбран один успешный прогон выделенного сценария по TCP. Журнал и сохранённое состояние сверялись с результатом JUnit той же серии. При повторном прохождении одного ID в разных сериях он учитывается один раз. В 35 сериях использованы 50 модулей проверок. В строке приведены все модули этой серии, один из них может также участвовать в другой серии.

| Источник | ID | Что подтверждает |
|---|---:|---|
| Событие | 272 | Сервер зарегистрировал `game_mission_turned_in` для роли и ID задания. |
| Состояние | 30 | После сценария в SQLite остаётся `global_missions.stage = TURNED_IN`. Для этого подсчёта отдельное событие сдачи не требуется. |
| Игровой день | 1 | Для 2699 после смены дня осталась квитанция `paid_day = 11`. Активную стадию уже сменил сброс дня 12. |

Каждый сценарий начинается со своих проверяемых условий. Возможны подготовленные роли, предыдущие сдачи, позиция у входа и управляемое время. Каждая строка относится к той версии профиля, на которой проходила серия. Повторный запуск общего профиля и проверка достижимости из стартовых состояний выполняются отдельно. Эта таблица сама по себе не подтверждает прохождение всего каталога одним героем, показ окон в APK, наличие живого напарника или баланс экономики для каждого уровня.

## Проверки по сценариям

| Серверные сценарии | Событие | Состояние | Игровой день | Всего |
|---|---|---|---|---:|
| [g1_frost_frontier](../prototype/tests/game/acceptance_g1_frost_frontier.py), [g1_opening_skirmish](../prototype/tests/game/acceptance_g1_opening_skirmish.py), [g1_snow_lotus_defence](../prototype/tests/game/acceptance_g1_snow_lotus_defence.py), [ordered_copy_trials](../prototype/tests/game/test_ordered_copy_trials_tcp.py) | 2, 3, 2424, 2852, 2855, 2875, 3299, 3325, 3326, 4258, 4578 | — | — | 11 |
| [anniversary](../prototype/tests/game/acceptance_anniversary.py) | 160, 171, 172, 173, 174, 175, 176, 177, 178, 179, 180, 181, 182 | — | — | 13 |
| [g1_aya_frontier](../prototype/tests/game/acceptance_g1_aya_frontier.py), [g1_heavenfall](../prototype/tests/game/acceptance_g1_heavenfall.py), [g1_rabbit_spirit](../prototype/tests/game/acceptance_g1_rabbit_spirit.py), [g1_rescue_pirates](../prototype/tests/game/acceptance_g1_rescue_pirates.py), [g1_tame_swords](../prototype/tests/game/acceptance_g1_tame_swords.py), [g1_yi_ritual](../prototype/tests/game/acceptance_g1_yi_ritual.py) | 300, 2499, 2584, 3453, 4186 | 2896 | — | 6 |
| [growth_quests](../prototype/tests/game/acceptance_growth_quests.py) | 510, 703, 813, 1991, 1993, 1994, 3246, 3377, 5123, 7732, 7733 | — | — | 11 |
| [g1_defeat_groups](../prototype/tests/game/acceptance_g1_defeat_groups.py), [guild_guide](../prototype/tests/game/acceptance_guild_guide.py), [guild_supplies](../prototype/tests/game/acceptance_guild_supplies.py), [quest_supplies](../prototype/tests/game/acceptance_quest_supplies.py) | 640, 643, 644, 647, 1969, 2048, 2771, 2841, 2919, 2926, 3243, 3304, 3701, 3706, 3707, 4037, 4042, 4043, 4052, 4057, 4058, 4067, 4072, 4181, 4460, 4726, 4727, 5261, 5262 | — | — | 29 |
| [paperclip_lesson](../prototype/tests/game/acceptance_paperclip_lesson.py), [pinnacle_lesson](../prototype/tests/game/acceptance_pinnacle_lesson.py) | 642, 7321 | — | — | 2 |
| [route_cases](../prototype/tests/game/test_route_cases_tcp.py), [trail_cases](../prototype/tests/game/test_trail_cases_tcp.py) | 815, 2381, 2393, 2465, 2470, 2471, 2711, 2712, 2793, 2794, 2795, 2812, 2834, 2998, 2999, 3220, 3221, 3264, 3265, 3266, 3302, 3313, 3315, 3399, 3403, 3404, 3405, 3480, 4137, 4251, 4293, 4294, 4344, 4345, 4776, 4777, 4778, 4799, 4821, 4834 | — | — | 40 |
| [g1_flight_survey](../prototype/tests/game/acceptance_g1_flight_survey.py), [g1_grouped_copy](../prototype/tests/game/acceptance_g1_grouped_copy.py), [g1_timed_encounters](../prototype/tests/game/acceptance_g1_timed_encounters.py), [quest_supplies](../prototype/tests/game/acceptance_quest_supplies.py) | 1939, 2686, 2687, 2773, 2780, 2984, 2995, 3412 | 2811, 2828 | — | 10 |
| [g1_abyssal](../prototype/tests/game/acceptance_g1_abyssal.py), [g1_mirage_illusion](../prototype/tests/game/acceptance_g1_mirage_illusion.py) | 2139, 2140, 3308 | — | — | 3 |
| [camp_guard](../prototype/tests/game/acceptance_camp_guard.py) | 2142 | — | — | 1 |
| [crane_fate_route](../prototype/tests/game/test_crane_fate_route.py) | 2167, 2169, 2171, 2173, 2179 | — | — | 5 |
| [exorcism](../prototype/tests/game/acceptance_exorcism.py) | 2310 | — | — | 1 |
| [g2_activity_routes](../prototype/tests/game/test_g2_activity_routes_tcp.py) | 2412, 3442, 3493, 4145, 4146, 4339, 4340, 4341, 4348, 4742 | — | — | 10 |
| [bridged_trials](../prototype/tests/game/test_bridged_trials_tcp.py) | 2491, 2830, 2839, 2959, 2966, 4587, 4622 | — | — | 7 |
| [g1_dungeon_thresholds](../prototype/tests/game/acceptance_g1_dungeon_thresholds.py) | — | — | 2699 | 1 |
| [g1_frozen_villagers](../prototype/tests/game/acceptance_g1_frozen_villagers.py), [gesture_trials](../prototype/tests/game/test_gesture_trials_tcp.py) | 2747, 2748, 2749, 2750, 2751, 3294 | 3293 | — | 7 |
| [swim_copy_trials](../prototype/tests/game/test_swim_copy_trials.py) | 2752, 2753 | — | — | 2 |
| [mission_movement_route](../prototype/tests/game/test_mission_movement_route.py) | — | 2867, 2881, 2883, 2884, 2885, 2886, 2887, 2888, 3202, 3203, 3204, 3205, 3206, 3207, 3208, 3209, 3210 | — | 17 |
| [route_cases](../prototype/tests/game/test_route_cases_tcp.py) | 2997 | — | — | 1 |
| [travel_passages](../prototype/tests/game/test_travel_passages_tcp.py) | 3216, 3382, 3437, 3438 | — | — | 4 |
| [route_cases](../prototype/tests/game/test_route_cases_tcp.py) | 3278 | — | — | 1 |
| [f2_sequences](../prototype/tests/game/acceptance_f2_sequences.py) | 3482, 4872, 4873, 4874, 4875, 4876, 4877, 4878, 4881 | 3484, 3485, 3486, 4527, 4528, 4529, 4530, 4531, 4532 | — | 18 |
| [guild_commissions](../prototype/tests/game/acceptance_guild_commissions.py) | 3708, 3709, 3710, 4004, 4044, 4045, 4046, 4059, 4060, 4061, 4073, 4074, 4075, 4076, 4082, 4087, 4088, 4089, 4090, 4091 | — | — | 20 |
| [bridged_trials](../prototype/tests/game/test_bridged_trials_tcp.py), [void_trials](../prototype/tests/game/test_void_trials_tcp.py) | 4228, 4229, 4230, 4982, 4983 | — | — | 5 |
| [barrier](../prototype/tests/game/acceptance_barrier.py) | 4233, 4234, 4235, 4236, 4237, 4238, 4239 | — | — | 7 |
| [g5_activity_matches](../prototype/tests/game/acceptance_g5_activity_matches.py), [panda_valley_route](../prototype/tests/game/test_panda_valley_route.py) | 4645, 4673, 4677, 8149, 8161 | — | — | 5 |
| [temporal_portal](../prototype/tests/game/acceptance_temporal_portal.py) | 4653, 4654, 4655, 4657, 4658, 4659 | — | — | 6 |
| [panda_valley_route](../prototype/tests/game/test_panda_valley_route.py) | 4674, 4675, 4681, 4683, 4688, 4689, 4691, 4695 | — | — | 8 |
| [g1_dungeon_thresholds](../prototype/tests/game/acceptance_g1_dungeon_thresholds.py), [sworn_quests](../prototype/tests/game/acceptance_sworn_quests.py) | 5101, 5103, 5107, 5109, 5110, 5111 | — | — | 6 |
| [homestead_quests](../prototype/tests/game/acceptance_homestead_quests.py) | 5558, 5560, 5561, 5562, 5563, 5564, 5565, 5566, 5567, 5568, 5569, 5570, 5571, 5572, 5573, 5574, 5579, 7793 | — | — | 18 |
| [calamity](../prototype/tests/game/acceptance_calamity.py) | 5651, 5654, 5655, 5657 | — | — | 4 |
| [winter_trials](../prototype/tests/game/acceptance_winter_trials.py) | 7737, 7739, 7745, 7751, 7756, 7757, 7758, 7792 | — | — | 8 |
| [couple_battle_trials](../prototype/tests/game/test_couple_battle_trials.py) | 7759, 7760, 7761, 7762, 7763, 7764, 7786, 7787, 7788 | — | — | 9 |
| [couple_gesture_trials](../prototype/tests/game/test_couple_gesture_trials.py) | 7765, 7766, 7767, 7768, 7769, 7770 | — | — | 6 |
| [ascension](../prototype/tests/game/acceptance_ascension.py) | 8139 | — | — | 1 |
| **Всего** | **272** | **30** | **1** | **303** |

## Повторение проверки

Соберите [полный профиль](quest-world-replay-v7.md). Для выбранного модуля используйте указанные в нём переменные окружения, путь к конфигурации и отдельную временную папку. Часть сценариев использует сохранение, полученное предыдущим тестом. Сохраните вывод сервера и отчёт `pytest --junitxml` от одного запуска. Проверяйте, что тест действительно выполнен, не пропущен и не завершился ошибкой.

Привяжите событие сдачи к роли и конкретному ID. Для автоматической сдачи дополнительно проверяйте незакрытую попытку и отсутствие преждевременной награды. Когда отдельное событие не печатается, откройте завершённую тестовую базу только для чтения и сопоставьте финальную стадию с исходной. У ежедневных заданий проверяйте квитанцию оплаты за конкретные игровые сутки. Смена даты может удалить активную стадию.

Повторяемость проверяется на отдельном наборе из 140 ежедневных заданий и 40 шагов четырёх торговых маршрутов. Количество повторов, смен дней или участников не увеличивает охват таблицы.
