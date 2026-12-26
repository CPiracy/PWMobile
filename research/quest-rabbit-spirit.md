# Настоящий кроличий дух

После выплаты 2894 нужно осмотреть три отдельных корня персика для клиентского этапа 2895. Полноценный осмотр занимает две секунды на каждом месте. Только затем кроличий дух 6689 открывает личную комнату 411. В ней находятся два двойника 6690 и настоящий 6689. Подтверждение возле двойника не изменяет состояние. Последнее действие у подлинного духа атомарно завершает миссию 2896 и выдаёт награду.

MisPickItem[28950] подтверждает сцену 349, карта задания — три места, MisCopyScene[28960] — вход 349/6689 и класс 411. Маркеры приведены к доступной полке исходного POLE. Расстановка корней, двойников, время взаимодействий и двусторонняя связь транспортного пункта 6 со сценой 349 заданы авторским пакетом. Последующая сдача не требует предмета в рюкзаке. Сохранённая 2894 используется в прежнем виде.

    python experiments/attach_quest_field_maps.py         --config "$WORLD" --config "$COMBAT" --config "$MASK" --config "$VENDOR"         --config "$SHOPS" --config "$STONE_EXCHANGES"         --pack prototype/config/acceptance/quest-rabbit-field.toml --output "$FIELDS"

    python experiments/attach_quest_route_cases.py         --config "$FIELDS" --config "$COMBAT" --config "$MASK" --config "$VENDOR"         --config "$SHOPS" --config "$STONE_EXCHANGES"         --pack prototype/config/acceptance/quest-rabbit-spirit.toml         --apk "$APK" --schema "$SCHEMA" --world-output "$RABBIT_WORLD"

    PWM_ACCEPTANCE_PROFILE="$RABBIT_WORLD:$COMBAT:$MASK:$VENDOR:$SHOPS:$STONE_EXCHANGES"         python -m pytest -q -s prototype/tests/game/acceptance_g1_rabbit_spirit.py

2623→2624. TCP прошёл три подтверждения, два отказа у двойников, переподключение в личной комнате, захват настоящей цели, выплату и возвращение. Старый сюжетный отчёт и уровень заданы в тестовой базе.
