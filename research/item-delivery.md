# Как персонаж получает предметы

Срез [37eccdb](https://github.com/CPiracy/PWMobile/tree/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments) от 15 декабря 2026 года для [#273](https://github.com/CPiracy/PWMobile/issues/273).
Это перечень фактических путей в коде нашего сервера для выбора правил доставки.
Часть функций включается только в соответствующем лабораторном профиле.
Фарм, наземная добыча, подбор и сбор ресурсов исключены. Поведение оригинала
по этому перечню определять нельзя.

Изменение после среза по [#96](https://github.com/CPiracy/PWMobile/issues/96).
Пустой Sack сохраняет исходный GUID при передаче письмом, покупке и возврате
с обеих площадок. У [новых лотов со ставками](../prototype/src/pwm/game/local_auction_bid.py)
тот же GUID сохраняется при прямой выдаче победителю или возврате владельцу.
Для прочих предметов [получение вложения](../prototype/src/pwm/game/global_mail.py)
по-прежнему использует обычное добавление в сумку. [Условия проверки](inventory.md#проверки-вложения-и-передачи).

## Предметные награды

«Нет места» означает, что не хватает ёмкости после объединения совместимых
стопок и списания необходимых материалов. В обычной сумке [планируется](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_inventory.py#L1013)
вся выдача. Если она не помещается, часть стопки самопроизвольно не выдаётся.
Отказ при выдаче сам по себе не гарантирует, что событие можно будет повторить.

| Источник | Сейчас | Если не помещается |
| --- | --- | --- |
| [Сдача задания](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L13971), в том числе несколько предметов | Сумка. Опыт, очки навыков и титул отдельно | Откат сдачи задания. Для обязательных предметов цепочки нужен отдельный выбор |
| [Награда группового подземелья](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L12329), включая автоматическую при победе | Сумка | Отказ, нет отметки о выдаче |
| [Победитель учебного боя](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L11091), включая настроенную награду Guild League | Сумка | Приз не выдан, квитанции нет. Итог боя и возможность забрать приз позже проверять отдельно |
| [Лотерея у Conrad](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L9083) | Камень в сумку | Нет отметки о получении |
| [Обучение полёту](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_flight.py#L174) | Сумка | Завершение выдачи не записано |
| [Ежедневный вход и поздняя отметка](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_daily_sign_in.py#L184) | Привязанный предмет в сумку либо серебро в кошелёк | Отметка за предмет не ставится |
| [Подарок нового сервера](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_new_server_gift.py#L111) | Привязанные вещи в сумку, серебро в кошелёк | Откат всего набора |
| [Активность, в том числе дополнительные пороги](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_activeness.py#L155) | Сумка | Награда не отмечается полученной |
| [Отдельное достижение](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_achievements.py#L262) | Сумка либо серебро в кошелёк | Нет отметки о выдаче предмета |
| [Награды за очки достижений](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_achievements.py#L197) | Сначала сумка, затем письмо по каждой не поместившейся позиции | Почта должна быть включена, позиция должна помещаться в одну стопку, требуется доступный идентификатор. Иначе отказ. Один набор может разделиться |
| [Праздничный рецепт](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_inventory.py#L247) | Награда в сумку через локальный API | Откат материалов, лимита и квитанции. Выбор из полученного сундука — следующая операция |
| [Недельный бонус тестового пополнения](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/lab_test_recharges.py#L211) | Сумка, только лабораторный сценарий | Предмет не выдаётся. Реальные платежи исключены |

Ни один из этих путей не доказывает отдельную автоматическую выдачу
предметов за сам факт повышения уровня. Следует смотреть источник, например
достижение или задание. Тренировка, разблокировка, титул, питомец и
числовые изменения характеристик могут вообще не создавать предмет.

## Покупки, торги и возвраты

| Источник | Получатель и способ | Если нет места в сумке |
| --- | --- | --- |
| [Магазин NPC](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_shop.py#L219), включая лимитные покупки | Покупатель, сумка | Покупка не завершается |
| [Mall](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_mall.py#L57) | Покупатель, сумка | Отказ |
| [Витрина Limit Shop](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_limit_shop.py#L120) | Покупатель, сумка | Отказ |
| [Витрина Common Limit Shop](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_common_limit_shop.py#L149) | Покупатель, сумка | Отказ |
| [Token Shop](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_token_shop.py#L152) | Товар за жетоны в сумку. Сами жетоны на балансе | Отказ в выдаче товара |
| [Ежедневный обмен](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_exchange.py#L101), Hero’s Order и камни | Предмет за валюту в сумку | Отказ |
| [Обратный выкуп у NPC](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_shop.py#L293) | Восстанавливается исходный GUID, привязка и количество | Требуется пустая ячейка. Обычное предметное письмо не сохраняет исходный GUID |
| [Riverside, покупка](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_market.py#L303) | Предмет покупателю письмом, с ограничением перепродажи при его наличии | Можно забрать позднее до истечения письма |
| [Riverside, расчёт](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_market.py#L334) и [снятие с продажи](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_market.py#L341) | Продавцу письмо со слитками или непроданным товаром | Получение товара можно отложить |
| [Мировой аукцион с фиксированной ценой](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_auction.py#L522) | Предмет покупателю письмом, выручка продавцу в кошелёк | Место требуется при получении вложения |
| [Отмена или истечение выставленного лота](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_auction.py#L450) | Продавцу письмо с предметом | Получение можно отложить |
| [Учебные торги со ставками](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_auction_bid.py#L444), обычные и гильдейские | Предмет победителю либо обратно продавцу в сумку. Расчёт в учебных кредитах отдельно | Закрытие откатывается, нужен повтор. Не смешивать с фиксированной ценой и будущими наградами события #18 |

## Преобразования, перемещения и служебные операции

| Операция | Сейчас и ограничения |
| --- | --- |
| [Крафт и побочный продукт](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_craft.py#L411) | В сумку после расхода материалов. Для успеха должны поместиться оба результата |
| [Combine](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_item_combine.py#L98) | Результат в сумку. Сохранять согласованность расхода и выдачи |
| [Разбор при сортировке](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L6773) | Предметы в сумку, валютные результаты в баланс. При нехватке места транзакция прерывается |
| [Выбор из сундука](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L14901) | Заменяет сундук выбранной вещью. При отказе сундук сохраняется |
| [Письмо игрока](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_mail.py#L323) | Пересылается стопка либо серебро, с переносом ограничения перепродажи для вещи |
| [Получение вложения](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_mail.py#L478) | В сумку или кошелёк. Если места нет, вложение остаётся непринятым. Повторно отправлять его почтой нельзя |
| [Профиль системной почты](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L10764) | Заранее заданные письма. Содержимое забирает получатель |
| [Снятие экипировки](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_equipment.py#L180), [Sack](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_equipment.py#L56), [склады](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_depot.py#L374) | Перенос существующего экземпляра с идентификатором. Сумка, склад, общий или гильдейский склад и контейнер не являются источниками новой награды |
| [Ручная выдача на стенде](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L14783) | Прямая запись в сумку, при отказе возвращается отрицательный результат |

В отдельной [учебной кампании](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L828) используется словарь
количеств. В него попадают [задания и выбор](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L519),
[диалоги](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L640), [крафт](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L954), [покупки](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L1384),
[дневные награды](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L1497), [активность](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L1537),
[события](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L1577), [достижения](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L1607),
[испытания](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_campaign.py#L2018) и [сезонный приз](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/local_round.py#L864).
Это не дополнительные пути выдачи в ячейки Global. Для переноса такого сценария
в основной сервер способ доставки нужно выбирать отдельно.

## Срок хранения и решения для обсуждения

[При записи письма](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_mail.py#L235) считаются уже активные письма адресата.
Если их меньше 50, новое письмо бессрочное. Начиная с 51-го срок равен
21 суткам для слитков, 10 для прочих вложений, включая серебро, 4 для
пустого письма. Время считается от отправки. Отметка «избранное» не меняет
срок. [По истечении](https://github.com/CPiracy/PWMobile/blob/37eccdb2da6a9214e21105b8ea7d09a5692179a7/experiments/global_game.py#L5355) клиент скрывает письмо, сервер
отфильтровывает его из доступных. Это не физическое удаление строки из БД.

Предлагаемые режимы для #273, пока без изменения поведения сервера.

| Группа | Предложение | Что согласовать |
| --- | --- | --- |
| Обычные награды и праздничные сундуки | Всегда письмом | Нужен ли бессрочный срок у непринятых наград и следует ли включать почту автоматически |
| Сюжетные предметы | Сразу в сумку | Как избежать блокировки следующего задания, если предмет лежит в почте |
| Покупки, выдаваемые в сумку | В сумку, при нехватке места весь заказ письмом | При нескольких позициях сохранять весь комплект одним способом. Привязка, лимит, списание и создание писем должны быть атомарными |
| Торги с уже работающей почтой | Сохранить текущий маршрут | Отдельно решить судьбу выручки и возвратов |
| Крафт, Combine, сортировка, открытие сундука | В сумку | При отказе сохранять исходные вещи |
| Перенос, обратный выкуп, получение вложения | Без автоматической пересылки | Сохранить GUID, состояние, ограничение перепродажи и право собственности |

Для каждой группы определить значение по умолчанию и при необходимости
исключение по источнику. Отправлять при нехватке места можно только при
подтверждённой нехватке ёмкости. Ошибки записи, неверный предмет и отсутствие
прав должны отменять операцию. Перед сменой режима проверить повтор запроса,
перезапуск, параллельную выдачу, границы срока и недоступную почту.

Проверка среза выполнена по вызовам `add_items`, `store_items`, `Mail`,
`deliver`, прямым вставкам в таблицы инвентаря и вызовам `change_item`.
Это статическая сверка исходного кода, без нового прогона APK.
