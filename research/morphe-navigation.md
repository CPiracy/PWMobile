# Проверка навигации в Global 252

17 декабря 2026 года. Задача [#278](https://github.com/CPiracy/PWMobile/issues/278).

[Учебный пример](../experiments/morphe/navigation) воспроизводит переходы в стартовой сцене Unity. Экран аккаунта показывает данные из памяти приложения. Два флажка независимы. «Назад» возвращает на предыдущий шаг выбранного маршрута. Крестик при переключении отменяет попытку целиком. При первом входе крестика нет.

## Границы проверки

- Android 14, `emulator-5594`, 1600 × 900. Эмулятор на RTX работал в режиме полёта с Android Emulator OpenGL ES Translator (Google SwiftShader), GLES 3.0.
- Под снимками ADB добавлена строка с конфигурацией. В таблице приведены все 46 шагов. Для побайтно одинаковых кадров используется одна ссылка.
- Имена, адреса, отпечатки, ответы и коды заданы в примере. Нажатие на демонстрационное поле показывает ошибку. Ввод личных данных не предусмотрен. Учебное меню заменяет главное меню игры.
- Проверялась навигация. Сервис авторизации, смена действующих сессий на сервере, проверка сертификатов, загрузка CDN и полный установочный пакет в этом опыте не проверялись.
- На русском языке обе подписи при смене отпечатка и четыре строки полного SHA-256 помещаются в рамки. Длинные переводы требуют отдельной проверки.

## Размеры в стартовой сцене

В исходном Global 252 текстура `common_x_frame_03` (256 × 128 пикселей, объект 11 в `sharedassets0.assets`) используется при разных размерах окна. В `level0` фон `UpdateTip` и `ErrorTip` имеет размер 482 × 266 единиц Unity, а фон `PrivacyProtectMessagebox` — 545 × 300. Большое окно `PrivacyProtectWindow` использует другую текстуру `common_x_frame_02` и рамку 1056 × 588.

Для упражнения выбрали размер 574 × 360. Две кнопки шириной 252 с промежутком 16 занимают 520 единиц. По краям остаётся по 27. Высота поля равна 38, основной шаг строк — 44. В просмотре SHA-256 четыре строки с шагом 28 помещаются в рамку 364 × 140. У строк отпечатка и служебных подписей нет своих областей нажатия.

| Сцена | [Исходная сетка 640 × 420](https://github.com/CPiracy/PWMobile/blob/42670645bfc1271bef83a64a1ef9376202787081/research/morphe-navigation.md) | Компактная сетка 574 × 360 |
|---|---|---|
| SHA-256 | [Шаг 52](https://github.com/CPiracy/PWMobile/blob/42670645bfc1271bef83a64a1ef9376202787081/research/screenshots/morphe/navigation/05.png) | [Шаг 28](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/05.png) |
| Ошибка входа | [Поля высотой 42](https://github.com/CPiracy/PWMobile/blob/42670645bfc1271bef83a64a1ef9376202787081/research/screenshots/morphe/navigation/12.png) | [Поля высотой 38](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/12.png) |

## Как проверить

Из корня репозитория запустите в Bash с JDK 21 и установленными зависимостями разработки из `prototype`. Задайте `PWM_GLOBAL_APK` как путь к исходному Global 252.

```bash
set -eu
src="$PWD/experiments/morphe"
lab=$(mktemp -d)
javac --release 17 -encoding UTF-8 -d "$lab" "$src/navigation/Flow.java" "$src/navigation/FlowTest.java"
java -ea -cp "$lab" lab.pwm.dialog.FlowTest
PYTHONPATH="$src/unity" uv run --project prototype --no-install-project python \
  "$src/navigation/scene.py" "$PWM_GLOBAL_APK" "$lab/level0"
sha256sum "$lab/level0"
```

Контрольная сумма сцены при проверке — `5237288a957dd90b74a9b37750054ddd690353a9583f559f1cef676e6ef97603`.

Это отдельный вариант [упражнения с Unity](morphe-unity.md). При сборке учебной сцены используйте полученный файл как `entry/level0`. Компилируйте `unity/Start.java`, `navigation/World.java` и `navigation/Flow.java` с теми же заглушками Unity. Оба варианта World имеют одно имя класса, включайте только один. Обычная сборка упражнения остаётся без изменений.

## Таблица приёмки

При возврате побайтно совпали 12 пар исходных PNG. В частности, после отмены на шаге 26 осталась Лира, после отмены на шаге 39 осталась Астра. На шаге 46 завершилось переключение на второй учебный сервер.

| Шаг | Что видно | Снимок |
|---|---|---|
| 01 | Выбор сервера | [Кадр 01](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/01.png) |
| 02 | Запомнить сервер | [Кадр 02](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/02.png) |
| 03 | Ошибка адреса | [Кадр 03](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/03.png) |
| 04 | Первое доверие | [Кадр 04](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/04.png) |
| 05 | Полный отпечаток | [Кадр 05](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/05.png) |
| 06 | Назад к подтверждению | [Кадр 04](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/04.png) |
| 07 | Вход без сохранения | [Кадр 07](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/07.png) |
| 08 | Возврат с сохранённой галочкой | [Кадр 02](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/02.png) |
| 09 | Повторное подтверждение | [Кадр 04](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/04.png) |
| 10 | Вход на выбранный сервер | [Кадр 07](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/07.png) |
| 11 | Сохранение входа включено | [Кадр 11](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/11.png) |
| 12 | Неверный логин или пароль | [Кадр 12](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/12.png) |
| 13 | Одноразовый код | [Кадр 13](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/13.png) |
| 14 | Неверный код | [Кадр 14](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/14.png) |
| 15 | Назад к логину с сохранённой галочкой | [Кадр 11](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/11.png) |
| 16 | Повтор ввода кода | [Кадр 13](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/13.png) |
| 17 | Учебное меню · Лира | [Кадр 17](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/17.png) |
| 18 | Аккаунт · Лира | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/18.png) |
| 19 | Вход на текущем сервере | [Кадр 19](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/19.png) |
| 20 | Назад к аккаунту | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/18.png) |
| 21 | Выбор другого сервера | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/21.png) |
| 22 | Изменение отпечатка | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/22.png) |
| 23 | Старый отпечаток | [Кадр 23](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/23.png) |
| 24 | Назад к сравнению | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/22.png) |
| 25 | Новый отпечаток | [Кадр 25](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/25.png) |
| 26 | Отмена крестиком | [Кадр 17](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/17.png) |
| 27 | Прежний аккаунт · Лира | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/18.png) |
| 28 | Выбор сервера | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/21.png) |
| 29 | Назад к аккаунту | [Кадр 18](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/18.png) |
| 30 | Вход под другим именем | [Кадр 19](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/19.png) |
| 31 | Подтверждение входа | [Кадр 31](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/31.png) |
| 32 | Учебное меню · Астра | [Кадр 32](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/32.png) |
| 33 | Аккаунт · Астра | [Кадр 33](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/33.png) |
| 34 | Выбор второго сервера | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/21.png) |
| 35 | Смена доверия | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/22.png) |
| 36 | Вход на второй сервер | [Кадр 36](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/36.png) |
| 37 | Запрос кода | [Кадр 31](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/31.png) |
| 38 | Ошибка кода | [Кадр 38](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/38.png) |
| 39 | Отмена крестиком | [Кадр 32](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/32.png) |
| 40 | Астра на первом сервере | [Кадр 33](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/33.png) |
| 41 | Повторный выбор | [Кадр 21](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/21.png) |
| 42 | Подтверждение | [Кадр 22](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/22.png) |
| 43 | Вход | [Кадр 36](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/36.png) |
| 44 | Одноразовый код | [Кадр 31](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/31.png) |
| 45 | Учебное меню второго сервера | [Кадр 45](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/45.png) |
| 46 | Лира на втором сервере | [Кадр 46](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/morphe/navigation/46.png) |
