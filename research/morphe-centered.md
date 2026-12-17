# Глава 5. Собери формы с Layout и проверь вход до CDN

[Курс](morphe-course.md) · [Global 252](morphe-global-252.md) · [Первый вариант Unity](morphe-unity.md)

Цель занятия — получить один APK `local.pwrd.pwm` с заставкой, формами Unity и обязательным архивом внутри. На отдельном эмуляторе проверь вход на собственный тестовый сервер, два имени персонажей и загрузку ресурсов. В этой главе проверяется Global 1.799.0 (252) из Google Play.

**Граница результата.** Вариант `centered` подключается только к локальному стенду. Нажатия на поля выбирают заранее заданные учебные примеры. На шаге TOTP клавиатура не открывается. В centered касание переключает 287082 и 000000. В preview оно показывает ошибку на примере 000000. Ручной ввод кода пока не реализован. После загрузки ресурсов оригинальный WPSDK отдельно запрашивает сетевую конфигурацию. При отключённой внешней сети он показал Network error. Управление персонажем и вход в игровой мир через штатный экран не подтверждены.

## 1. Сначала собери каркас

Пройди [главу 2](morphe-global-252.md) до сборки MPP и [главу 4](morphe-unity.md) до подключения Unity. В проекте шаблона оставь только [LabIdentity.kt](../experiments/morphe/LabIdentity.kt) и [unity/WorldEntry.kt](../experiments/morphe/unity/WorldEntry.kt). Сохрани имя приложения. Проверь в журнале Morphe две операции `Lab identity` и `Unity HTTPS lesson`. Первая меняет идентификатор пакета и значок. Вторая задаёт вход через ролик. Вариант `entry/WorldEntry.kt` в этот проект не добавляй.

Задай абсолютные пути в Linux или WSL. Понадобятся JDK 21, Android SDK с платформой 37.0 и build-tools 36.0.0, uv, OpenSSL, Bash и инструменты из [главы 3](morphe-https-entry.md). Положи в PWM_PROTOBUF_DIR компилятор protoc и protobuf-javalite 3.25.5 по [уроку сообщений](morphe-messages.md). Задай MORPHE_DESKTOP, ANDROID_HOME, XAPK, MPP и ASTC. ASTC указывает на каталог Google Play с `UpdateResPackage/ResVersion.txt`.

Выполняй команды из корня PWMobile. Для полной сборки оставь около 12 ГБ свободного места на временном разделе. Запиши путь lab. В нём останутся сертификат, закрытый ключ тестового сервера и APK. В Git они не должны попасть.

```bash
set -euo pipefail
umask 077
src="$PWD/experiments/morphe"
lab=$(mktemp -d)
echo "$lab"
df -h "$lab" "$PWD"
test -f "$ASTC/UpdateResPackage/ResVersion.txt"
export UV_PROJECT_ENVIRONMENT="$lab/venv"
uv sync --project prototype --locked --no-install-project
bash "$src/api/issue.sh" "$lab/tls"
openssl x509 -in "$lab/tls/ca.pem" -noout -dates -fingerprint -sha256
```

## 2. Напиши геометрию

Открой [layout.py](../experiments/morphe/centered/layout.py). В собственной копии сначала напиши поля класса, затем свойства координат и в конце генератор rows. Сверяйся с [тестами](../experiments/morphe/centered/test_layout.py) после каждого шага. Все размеры указаны в единицах Unity. Центр окна находится в (0, 0), Y возрастает вверх.

```mermaid
flowchart TB
    A["Верх окна"] ---|16| B["Заголовок · 28"]
    B ---|8| C["Контекст · доступно 180"]
    C ---|8| D["Кнопки · 48"]
    D ---|12| E["Низ окна"]
```

| Что меняешь | Поля Layout | Исходное значение |
|---|---|---|
| Окно | width, height | 545 × 300 |
| Заголовок | header_padding, header_height | 16, 28 |
| Внутренние отступы | padding_top, padding_bottom, spacing | 8, 8, 8 |
| Кнопки | button_side_padding, button_padding, button_spacing, button_height | 46, 34, 45, 48 |
| Подпись кнопок | button_font_size, button_text_scale | 28, 0.84 |
| Поля | field_width, field_height | 444 × 32 |
| Текст и флажок | text_height, toggle_size, toggle_gap | 24, 32, 12 |
| Флажки сервера и входа | server_toggle_x, login_toggle_x | −121, −151 |
| SHA-256 | digest_width, digest_height, digest_step | 364, 140, 28 |
| Место для ошибки | reserve_error_space | True |

