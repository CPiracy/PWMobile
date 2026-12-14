# Прогресс игровой логики PWMobile

Начальная выборка от 14 декабря 2026 года включает 42 тикета и 117 критериев. На старте принято 54 критерия и закрыто 8 тикетов. Этот срез нужен для сравнения. Текущие числа рассчитываются по строкам ниже. При добавлении тикета сохраняйте старые строки, включая закрытые.

Цвет в начале строки совпадает с префиксом заголовка в GitHub. В колонке «Критерии» каждый кружок соответствует одному чекбоксу в описании тикета сверху вниз, включая уже отмеченные. Цифры в последней колонке обозначают номера чекбоксов. Ссылка «Сверка» ведёт к материалам конкретной проверки. Решения о приёмке хранятся в GitHub.

| Цвет | Состояние критерия | Что делать дальше |
| --- | --- | --- |
| 🔴 | Не найдена реализация необходимого действия | Уточнить границы, подготовить воспроизводимый тест |
| 🟠 | Есть часть поведения или упрощённый сценарий | Довести недостающий шаг до локальной проверки |
| 🟡 | Локальная проверка пройдена или нужен только экранный контроль | Проверить через штатный клиент, объединяя совместимые сценарии |
| 🔵 | Не установлено исходное правило или применимость | Сверить имеющиеся данные и Classic. Обращаться к оригиналу только при необходимости |
| ⚪ | Нужен ответ владельца или подготовленный аккаунт | Зафиксировать точное условие и продолжить независимые задачи |
| 🟢 | Критерий принят и отмечен в GitHub | Сохранить доказательство и при повторном открытии пересмотреть статус |

Приоритет заголовка слева направо — 🔴 🟠 🟡 🔵 ⚪ 🟢. Один белый критерий не останавливает работу над другими. Для 🟢 требуются все отметки и закрытие с подтверждённым результатом. Принятое проектное решение не означает автоматически полного совпадения с оригиналом.

## Очередь

