# Братство и последняя сдача Paperclip

5101 принимает троих или более действующих участников одной группы у старейшины 9014. Лидер предлагает имя, остальные подтверждают его в клиентском диалоге. Сервер записывает состав только после согласия всех. После переподключения герой может запросить состав и сдать выполненное задание.

| Задание | Активность | Класс сцены | Раунды |
|---|---|---:|---:|
| 5103 | Хранитель Зеркала любви 9124 | 295 | 1 |
| 5107 | Path of Five | 57 | 3 |
| 5109 | Monster Massacre | 26 | 10 |
| 5110 | Cultivation Run, Apocalypse Valley | 44 | 2 |
| 5111 | Challenge Dungeon | 36 | 1 |

В общем профиле 5110 использует открытую копию 16 с индексом активности 3 и противниками 4206 и 4224. Обычная группа входит в сцену 5 по [другому правилу](quest-daily-dungeon-clears.md). Разные классы сцен позволяют проверить тип допуска при входе и восстановить правильную группу при подключении. Первая пробная сборка братства использовала 5 до объединения с 2699.

Для 5103 вход задаёт Global `MisMultiCopyScene[13]` и NPC 11194 на карте 6. Остальные маршруты сверяются по `BrotherhoodCopyscene`, `CopyScene` и `SceneClass`. Уровни, типы и враждебность актёров берутся из Global `NpcAttr`. Здоровье противников, состав волн и часть путей к входу заданы локально. Локальные настройки состава, здоровья, мест входа и точек постановки находятся в `prototype/config/acceptance/quest-sworn-expeditions.toml`. Для 9014 используется существующее место Paperclip. Это оставляет обе задачи доступными через одного старейшину и сохраняет уже загруженный серверный идентификатор.

В группу могут войти уже сдавшие это задание братья. Каждый раунд получает отдельный экземпляр и хранит идентификатор членства в группе. Сервер проверяет победу над всем составом и учитывает только бойцов, которые нанесли урон и остались в этом экземпляре. Нужно минимум трое. 5102 и 5104 связаны с новыми этапами. Старый оплаченный отчёт 5112 сохраняется. Новый отчёт проверяет одну из двух веток после 5107 или 5111, а ранее принятое задание сохраняет условие допуска прежнего профиля. 5104–5106 и 5108 продолжают работать по прежним правилам профиля.

7321 доступно после 297 с 26 уровня. После оплаты настоящего десятого этапа любой ротации Paperclip можно отчитаться у 3400 и один раз получить предмет 863. Профиль читает общий журнал доставок. Команда о завершении задания и девять реальных оплат сами по себе недостаточны. В уже действующей ротации пройденный десятый этап подходит и для героя, который принимает 7321 позже.

## Сборка профиля

`--config` перечисляет мировой слой, текущий слой боя и прежние дополнительные слои в порядке загрузки. Укажите реальные путь к APK и путь к схеме клиента. Все выходы должны быть новыми файлами за пределами каталога материалов клиента.

```sh
python experiments/attach_quest_sworn.py \
  --config maps.toml --config lab-missions.toml \
  --config mask.toml --config vendor-trade.toml \
  --config acceptance-extra-shops.toml --config acceptance-stone-exchanges.toml \
  --apk "$APK" --schema "$SCHEMA" --output maps-sworn.toml \
  --combat-output lab-missions-sworn.toml --bag-output bag-sworn.toml
```

Для 7321 сначала примените `experiments/attach_quest_trade.py`. Передайте получившийся мир, последний слой боя и дополнительные слои.

```sh
python experiments/attach_quest_paperclip_lesson.py \
  --config maps-paperclip.toml --config lab-missions-sworn.toml \
  --config mask.toml --config vendor-trade.toml \
  --config acceptance-extra-shops.toml --config acceptance-stone-exchanges.toml \
  --apk "$APK" --schema "$SCHEMA" --output maps-paperclip-lesson.toml \
  --bag-output bag-paperclip-lesson.toml
```

Сквозные сценарии загружают соответствующие итоговые файлы через `PWM_ACCEPTANCE_PROFILE`, где пути разделены системным разделителем. Для обоих файлов проверка открывает отдельную временную БД и подключается через TCP.

```sh
python -m pytest -q -s prototype/tests/game/acceptance_sworn_quests.py
python -m pytest -q -s prototype/tests/game/acceptance_paperclip_lesson.py
python -m pytest -q prototype/tests/game/test_growth_circle.py \
  prototype/tests/game/test_sworn_expeditions.py \
  prototype/tests/tools/test_mission_trade_growth.py -k 'confirmations or round or tenth'
```