1. Центр заголовка равен `150 − 16 − 14 = 120`, центр кнопок равен `−150 + 34 + 24 = −92`. Ширина кнопки вычисляется как `(545 − 2 × 46 − 45) // 2 = 204`. Центры пары расположены на X = ±124,5. Для одиночной кнопки X = 0. [Сравни сетки с исходными окнами](screenshots/morphe/margins545/README.md).
2. Между внутренними границами осталось 174. После двух отступов по 8 доступны 158, центр по Y равен +19.
3. Сложи высоты элементов и добавь spacing за каждый промежуток. Вычитай из верхнего края группы половину высоты очередной строки, чтобы получить центр. Затем сдвигай курсор на всю высоту и отступ. Если места мало, генератор остановит сборку.
4. В templates буква T обозначает текст, F — поле, S и L — строки с флажками сервера и входа, H — весь блок SHA-256. У входа TFFL занимает 144. Красная ошибка заменяет имя сервера в первой строке. У повторного доверия TFFT занимает 136. Сначала идёт предупреждение, затем два отпечатка и подсказка.
5. В [scene.py](../experiments/morphe/centered/scene.py) найди blank. На выборе сервера и вводе кода пустая позиция участвует в расчёте высоты, но у неё нет подписи и области нажатия. Поэтому при ошибке адрес, пароль, код и флажки остаются на месте. Для сравнения задай reserve_error_space=False и пересобери сцену. Верни True перед приёмкой.

Проверь подписи объектов 1654, 1708 и 2332. Они используют один размер шрифта и масштаб. Сохрани включёнными привязки 1486 и 1488 у линий заголовка. В режиме preview у окна аккаунта правая кнопка использует серебристый спрайт 2710. Для действий с подтверждением остаётся золотой 2700.

Перед сборкой APK проверь геометрию и обработку реального файла. При повторном запуске укажи новый выходной путь для level0.

```bash
unzip -p "$XAPK" com.pwrd.pwm.apk > "$lab/global.apk"
export PYTHONPATH="$PWD/prototype/src:$src/api:$src/unity"
PWM_GLOBAL_APK="$lab/global.apk" "$lab/venv/bin/python" -m pytest -q \
  "$src/centered/test_layout.py" "$src/unity/test_lesson_scene.py" \
  "$src/entry/test_world_lists.py" "$src/entry/test_timeline.py"
"$lab/venv/bin/python" "$src/centered/scene.py" "$lab/global.apk" "$lab/level0"
sha256sum "$lab/level0"
```

При исходных настройках проверенная сцена имеет SHA-256 `59da0ae971dd87bf6c47a105c7e0ddb8a20d37aaef3c6a257e767d4ecca763e9`. После правки Layout значение изменится.

## 3. Подключи действия и выбери режим

[Компилятор](../experiments/morphe/entry/compile.sh) выбирает один World.java. Для показа форм без сети используй `PWM_UNITY_UI=preview` и [preview/World.java](../experiments/morphe/centered/preview/World.java). Эта версия воспроизводит смену сервера, аккаунта, два отпечатка и отмену. В ней нет сетевой авторизации. Без переменной сохраняется урок главы 4.

Для подключения к стенду повтори [centered/World.java](../experiments/morphe/centered/World.java) по методам.

1. Свяжи display с группами сцены. Индекс группы в коде должен совпадать с порядком templates. Проверь, что назад и крестик ведут по разным маршрутам в режиме preview.
2. В dispatch раздели нажатия и сетевые действия. Пока запрос выполняется, повторное нажатие не создаёт ещё одну сессию.
3. В discover начни с GET /server. При неизвестном корне [PeerTrust](../experiments/morphe/trust/PeerTrust.java) проверяет цепочку по тестовому CA, вложенному в APK. Сверь SHA-256 из четырёх строк с выводом OpenSSL. После подтверждения запрос повторяется с проверкой HTTPS. Ключ сервера остаётся на машине стенда.
4. В login получи результат POST /session. Ответ 202 открывает форму кода. При 401 покажи ошибку в зарезервированной позиции. Для этого опыта [LessonApi](../experiments/morphe/api/LessonApi.java) использует только демонстрационную запись. Код 287082 относится к фиксированному времени стенда.
5. В admitted проверь сессию и открой TCP с одноразовым билетом. Имена LumenFox и AsterOwl приходят от сервера. LessonGame закрывает учебное TCP-соединение после чтения списка. По кнопке «Продолжить» LessonGate открывает штатную проверку ресурсов. Имя в заголовке приходит из /server.
6. В connected проверь восстановление входа. [Renewal](../experiments/morphe/api/Renewal.java) хранит зашифрованный токен продления с ключом Android Keystore. При явном отказе в продлении снова открой форму входа.