| Этап | Тикет | Область | Критерии | Следующий шаг или принятый результат |
| --- | --- | --- | --- | --- |
| 🔴 | [#74](https://github.com/CPiracy/PWMobile/issues/74) | Диктовка | 🟡 🔴 🟡 | 1 — разделить микрофоны игры и клавиатуры на тестовой фразе. 2 — нет подтверждённого маршрута от распознавания к отправке. 3 — после отказа проверить доставку обычного текста в лаборатории. [Сверка](https://github.com/CPiracy/PWMobile/issues/74#issuecomment-7658684868) |
| 🔴 | [#89](https://github.com/CPiracy/PWMobile/issues/89) | Fate Charms | 🔴 🟠 | 1 — для установки и улучшения нет подтверждённой реализации. 2 — [повтор записи пресета после отказа БД](../experiments/test_global_game.py) сохраняет соединение. Остаются зависимый слот и пересчёт. [Сверка](https://github.com/CPiracy/PWMobile/issues/89#issuecomment-7672752365) |
| 🟠 | [#5](https://github.com/CPiracy/PWMobile/issues/5) | Групповое подземелье | 🟡 🟡 🟢 🟠 | 1–2 — [тройки и шестёрки прошли TCP](dungeon-coverage.md#обе-границы-ручного-набора-phoenix-vale). Проверить допуск и итог в двух клиентах с третьим вне группы. 4 — связать активные фазы и двери 3551–3557 с источниками входа. [Сверка](https://github.com/CPiracy/PWMobile/issues/5#issuecomment-7674001893) |
| 🟠 | [#6](https://github.com/CPiracy/PWMobile/issues/6) | Голос в подземелье | 🟠 🟡 🟠 | 1, 3 — связать передачу тестового сигнала с комнатой клиента и сменой лидера. 2 — проверить отказ микрофона, выход и повторное подключение. [Сверка](https://github.com/CPiracy/PWMobile/issues/6#issuecomment-7661403241) |
| 🟠 | [#10](https://github.com/CPiracy/PWMobile/issues/10) | Голос гильдии | 🟠 🟠 🟡 | 1–2 — отдельно проверить доступ к комнате и маршрут записи через клиент. 3 — проверить смену состава и переподключение без внешних служб. [Сверка](https://github.com/CPiracy/PWMobile/issues/10#issuecomment-7674851022) |
| 🟠 | [#13](https://github.com/CPiracy/PWMobile/issues/13) | Бой и награда | 🟢 🟠 🟢 | 2 — проверить право на добычу и получателя после победы вместе с №111. [Полная сумка и две ячейки](inventory-ground-items.md#совместная-победа-в-локальной-сцене) проверены в профиле свободного подбора. [Сверка](https://github.com/CPiracy/PWMobile/issues/13#issuecomment-7673962837) |
| 🟠 | [#15](https://github.com/CPiracy/PWMobile/issues/15) | Переходы между картами | 🟠 🟡 🟢 | 1 — продолжить проверку штатных маршрутов и точек возврата. 2 — сопоставить детализацию, фазу и поверхность при одинаковой камере. [Сверка](https://github.com/CPiracy/PWMobile/issues/15#issuecomment-7659736255) |
| 🟠 | [#22](https://github.com/CPiracy/PWMobile/issues/22) | Guild League | 🟠 🟠 🔵 | 1 — допуск и запреты по зонам. 2 — завершение по цели и рейтинг. Приз при повторе проверен. 3 — установить применимость других режимов, включая класс 800. [Сверка](https://github.com/CPiracy/PWMobile/issues/22#issuecomment-7683298996) |
| 🟠 | [#23](https://github.com/CPiracy/PWMobile/issues/23) | Спутники и транспорт | 🟠 🟡 🟡 | 1 — проверить игровые источники по типам. 2 — показать замену второму клиенту. 3 — проверить истечение временного маунта и сохранение. [Сверка](https://github.com/CPiracy/PWMobile/issues/23#issuecomment-7678101959) |
| 🟠 | [#43](https://github.com/CPiracy/PWMobile/issues/43) | Водные зоны | 🟠 🟡 | 1 — восстановить штатный маршрут Divine Realm. 2 — проверить погружение или ограничение в активной фазе Water Zone и возврат. [Сверка](https://github.com/CPiracy/PWMobile/issues/43#issuecomment-7615272375) |
| 🟠 | [#44](https://github.com/CPiracy/PWMobile/issues/44) | Площадки 450 и 451 | 🔵 🟠 | 1 — найти подтверждённое назначение на верхний слой 451. 2 — отдельно пройти вход и возврат 450. [Сверка](https://github.com/CPiracy/PWMobile/issues/44#issuecomment-7657985650) |
| 🟠 | [#53](https://github.com/CPiracy/PWMobile/issues/53) | Основная цепочка заданий | 🟠 🟠 🟢 | 1 — связать подтверждённые отрезки в непрерывный маршрут. 2 — восстановить календарную цель после разрыва и проверить единственную награду. [Сверка](https://github.com/CPiracy/PWMobile/issues/53#issuecomment-7677932745) |
| 🟠 | [#56](https://github.com/CPiracy/PWMobile/issues/56) | Костюм в мире | 🟢 🟠 | 2 — локализовать причину показа базовой брони после экипировки. Проверить владельца и наблюдателя после входа. [Сверка](https://github.com/CPiracy/PWMobile/issues/56#issuecomment-7653340216) |
| 🟠 | [#62](https://github.com/CPiracy/PWMobile/issues/62) | Cuju | 🟠 🟢 | 1 — проверить штатный допуск, доступность мяча и действия двух участников. Отдельная проверка счёта уже есть. [Сверка](https://github.com/CPiracy/PWMobile/issues/62#issuecomment-7652010424) |
| 🟠 | [#64](https://github.com/CPiracy/PWMobile/issues/64) | Голос обычной группы | 🟠 🟡 | 1 — проверить передачу через комнату игры и изоляцию постороннего. 2 — повторить прослушивание и возврат после выхода. [Сверка](https://github.com/CPiracy/PWMobile/issues/64#issuecomment-7661403605) |
| 🟠 | [#65](https://github.com/CPiracy/PWMobile/issues/65) | Автовоспроизведение | 🟠 🟡 | 1 — доставить голосовое сообщение группы через штатный маршрут. 2 — проверить следующее воспроизведение после перезапуска, настройка уже сохраняется. [Сверка](https://github.com/CPiracy/PWMobile/issues/65#issuecomment-7659534409) |
| 🟠 | [#81](https://github.com/CPiracy/PWMobile/issues/81) | Подбор группы | 🟠 🟡 🟢 | 1 — [ручной набор 3 и 6 проверен на стенде](dungeon-coverage.md#обе-границы-ручного-набора-phoenix-vale). Остаются подбор и требования к ролям. 2 — [явный выбор цели при повторной заявке](../experiments/test_local_party.py) сохраняется при переподключении и сборе группы без продления ожидания. Проверить отмену и общий экземпляр в клиенте. Одиночный отказ подтверждён. [Сверка](https://github.com/CPiracy/PWMobile/issues/81#issuecomment-7683231291) |
| 🟠 | [#91](https://github.com/CPiracy/PWMobile/issues/91) | Карточные формации | 🟢 🟠 | 2 — [повтор переключения после отказа БД](../experiments/test_global_game.py) сохраняет соединение и прежний выбор до успешной записи. Проверить эффект отдельной пары резонанса при смене формации и после входа. [Сверка](https://github.com/CPiracy/PWMobile/issues/91#issuecomment-7674033893) |
| 🟠 | [#111](https://github.com/CPiracy/PWMobile/issues/111) | Discard и подбор | 🔵 🟠 🟡 | 1 — сверить Discard и привязку. 2 — [личный остаток и откат](inventory-ground-items.md#частичная-выдача-при-свободном-подборе) проверены. Остаются право группы и выбор получателя. 3 — подтвердить в клиенте после регрессии. [Сверка](https://github.com/CPiracy/PWMobile/issues/111#issuecomment-7673963194) |
| 🟡 | [#8](https://github.com/CPiracy/PWMobile/issues/8) | Каналы чата | 🟢 🟡 🟢 | 2 — повторить Cross-Server на двух клиентах в разных процессах. TCP и один процесс проверены. [Сверка](https://github.com/CPiracy/PWMobile/issues/8#issuecomment-7681731273) |
| 🟡 | [#11](https://github.com/CPiracy/PWMobile/issues/11) | Вход и выбор роли | 🟡 🟢 🟢 | 1 — чистый профиль, классы, пол и физический Android. Повтор Start на Conquest не проверяет Retry SDK. [Сверка](https://github.com/CPiracy/PWMobile/issues/11#issuecomment-7683548340) |
| 🟡 | [#41](https://github.com/CPiracy/PWMobile/issues/41) | Постройки и свет | 🟡 🔵 🟢 | 1 — снять вход и загрузку двух ориентиров, включая 698. 2 — сравнить с эталоном при совпадающем свете и качестве. [Сверка](https://github.com/CPiracy/PWMobile/issues/41#issuecomment-7659736563) |
| 🟡 | [#46](https://github.com/CPiracy/PWMobile/issues/46) | Доступность подземелий | 🔵 🟡 | 1 — проверить источники и календарь 14 назначений. 2 — пройти разные доступные варианты с выходом. [Сверка](https://github.com/CPiracy/PWMobile/issues/46#issuecomment-7576314089) |
| 🟡 | [#76](https://github.com/CPiracy/PWMobile/issues/76) | Книга спутника | 🔵 🟡 | 1 — установить конкретный источник Dexterity, показана другая награда Skill Book+. 2 — проверить изучение, расход и отказы после входа. [Сверка](https://github.com/CPiracy/PWMobile/issues/76#issuecomment-7683241580) |
| 🟡 | [#88](https://github.com/CPiracy/PWMobile/issues/88) | Артефакты | 🟢 🟡 | 2 — показать рост параметра и Sync в клиенте с сохранением. Расход и повтор есть в тестах. [Сверка](https://github.com/CPiracy/PWMobile/issues/88#issuecomment-7677566439) |
| 🔵 | [#2](https://github.com/CPiracy/PWMobile/issues/2) | Сумка | 🟢 🔵 🟢 | Сортировка проверена. 2 — установить доступность Move и Split. Отсутствие команды пока не принято. [Сверка](https://github.com/CPiracy/PWMobile/issues/2#issuecomment-7682023094) |
| 🔵 | [#19](https://github.com/CPiracy/PWMobile/issues/19) | Валюты | 🔵 🟢 🟢 | 1 — сверить фактическое списание Gold Ingot и баланс после входа. На Conquest видна только котировка этой операции. [Сверка](https://github.com/CPiracy/PWMobile/issues/19#issuecomment-7682252186) |
| 🔵 | [#21](https://github.com/CPiracy/PWMobile/issues/21) | Награды и календарь | 🟢 🔵 🔵 | 2 — найти условие выдачи Qixi S-Box. 3 — проверить смену дня в 04:00 мира. Переполнение сумки и повтор проверены. [Сверка](https://github.com/CPiracy/PWMobile/issues/21#issuecomment-7682316422) |
| 🔵 | [#63](https://github.com/CPiracy/PWMobile/issues/63) | Смена сезона | 🔵 🟢 | 1 — установить фактическую границу сезона и сверить последний и первый результат. Учебная граница проверена отдельно. [Сверка](https://github.com/CPiracy/PWMobile/issues/63#issuecomment-7659792603) |
| 🔵 | [#86](https://github.com/CPiracy/PWMobile/issues/86) | Культивация | 🟢 🔵 | 2 — выделить отдельный прорыв после практики. Attuned 4/4 проверена, следующая стадия требует Crypt of Shadows. [Сверка](https://github.com/CPiracy/PWMobile/issues/86#issuecomment-7677551010) |
| 🔵 | [#141](https://github.com/CPiracy/PWMobile/issues/141) | Динамические витрины | 🔵 🔵 | 1 — получить непустой пример каждой витрины. 2 — сравнить версию и остатки в исходных данных. Локальные квоты уже проверены. [Сверка](https://github.com/CPiracy/PWMobile/issues/141#issuecomment-7575681185) |
| ⚪ | [#18](https://github.com/CPiracy/PWMobile/issues/18) | Аукционы | 🟢 ⚪ 🟢 | 2 — для Guild Auction нужен подготовленный участник по №269. Для снятого лота World Auction место возврата остаётся открытым. [Сверка](https://github.com/CPiracy/PWMobile/issues/18#issuecomment-7675136197) |
| ⚪ | [#96](https://github.com/CPiracy/PWMobile/issues/96) | Sack и KitPack | 🟢 ⚪ ⚪ 🟢 | 2 — два Sack на подготовленной роли уровня 109+. 3 — второй получатель для передачи пустого, заполненного и привязанного Sack. Условия в №269. [Сверка](https://github.com/CPiracy/PWMobile/issues/96#issuecomment-7573986747) |
| ⚪ | [#140](https://github.com/CPiracy/PWMobile/issues/140) | Расчёт Riverside | ⚪ ⚪ | 1 — подготовленная пара участников по №269. 2 — нужен фактический переход статуса сделки. Однократность письма на стенде проверена. [Сверка](https://github.com/CPiracy/PWMobile/issues/140#issuecomment-7675102759) |
| 🟢 | [#7](https://github.com/CPiracy/PWMobile/issues/7) | Личные сообщения | 🟢 🟢 🟢 | Принята доставка Whisper после записи получателю. [Сверка](https://github.com/CPiracy/PWMobile/issues/7#issuecomment-7681502980) |
| 🟢 | [#17](https://github.com/CPiracy/PWMobile/issues/17) | Покупка у NPC | 🟢 🟢 🟢 🟢 🟢 🟢 🟢 | Приняты проверенные витрины. Динамические остатки имеют отдельный критерий в №141. [Сверка](https://github.com/CPiracy/PWMobile/issues/17#issuecomment-7681503931) |
| 🟢 | [#48](https://github.com/CPiracy/PWMobile/issues/48) | Общий склад | 🟢 🟢 | Приняты доступ двух ролей и изоляция другого аккаунта. [Сверка](https://github.com/CPiracy/PWMobile/issues/48#issuecomment-7674507845) |
| 🟢 | [#59](https://github.com/CPiracy/PWMobile/issues/59) | Склад гильдии | 🟢 🟢 | Приняты права доступа и их изменение. [Сверка](https://github.com/CPiracy/PWMobile/issues/59#issuecomment-7674568905) |
| 🟢 | [#79](https://github.com/CPiracy/PWMobile/issues/79) | Полёт | 🟢 🟢 🟢 | Приняты взлёт, управление и посадка. [Сверка](https://github.com/CPiracy/PWMobile/issues/79#issuecomment-7658910561) |
| 🟢 | [#80](https://github.com/CPiracy/PWMobile/issues/80) | Усиление экипировки | 🟢 🟢 🟢 | Приняты исходы усиления и перенос. [Сверка](https://github.com/CPiracy/PWMobile/issues/80#issuecomment-7650783610) |
| 🟢 | [#87](https://github.com/CPiracy/PWMobile/issues/87) | Рукописи | 🟢 🟢 | Принят согласованный источник за задание на локальном сервере. [Сверка](https://github.com/CPiracy/PWMobile/issues/87#issuecomment-7672595842) |
| 🟢 | [#95](https://github.com/CPiracy/PWMobile/issues/95) | Knapsack | 🟢 🟢 🟢 🟢 🟢 🟢 | Приняты перемещение и возврат через Depot. [Сверка](https://github.com/CPiracy/PWMobile/issues/95#issuecomment-7681504889) |

## Проверка обновлений

Из корня проекта в Linux или WSL выполните проверку таблицы и при наличии доступа к репозиторию сравните её с GitHub. Обе команды только читают данные.

```sh
python3 experiments/gameplay_progress.py
gh issue list --repo CPiracy/PWMobile --state all --limit 1000 --json number,title,state,body | python3 experiments/gameplay_progress.py --github
```

Сверка проверяет номера, порядок отметок, итоговый цвет, префикс заголовка и состояние зарегистрированных тикетов. Потеря строки для размеченного тикета считается ошибкой. Изменения смысла критериев и новые тикеты без префикса нужно сверять отдельно. Подробный порядок обновления указан в [AGENTS.md](../AGENTS.md#прогресс-игровой-логики).

[Действия игрока](feature-coverage.md) · [Паритет систем](progress.md#шкала-паритета-с-оригинальным-сервером) · [Подготовленные аккаунты](https://github.com/CPiracy/PWMobile/issues/269)
