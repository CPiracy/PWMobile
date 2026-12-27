# Поединок Pinnacle

Задание 642 открывается с 27 уровня после сдачи 7321. В Global сцена 56 связана с `CopyScene[18]` и активностью 19. Поиск соперника использует `CG_RANDOM_OPPONENT`, вызов использует `CG_REQ_CHALLENGE`. В этом профиле героя ждёт локальный компьютерный соперник. Его параметры в `prototype/config/acceptance/quest-pinnacle.toml`, а внешний вид использует существующий шаблон 8699.

В приватном зале сервер учитывает здоровье обоих бойцов. Победа или поражение после фактического попадания завершает задание. Выход, переподключение до результата и истечение времени без боя оставляют возможность повторить попытку. Награду в 100 серебра и 20 духа можно получить у уже установленного 3400. Выбор этого контакта заменяет отсутствующий у Global 642 адрес сдачи. Локальный поединок не изменяет общий рейтинг и не покупает ускоренный результат.

После сборки Paperclip и 7321 запустите компоновщик со всеми слоями профиля. Оба выходных пути должны быть новыми.

```sh
python experiments/attach_quest_pinnacle.py \
  --config maps-paperclip-lesson.toml --config lab-missions.toml \
  --config mask.toml --config vendor-trade.toml \
  --config acceptance-extra-shops.toml --config acceptance-stone-exchanges.toml \
  --apk "$APK" --schema "$SCHEMA" --output maps-pinnacle.toml \
  --combat-output lab-missions-pinnacle.toml
```

`PWM_ACCEPTANCE_PROFILE` принимает итоговый мировой слой, слой боя и прежние дополнительные слои через системный разделитель путей.

```sh
python -m pytest -q -s prototype/tests/game/acceptance_pinnacle_lesson.py
python -m pytest -q prototype/tests/game/test_pinnacle_lesson.py
```