## 4. Собери один APK

```bash
PWM_UNITY_UI=centered bash "$src/single.sh" "$XAPK" "$MPP" "$lab/Global-252-lesson.apk" "$lab/tls/ca.pem"
"$ANDROID_HOME/build-tools/36.0.0/apksigner" verify --verbose "$lab/Global-252-lesson.apk"
```

[Сборщик](../experiments/morphe/single.sh) проверяет контрольные суммы исходного APK и patch.252, объединяет обязательные ресурсы, добавляет DEX, сцену и публичный CA. Внешний OBB не нужен. При каждом запуске single.sh выпускается временный ключ подписи. Используй чистый тестовый профиль для новой подписи. Не удаляй оригинальное приложение.

## 5. Проверь вход и повторный запуск

Запусти локальные службы, дождись READY. Параметр worlds включает основной список с двумя локальными адресами и пустой дополнительный список. Новая база стенда создаётся при каждом запуске процесса. Для проверки продления оставь его запущенным.

```bash
PYTHONPATH="$PWD/prototype/src:$src/api" "$lab/venv/bin/python" \
  -u "$src/entry/lesson.py" --folder "$lab/tls" --astc "$ASTC" \
  --worlds "$PWD/experiments/global-local-world-list.txt" | tee "$lab/live.log"
```

Во втором терминале задай тот же lab и AVD. Убедись, что устройство тестовое. Отключи внешнюю сеть эмулятора. При работе на разных машинах сначала соедини три loopback-порта через собственный SSH-туннель. Не открывай стенд в интернет.

```bash
adb devices
for port in 19545 19546 19547; do
  adb -s "$AVD" reverse "tcp:$port" "tcp:$port"
done
adb -s "$AVD" install --streaming "$lab/Global-252-lesson.apk"
adb -s "$AVD" shell am start -n local.pwrd.pwm/lab.pwm.dialog.Start
```

1. После ролика нажми «Подключиться», открой полный отпечаток, сверь его и вернись к подтверждению.
2. Включи «Запомнить вход». Нажми на строку логина для неверного примера и отправь его. После 401 выбери верный пример тем же способом. Дождись 202.
3. Нажатием на код выбери 000000. Проверь 401, затем верни 287082. После двух ответов 201 проверь событие game_login_accepted с двумя персонажами. До этого момента в журнале не должно быть запросов CDN.
4. Нажми «Продолжить» и подтверди загрузку. Проверь ResVersion.txt, Update.info и оба списка миров. После загрузки прерви только тестовый клиент и запусти снова.

```bash
adb -s "$AVD" shell am force-stop local.pwrd.pwm
adb -s "$AVD" shell am start -n local.pwrd.pwm/lab.pwm.dialog.Start
```

5. Нажми «Подключиться». Ожидай /session/refresh 200, /session/ticket 201 и те же имена без кода. Нажми «Продолжить». Проверь первые два запуска в журнале.

```bash
python3 experiments/morphe/entry/timeline.py "$lab/live.log"
adb -s "$AVD" shell dumpsys window | grep -m1 mCurrentFocus
```

На RTX 17 декабря 2026 года проверены отказы 401, TOTP, продление, список персонажей и совпадение MD5 всех 65 файлов первого обновления. После добавления дополнительного списка Android_ZS.txt и NewServerList_ZS.txt вернули 200. В фокусе затем оказалась com.wpsdk.global.core.ui.ActivityTransparent с сообщением Network error. Результат относится к эмулятору Android 14 с отключённой внешней сетью. Учебная сессия не заменяет штатную авторизацию WPSDK.

Для завершения останови сервер сочетанием Ctrl+C и убери три правила adb reverse. Сертификат стенда действителен сутки. Для нового сертификата повтори выпуск и сборку вместе.

```bash
for port in 19545 19546 19547; do
  adb -s "$AVD" reverse --remove "tcp:$port"
done
```
