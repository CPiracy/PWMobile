# Проверка трёх групп в стартовой сцене

### Global 252 · Центрирование содержимого в окне 545 × 300

Предложение для [#278](https://github.com/CPiracy/PWMobile/issues/278). В учебной сборке проверены 11 вариантов раскладки. Заголовок и кнопки сохраняют положение при смене состояния. Между ними центрируется вся группа видимых элементов. Пустая строка и её отступ исчезают вместе.

```mermaid
flowchart TB
    A["Верх окна"] ---|16| B["Заголовок · 28"]
    B ---|свободное место S| C["Контекст · высота H"]
    C ---|свободное место S| D["Кнопки · 48"]
    D ---|12| E["Низ окна"]
```

- Высота доступной области 196, её центр Y = +8. Высота группы H равна сумме высот видимых элементов плюс 12 за каждый промежуток. Сверху и снизу остаётся S = (196 − H) / 2.
- Текст занимает 24 единицы, поле и строка с флажком — 32. Отступ 12 измеряется между границами элементов. Флажок и подпись центрируются вместе. У каждой кнопки размер 188 × 48, между кнопками 32. Одна кнопка стоит по центру.
- До подтверждения доверия виден введённый адрес. При входе показано имя сервера. В аккаунте видны имя, адрес и логин из памяти. Полный SHA-256 — единый блок 364 × 140 с четырьмя строками через 28.
- Повторное доверие занимает 184 единицы, остаётся по 6. Вход с ошибкой занимает 192, остаётся по 2. Для длинных переводов требуется проверить переносы и переполнение. При появлении ошибки содержимое сдвигается, кнопки остаются на месте.

Проверка выполнена через ADB на RTX, Android 14, 1600 × 900. Имена, адреса и ответы заданы в автономной сцене. Сетевой вход, реальная проверка сертификатов и загрузка CDN в этот опыт не входили.

## Таблица приёмки

При возврате побайтно совпали 12 пар кадров, включая отмену смены сервера крестиком на шагах 26 и 39. Повторяющиеся снимки используют одну ссылку.

| Шаг | Экран | Снимок |
|---|---|---|
| 01 | Выбор сервера | [Кадр 01](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/01.png) |
| 02 | Запомнить сервер | [Кадр 02](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/02.png) |
| 03 | Ошибка адреса | [Кадр 03](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/03.png) |
| 04 | Первое доверие | [Кадр 04](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/04.png) |
| 05 | Полный отпечаток | [Кадр 05](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/05.png) |
| 06 | Назад к подтверждению | [Кадр 04](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/04.png) |
| 07 | Вход без сохранения | [Кадр 07](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/07.png) |
| 08 | Возврат с сохранённой галочкой | [Кадр 02](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/02.png) |
| 09 | Повторное подтверждение | [Кадр 04](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/04.png) |
| 10 | Вход на выбранный сервер | [Кадр 07](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/07.png) |
| 11 | Сохранение входа включено | [Кадр 11](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/11.png) |
| 12 | Неверный логин или пароль | [Кадр 12](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/12.png) |
| 13 | Одноразовый код | [Кадр 13](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/13.png) |
| 14 | Неверный код | [Кадр 14](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/14.png) |
| 15 | Назад к логину с сохранённой галочкой | [Кадр 11](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/11.png) |
| 16 | Повтор ввода кода | [Кадр 13](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/13.png) |
| 17 | Учебное меню · Лира | [Кадр 17](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/17.png) |
| 18 | Аккаунт · Лира | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/18.png) |
| 19 | Вход на текущем сервере | [Кадр 19](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/19.png) |
| 20 | Назад к аккаунту | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/18.png) |
| 21 | Выбор другого сервера | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/21.png) |
| 22 | Изменение отпечатка | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/22.png) |
| 23 | Старый отпечаток | [Кадр 23](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/23.png) |
| 24 | Назад к сравнению | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/22.png) |
| 25 | Новый отпечаток | [Кадр 25](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/25.png) |
| 26 | Отмена крестиком | [Кадр 17](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/17.png) |
| 27 | Прежний аккаунт · Лира | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/18.png) |
| 28 | Выбор сервера | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/21.png) |
| 29 | Назад к аккаунту | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/18.png) |
| 30 | Вход под другим именем | [Кадр 19](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/19.png) |
| 31 | Подтверждение входа | [Кадр 31](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/31.png) |
| 32 | Учебное меню · Астра | [Кадр 32](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/32.png) |
| 33 | Аккаунт · Астра | [Кадр 33](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/33.png) |
| 34 | Выбор второго сервера | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/21.png) |
| 35 | Смена доверия | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/22.png) |
| 36 | Вход на второй сервер | [Кадр 36](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/36.png) |
| 37 | Запрос кода | [Кадр 31](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/31.png) |
| 38 | Ошибка кода | [Кадр 38](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/38.png) |
| 39 | Отмена крестиком | [Кадр 32](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/32.png) |
| 40 | Астра на первом сервере | [Кадр 33](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/33.png) |
| 41 | Повторный выбор | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/21.png) |
| 42 | Подтверждение | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/22.png) |
| 43 | Вход | [Кадр 36](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/36.png) |
| 44 | Одноразовый код | [Кадр 31](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/31.png) |
| 45 | Учебное меню второго сервера | [Кадр 45](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/45.png) |
| 46 | Лира на втором сервере | [Кадр 46](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation-center/46.png) |
