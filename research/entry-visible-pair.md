# Две видимые роли при повторном входе

9 декабря 2026 года два штатных Global 17990 / ASTC 3715 вошли на
локальный сервер в Tellus City `592/1`. EntryAster — Blademaster,
модель 2. EntrySlate — Blade Soul, модель 17. Обе роли допущены
локальными билетами. В **Settings → Basic** для проверки моделей
предел игроков на экране поднят с 0 до 3.

| Действие | Результат |
| --- | --- |
| Оба клиента в одной сцене | На обоих экранах видны обе модели, сервер передал модели 2 и 17 соседям через `12507`. |
| Роли по очереди прошли короткий участок джойстиком | У EntryAster сохранились восемь позиций, у EntrySlate семь. Наблюдатели получили столько же `11542` с координатами своего соседа. [A до шага](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/entry-visible-20261209/walk-a-view-b-03.png) · [A в движении](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/entry-visible-20261209/walk-a-view-b-14.png) · [B до шага](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/entry-visible-20261209/walk-b-view-a-05.png) · [B в движении](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/entry-visible-20261209/walk-b-view-a-20.png) |
| EntryAster вернулся через **Settings → Characters → Enter** | На втором APK модель исчезла по `10528`, затем вернулась. Та же роль получила последнюю сохранённую позицию без нового билета. [A после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/entry-visible-20261209/a-returned.png) |
| EntrySlate повторил выход и вход | Первый APK получил `10528`, пока экран был перекрыт Nirvana. Обе модели видны после входа B. SQLite сохранила последние позиции обеих ролей. [B после входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/entry-visible-20261209/b-returned.png) |

У EntryAster после ходьбы и повторного входа осталось
`152.828781 / 301.029999 / 129.791199`; у EntrySlate
`154.266815 / 301.019989 / 128.229401`. Проход закрывает наблюдение
двух ролей и их восстановление. Обычная регистрация, отказ пароля и
проверка физического Android относятся к другим пунктам #11.

[События](screenshots/entry-visible-20261209/entry-wire.ndjson) ·
[SQLite до входов](screenshots/entry-visible-20261209/before-reentry.json) ·
[SQLite после входов](screenshots/entry-visible-20261209/after-reentry.json) ·
[#11](https://github.com/CPiracy/PWMobile/issues/11)
