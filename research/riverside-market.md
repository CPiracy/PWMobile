# Riverside Market в Global 17990

Наблюдения относятся к Global AppGallery 1.799.0 с ASTC 3715. В `SceneNpc[6774]` клиент размещает Vanya (`NpcAttr[3788]`) в классе 1333 на исходной высоте 398,23. Диалог `NpcDialog[1426]` открывает Personal Stall. `P2PSaleCatalog` задаёт валюту покупателя, квоту, диапазон и шаг цены для 579 предметов. `P2PSaleOpenTime` задаёт два интервала для каждого дня. Объект открытой лавки 3789 создаётся динамически, использует `CpsPickable[3789]` и кнопку Visit Stall в радиусе 2.

| Действие | Запрос | Изменение |
| --- | --- | --- |
| Открыть лавку | 10974 с именем | 12599 обновляет сведения владельца, 10870 создаёт объект 3789. Тег 5 в 12599 означает израсходованную часть квоты. |
| Выставить стак | 10223 с GUID предмета, ценой и количеством | Предмет уходит в резерв, списывается сбор за выставление. В витрине появляется отдельный GUID лота. |
| Посетить лавку | 11454 с ID объекта и DataID 3789 | 10486 открывает витрину покупателя. 11634 обновляет её по ID владельца. Тег 11 со значением `-1` обозначает закрытую витрину. |
| Купить лот | 11762 с ID лавки, GUID лота и количеством | В одной транзакции списывается оплата, закрывается лот и создаётся письмо с предметом. |
| Одобрить сделку | Явное действие тестового стенда | Письмо с выручкой создаётся один раз. В живом APK подтверждено зачисление в кошелёк Gold Ingots (B). [Почта](mail.md#связанные-слитки-в-письме) |
| Снять лот или закрыть лавку | 11689 или 11426 | Непроданный предмет возвращается почтой. 10528 убирает закрытый объект лавки. |

На ARM64 подтверждены сериализаторы 12599 (`0x4B1458C`), 10486 (`0x4B11E98`) и 11454 (`0x496ADB0`). Для сбора за выставление клиент умножает цену и количество на курс серебра и ставку из 12599. Исходная справка `24444` указывает 10% за выставление и 10% с продажи. Строки `24519`, `24520`, `24522`, `24523` и `24555` подтверждают возврат и оба вида писем. В классическом 1.7.2 обработчик аукциона отправляет почту участникам и убирает лот в транзакции. В Mobile одобрение и выплата продавцу образуют отдельный переход.

## Проверка в живом APK

Global AppGallery 17990 / ASTC 3715 на Mesa llvmpipe `emulator-5596`. Два тестовых аккаунта последовательно вошли в одну SQLite с сохранённой лавкой. Для допуска и баланса использованы начальные значения стенда.

| Действие | Результат | Кадр |
| --- | --- | --- |
| Продавец открывает лавку у Vanya | Штатный Open Stall отправил 10974, Manage показал имя и продавца | [Vanya](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/vanya.png) · [Меню](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/vanya-option.png) · [Manage](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/personal-stall.png) |
| Продавец выставляет две Wraith Blood по 100 | APK показал сбор 120 000 серебра, отправил 10223 и получил обновление лота, баланс 200 000 → 80 000 | [Цена и сбор](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/stall-listing-price.png) · [Лот выставлен](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/stall-listed.png) |
| Покупатель выбирает Visit Stall и подтверждает две единицы | APK отправил 11454 и 11762; витрина стала пустой, баланс Gold Ingots 300 → 100, предмет поступил письмом | [Visit Stall](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/visit-stall.png) · [Подтверждение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/buyer-confirmation.png) · [После покупки](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/buyer-purchased.png) |
| Покупатель открывает письмо и нажимает Claim | APK показывает две Wraith Blood как полученные, SQLite подтверждает один стак в сумке | [Получение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/buyer-claimed.png) |
| Продавец повторно входит после явного одобрения | До одобрения письма не было. Лабораторное одобрение создало одно письмо; Claim увеличил Gold Ingots (B) с 0 до 180. Обычные слитки остались 300, серебро 80 000. | [До Claim](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/seller-payout-unclaimed.png) · [После Claim](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/seller-payout-claimed.png) |

[Пакеты и снимок SQLite по шагам](screenshots/riverside/live-trade.json)

### Покупка, отмена и закрытие лавки на RTX

8 декабря 2026 года два Global AppGallery 17990 / ASTC 3715 вошли в Riverside (1333/1) на локальном сервере `ff21b34`. В отдельной SQLite LabStallSeller и LabStallBuyer начали с тестовым уровнем 9. У продавца было 300 000 серебра, квота 60 и три непривязанных стака Wraith Blood по 2, 1 и 1 единице. У покупателя было 300 Gold Ingots. Прогон использовал прежний профиль Vanya с доступным лабораторным окном, комиссией 10% за выставление и 10% с продажи. Использованы AVD `emulator-5610` и `emulator-5612`, KVM и Google SwiftShader.

| Действие | Результат |
| --- | --- |
| Продавец открыл RiverPr у Vanya и выставил стак ×2 по 100 | Сбор 120 000 серебра. Покупатель открыл **Visit Stall** и увидел именно этот стак, цену и имя продавца. [Лавка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/seller-stall-open.png) · [Сбор](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/seller-first-list-fee.png) · [Витрина покупателя](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-found-listed-stack.png) |
| Покупатель подтвердил две единицы, затем нажал **Claim** | Списано 200 Gold Ingots, в кошельке осталось 100. Из одного письма получен непривязанный стак ×2. Сделка ожидала одобрения, квота продавца стала 40 из 60. [Подтверждение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-purchase-confirmation.png) · [Письмо](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-purchase-claimed.png) |
| Продавец выставил ещё два стака ×1 и нажал **Cancel** у одного | За каждое выставление списано 60 000 серебра. Отмена закрыла только выбранный лот и вернула его письмом. Покупатель после **Refresh** увидел один оставшийся лот. [Два лота](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-sees-both-unsold.png) · [Cancel](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/seller-remove-action.png) · [После обновления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-after-cancel-refresh.png) |
| Продавец нажал **Close Stall → Confirm** с последним непроданным лотом | Создано отдельное письмо со второй единицей. Витрина у покупателя опустела после **Refresh**, объект и **Visit Stall** исчезли из сцены. A получил два возврата штатным **Claim All**. [Подтверждение закрытия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/seller-close-stall-confirm.png) · [Пустая витрина](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-closed-stall-refresh.png) · [В мире](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-stall-removed-from-scene.png) · [Два письма](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/seller-two-return-letters.png) |
| Лабораторный оператор явно одобрил одну продажу после закрытия | Оба аккаунта снова вошли с новыми билетами. Продавец нажал **Claim** у письма с 180 Gold Ingots (B), то есть за вычетом 20 из 200. Остались 60 000 серебра, 300 обычных и 180 связанных слитков. Оба владельца увидели свои стаки Wraith Blood ×2. [Выплата](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/seller-payout-claimed.png) · [Сумка продавца](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/seller-final-bag.png) · [Сумка покупателя](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/riverside/rtx-20261208/buyer-final-bag.png) |

Снимки SQLite показывают одну сделку, три закрытых лота, закрытую лавку, одно полученное письмо покупателя и три полученных письма продавца. Операторское одобрение было явным действием стенда. Условие автоматического одобрения на исходном сервере остаётся открытым. На `ff21b34` также прошли семь тестов рынка и TCP. [События и состояние](screenshots/riverside/rtx-20261208/riverside-evidence.json) · [#18](https://github.com/CPiracy/PWMobile/issues/18) · [#140](https://github.com/CPiracy/PWMobile/issues/140)

## Запись решения перед выплатой

В [классической лавке 1.7.2](https://github.com/code-bynary/172source/blob/1c425175ae81a35b00d44e05e8e2c64513eabf05/cnet/gamedbd/dbpshopplayerbuy.hrp#L95-L190)
выручка попадает на баланс лавки при покупке. Отдельной стадии проверки
Riverside в этом обработчике нет. Поэтому время одобрения из него вывести
нельзя. На стенде решение по-прежнему принимается явно.

В [тесте отказа записи](../prototype/tests/game/test_global_market.py) SQLite пропускает
обновление отметки одобрения без исключения. До исправления продавец получал
письмо на 180 единиц, хотя сделка оставалась на проверке. Теперь почта
остаётся пустой. После восстановления записи повтор создаёт одно письмо,
следующий запрос сохраняет время первого успешного решения.

### Незавершённый перенос

При пропуске удаления стека из сумки продавца лот мог появиться в продаже
вместе с исходным предметом. Теперь сервер проверяет каждую обязательную
запись. [Регрессия](../prototype/tests/game/test_global_market.py) по очереди пропускает
открытие лавки, удаление предмета, запись лота, снятие с продажи, изменение
квоты, запись сделки и закрытие лавки. Снятие с продажи проверено отдельно
при покупке и при возврате. После отката остаётся один источник предмета,
сохраняются баланс и квота, лишних писем нет. Повторная покупка проходит.

## Как повторить на стенде

Создайте тестовые настройки с `entrance_npc` и `item_ids` для выбора записей из ресурсов. Для воспроизведения приведённого расхода используются Vanya и Wraith Blood.

```json
{
  "entrance_npc": 6774,
  "item_ids": [2301],
  "radius": 2,
  "seller_quotas": {"1": 60},
  "offset_minutes": 0,
  "slots": 2,
  "listing_tax": 10,
  "deal_tax": 10,
  "starting_balances": {"0": 200000, "2": 300}
}
```

```sh
uv run --with UnityPy python experiments/prepare_global_market.py Global.apk il2cpp-dump settings.json > market.json
```

Передайте `--game-market market.json` вместе с `--game-scene` и `--game-bag`. В сцене должна быть Vanya, в каталоге сумки — выбранные предметы из `CommonItem`. Часовой пояс сервера задаётся в настройках. Генератор принимает `--all-day` для управляемого лабораторного прогона вне расписания. Квоту продавца задаёт профиль. Параметр `approval_delay_seconds` по умолчанию равен нулю. Покупка и оба письма тогда сохраняются одной транзакцией. При положительной задержке сервер сохраняет срок выплаты в момент покупки и автоматически проверяет наступившие сроки раз в секунду, включая сделки отключённых продавцов. Перезапуск с другой настройкой не меняет срок. Старые сделки без срока доступны для выплаты сразу.

В TCP-сценарии продавец выставил две единицы по 100, заплатил 120 000 серебра и уменьшил квоту с 60 до 40 после продажи. Покупатель заплатил 200 Gold Ingots и получил две единицы в одном письме. После перезапуска на 59-й секунде письма ещё не было. На 60-й секунде отключённому продавцу начислено 180 Gold Ingots (B) одним письмом. Повторный проход не создал дубля. Вторая покупка за 100 при нулевой задержке сразу доставила продавцу в игре 90 Gold Ingots (B). Отдельно проверены гонка покупателей, отказ при сбое доставки, сохранение квоты после закрытия и ответ устаревшей витрине. [TCP-проверка](../prototype/tests/game/test_global_game.py) · [Транзакционные тесты](../prototype/tests/game/test_global_market.py)

При пропущенной SQLite вставке письма `11762` раньше фиксировал дебет и сделку без доставки. TCP-тест воспроизводит такой отказ и проверяет сохранность обоих балансов, квоты и лота и отсутствие сделки. В новой сессии покупатель завершает сделку с одним списанием и одним письмом. [Тест покупки](../prototype/tests/game/test_global_game.py) · [Тикет #18](https://github.com/CPiracy/PWMobile/issues/18)

Срок `resale_cooldown_seconds` отсчитывается от покупки, независимо от выплаты и получения письма. Ноль разрешает немедленную перепродажу. До истечения срока лавка и мировой аукцион отказывают в выставлении до списания комиссии. Ограничение переходит вместе с вложением письма и частями разделённой стопки. Для объединённой стопки берётся самый поздний срок, поскольку на продажу уходит вся стопка. Если внесение срока не удалось, транзакция покупки или получения письма откатывается.

### Граница проверки протокола

Письмо подтверждает расчёт на сервере. В текущих ответах лавки нет истории сделок и ожидающих проверок. В описании клиента у 10486 есть `reviewList`, а у 12599 есть `dealList`, `reviewList` и `openP2PSaleReview`. Вложенная запись содержит цену, GUID, сроки и состояние. Их отображение в Manage остаётся отдельной проверкой [#274](https://github.com/CPiracy/PWMobile/issues/274). По порядку полей в списке нельзя установить значения состояний.

Для v0.1 оба срока заданы решением владельца. Точные значения в оригинале неизвестны. Время снятия непроданного лота не определяет ни один из двух интервалов. Текущий прогон охватывает целые стопки и заданное место лавки. [Рынок #18](https://github.com/CPiracy/PWMobile/issues/18) · [Почта #20](https://github.com/CPiracy/PWMobile/issues/20) · [Правило одобрения #140](https://github.com/CPiracy/PWMobile/issues/140)
