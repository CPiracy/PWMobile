# Зимние поручения в Городе Драконов

27 декабря 2026 года · [#306](https://github.com/CPiracy/PWMobile/issues/306) · [общая сборка](quest-wave-27.md)

[Программа](../prototype/config/acceptance/quest-winter.toml) общая для [визита в дом](quest-homestead-e3.md) и [восьми дополнительных поручений](../prototype/config/acceptance/quest-winter-trials.toml). Координатор 20541 на карте 6 принимает задания с 20 декабря 2026 года, 04:00 до 10 января 2027 года, 04:00 по Москве. Правая граница исключена. Награду за уже принятое поручение можно получить и позднее. Интервал, повтор после смены игровых суток, здоровье и суммы наград заданы для нашего сервера.

| ID | Проверка действия |
| --- | --- |
| 7737, 7757 | По пять личных противников 6319 и 6302. Атака с земли не наносит им урона. Взлёт и перемещение над поверхностью проверяет сервер. |
| 7739, 7745, 7756 | Пройти от координатора к своему входу, победить одного противника в комнате 1262, 1263 или 1264 и вернуться к входу. |
| 7751, 7758 | У двух разных входов один тип проводника 20542. В каждой из комнат 419 и 420 нужны пять побед над 20543. За 7758 дополнительно выдаётся один предмет 1663. |
| 7792 | Три успешные раскопки на карте 91 с расходом по одной карте сокровищ 25642. Требование уже действующего маршрута 5240 повышает минимальный уровень до 35. |

[Сборщик](../experiments/attach_quest_winter.py) проверяет типы целей, уровни, входы, число побед и ссылки на награды по таблицам установленной версии. Высоты двух маркеров охоты недоступны на текущей поверхности. Цели поставлены в двух единицах над проверенной сухой площадкой. У 7757 потребовалось сдвинуть место старта на две единицы вдоль Z за край крыши. Режим полёта в городе сохраняет требование обычного прыжка у 2997.

В Classic отдельно проверяются [условия времени](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/task/TaskTempl.inl#L560) и [подходящая цель при победе](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/task/TaskTempl.inl#L2410). Это сравнение помогло разделить допуск и учёт побед. Правила зимнего события для Mobile выбраны локально.

## Проверка

```sh
python experiments/attach_quest_winter.py \
  --config "$WORLD" --config "$COMBAT" --config "$MASK" --config "$VENDOR" \
  --config "$SHOPS" --config "$STONE_EXCHANGES" \
  --winter prototype/config/acceptance/quest-winter.toml \
  --pack prototype/config/acceptance/quest-winter-trials.toml \
  --apk "$APK" --schema "$SCHEMA" --output "$NEW_WORLD" \
  --combat-output "$NEW_COMBAT" --bag-output "$NEW_BAG"
export PWM_ACCEPTANCE_PROFILE="$NEW_WORLD:$NEW_COMBAT:$MASK:$VENDOR:$SHOPS:$STONE_EXCHANGES"
python -m pytest -q prototype/tests/game/acceptance_winter_trials.py
PWM_ROUTE_CASE_PROFILE="$PWM_ACCEPTANCE_PROFILE" python -m pytest -q \
  prototype/tests/game/test_route_cases_tcp.py -k '2997 or 3278'
```

[Сценарий TCP](../prototype/tests/game/acceptance_winter_trials.py) использует одну роль 40-го уровня с тремя картами и управляемыми часами. Он проверяет ранний отказ, реальный бой, вход только у нужного проводника, неверные координаты раскопок, расход карт, размеры наград, вторую сдачу и закрытие сезона. Покупка карт, показ кнопок в APK и отказ от уже принятого задания в этот сценарий не входят.
