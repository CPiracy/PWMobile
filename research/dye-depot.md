# Доступ к Dye Depot в Global

9 декабря 2026 года одна и та же Vulpine в штатном Global 17990 /
ASTC 3715 дважды вошла в Tellus City. В контрольном входе
авторский сервер отправил `12035[803]=1`, как в трёх сохранённых
ответах Conquest.

| Ответ сервера | Действие клиента | Видимый результат |
| --- | --- | --- |
| Поле 803 отсутствует | **Bag → Dye** | Сообщение **This feature is not available yet.** [Кадр](screenshots/dye-depot-20261209/dye-closed-alert.png) |
| 803 = 1 | **Bag → Dye** | Открылась отдельная решётка **Dye Depot 0/45**. Обычная сумка осталась `0/40`. [Кадр](screenshots/dye-depot-20261209/dye-open.png) |

Справка указывает 40 ячеек, счётчик склада показывает 45.
Вместимость не измерялась. Для приёмки остаются расход реагента,
сохранение цвета и отображение костюма у второго игрока.
[Справка](screenshots/dye-depot-20261209/dye-help.png) ·
[Два ответа конфигурации](screenshots/dye-depot-20261209/native-messages.ndjson) ·
[#56](https://github.com/CPiracy/PWMobile/issues/56)
