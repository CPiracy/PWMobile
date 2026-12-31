# Управление правом приглашать в гильдию

9 декабря 2026 года штатный Global 17990 / ASTC 3715 вошёл в Archosaur
`6/1` синтетическим главой гильдии. В сравнительном опыте изменилось
поле 40 сообщения `12035`. В пяти сохранённых ответах исходного
Global значение этого поля равно 1.

| Конфигурация | Действие | Видимый результат |
| --- | --- | --- |
| Поле 40 отсутствует | **Menu → Guild** | **This feature is not available yet.** [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261209/a-guild.png) |
| Поле 40 равно 1 | **Guild → Members → Permission** | Открылась вкладка прав с пунктом **Recruit Members**. Запрос `11369` получил минимальный ответ `11279`. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261209/a-guild-permission.png) |

После разбора минимального `11279` клиент записал
`NullReferenceException` в `Guild.UpdateData`. Состав и названия
должностей остались пустыми, нажатие не отправило `12551`.
[Запросы и ответы](screenshots/guild-authority-20261209/authority-green.ndjson) ·
[Кадр вкладки Members](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261209/a-guild-members.png)

Авторский профиль с двумя принятыми ролями отдельно проверяет
`12551 → 12526` по TCP. Глава меняет младший бит **Join** для
Member, право приглашать выдаётся и отзывается на сервере. Обе
принятые роли получают новую маску. Посторонний и вышедшая роль
не получают чужие права или закрытый состав. Повторный вход
восстанавливает сохранённый отзыв. Должности Chief и Member задаются
при создании профиля.
[Тест авторской гильдии](../prototype/tests/game/test_global_game.py) ·
[#9](https://github.com/CPiracy/PWMobile/issues/9)

## Форма записи состава и названий должностей

В Global 17990 `Guild.UpdateData` по `0x3D007B0` проверяет вложенный
`hideonline` перед `GuildMember.InitHideOnline`. Сериализатор
`_GuildMember` по `0x4109E14` пишет ключ `BA 01`, поле 23 с вложенным
сообщением. `_GUILDMEM_HIDEONLINE` сериализует bool в поле 1 и время
в поле 2. Авторский профиль выдаёт обоим участникам нейтральное
состояние `(0, 0)`. Код сохраняет настоящие роли и назначения профиля.

Отдельно `GC_GUILD_RET_INFO` по `0x410FFF4` пишет `72`, повторяемое
строковое поле 14. Авторский профиль передаёт шесть названий в порядке
существующих масок поля 10. Повторяемые поля, в том числе уровни гильдейских
бонусов, создаются как пустые списки при отсутствии записей. Это видно в
конструкторе `0x410D00C` и перед чтением потока в `0x410D270`.

TCP-тест проверяет `hideonline` в обеих формах списка (`11279` и `12572`)
и порядок названий должностей. На прежней форме тот же тест не находил
поле 23 в первой записи состава.
[Тест авторской гильдии](../prototype/tests/game/test_global_game.py)

## Выдача и отзыв Recruit Members в Global

В двух Global AppGallery 17990 / ASTC 3715 на Pengwin глава и участник
открыли гильдию в авторском Archosaur City `6/1`. До изменения пакета Info
показывала пустой состав. С вложенным полем 23 и названиями из поля 14
оба клиента увидели одну и ту же пару Chief и Member.

Глава открыл **Guild → Members → Permission → Member** и дважды нажал
**Recruit Members**. Запросы `12551 {1:4,2:1}` и `12551 {1:4,2:0}`
получили `12526` с соответствующим битом Member. SQLite сохранила сначала 1,
затем 0, сохранив состав и право главы. У участника после повторного
открытия вкладки Members кнопка Applications появилась при выданном
праве и исчезла после отзыва. Авторский TCP-тест дополнительно проверяет
синхронизацию обеим ролям, допуск к операции приглашения и повторный вход.

Третья роль вошла без членства. Кнопка Guild открыла публичный экран
поиска с **Apply** и **Create Guild**. На этом профиле справочник гильдий
пуст, закрытый состав и экран Permission для этой роли недоступны.
[Экран посторонней роли](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261210/outsider.png)

Время последнего выхода этот профиль не передаёт, поэтому поле Status
показывает `56 years ago` от начала эпохи Unix.
Проверка присутствия друга выполнена отдельно в штатном My Friends.
[Присутствие друга](world-chat.md#обновление-присутствия-друга)

[Пустой состав до](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261210/before-info.png) ·
[Состав и должности после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261210/after-info.png) ·
[Право выдано](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261210/grant-chief.png) ·
[Applications участника](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261210/grant-member.png) ·
[Право отозвано](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261210/revoke-chief.png) ·
[Applications скрыта](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guild-authority-20261210/revoke-member.png) ·
[Запросы и маски](screenshots/guild-authority-20261210/authority.ndjson) ·
[SQLite после выдачи](screenshots/guild-authority-20261210/granted.json) ·
[SQLite после отзыва](screenshots/guild-authority-20261210/revoked.json)
