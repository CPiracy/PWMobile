# Доклады после поздних решений и наблюдений

[Задача #328](https://github.com/CPiracy/PWMobile/issues/328)

| Допуск | Вход | Результат |
|---:|---|---|
| 389 и 411 | 4534 | Последовательные доклады 4535 и 4601. |
| 509 | 4824 | Меню 4825 выдаёт ровно один из докладов 4826 и 4827. |
| 571 | 4977 | Меню 4978 выдаёт 4979 или 4980. Оба исхода ведут к прежнему 4981. |
| 639 | 2554 | Доклад 2547 у действующего контакта предыдущего этапа. |
| 669 | 2581 | Доклад 2582 после обоих наблюдений. Контакт используется из 2554. |

Каталог подтверждает типы докладов, связи и допустимые исходы. Доклад выбранной стороны сдаётся у контакта решения. У 4981 сохраняется прежний вход через 4977. Отдельные задания 4828 и 4982 требуют проверенной механики личного входа и продолжения. Дальнейшие клиентские действия 2548 и 2583 относятся к своим заданиям.

В TCP проверены оба доклада 4535/4601 на заработанном 420-м уровне, по два исхода меню 4825 и 4978 на 600-м и оба доклада 2547/2582 на 799-м. Для 2581 пройдены оба наблюдения. Каждый из выбранных докладов и следующий доступный этап сохранились после перезапуска.

## Сборка

Соберите пакет из `quest-ascended-confirmations-411.toml`, `quest-ascended-confirmations-571.toml` и `quest-ascended-confirmations-669.toml`. При объединении удалите строки `menus = []`, поскольку общий файл содержит заполненную таблицу `[[menus]]`.

```sh
sed '/^menus = \[\]$/d' prototype/config/acceptance/quest-ascended-confirmations-411.toml \
  prototype/config/acceptance/quest-ascended-confirmations-571.toml \
  prototype/config/acceptance/quest-ascended-confirmations-669.toml > "$PACK"
python experiments/attach_quest_choice_outcomes.py \
  --config "$MAPS" --config "$BATTLES" \
  --config "$MASK" --config "$VENDORS" --config "$SHOPS" --config "$EXCHANGES" \
  --pack "$PACK" --battle-config prototype/config/acceptance/quest-choice-battles.toml \
  --output "$OUTPUT_MAPS" --combat-output "$OUTPUT_BATTLES"
```
