# Учебные сообщения входа на собственной JVM

[Практикум Morphe](morphe-course.md) · [Модели сервера](../prototype/src/pwm/protocol/catalog.py) · [Полная сверка с JVM](protobuf-interop.md)

Задача урока — проверить три тела сообщений сервера на синтетических данных. У учебной учётной записи ещё нет персонажей. [Библиотека](../experiments/morphe/messages/LessonMessages.java) не открывает соединений, не формирует TCP-заголовки и не хранит данные входа. Пример не требует APK и не проверяет Android.

| Модель | Метод `lab.pwm.dialog.LessonMessages` | Условие продолжения |
| --- | --- | --- |
| GC 10001 | `static void checkWelcome(byte[] payload)` | Два поля. Первое от 1 до 2³⁰ − 1, второе содержит положительный номер мира |
| CG 10002 | `static byte[] enter(String ticket)` | Непустая строка без потери при преобразовании в UTF-8. Заполняется только поле 6 |
| GC 10003 | `static void checkAccepted(byte[] payload)` | Явно переданы код 0 в поле 1 и true в поле 38, список персонажей пуст |

Ошибка даёт `IllegalArgumentException`. Останови сценарий на этом шаге. Для двух ответов проверяется точная запись данного учебного профиля, включая порядок. Любое расширение или повтор поля приведут к отказу. Для общего клиента с персонажами потребуется другой контракт. В реестре поле 6 запроса имеет тип string. Локальная проекция сервера читает соответствующие байты. Учебная проверка охватывает только строковое значение.

## Подготовка

Проверено в Pengwin на Linux x86_64 с OpenJDK 21, Bash и uv. Для [генерации Java Lite](https://protobuf.dev/reference/java/java-generated/) использованы два артефакта Maven Central. Держи их вне репозитория.

| Артефакт | SHA-256 |
| --- | --- |
| [protoc 3.25.5](https://repo.maven.apache.org/maven2/com/google/protobuf/protoc/3.25.5/protoc-3.25.5-linux-x86_64.exe) | `d69b0a9ac8264bb3d464ae22742430943aa0a6cdf3734180af5a607c0bf8adaa` |
| [protobuf-javalite 3.25.5](https://repo.maven.apache.org/maven2/com/google/protobuf/protobuf-javalite/3.25.5/protobuf-javalite-3.25.5.jar) | `79a3ff51ac2a8b1be7fffa228483d64974f17f3effffd966b054d87179e45634` |

При первом получении сверены опубликованные рядом файлы SHA-1. [Сборка](../experiments/morphe/messages/build.sh) проверяет зафиксированные SHA-256 перед использованием. Суффикс `.exe` указан в названии Linux-артефакта. Если зависимостей ещё нет, подготовь их один раз.

```bash
export PWM_PROTOBUF_DIR=$(mktemp -d)
base=https://repo.maven.apache.org/maven2/com/google/protobuf
compiler=protoc-3.25.5-linux-x86_64.exe
runtime=protobuf-javalite-3.25.5.jar
curl -fSs "$base/protoc/3.25.5/$compiler" -o "$PWM_PROTOBUF_DIR/$compiler"
curl -fSs "$base/protobuf-javalite/3.25.5/$runtime" -o "$PWM_PROTOBUF_DIR/$runtime"
chmod u+x "$PWM_PROTOBUF_DIR/$compiler"
uv run --no-project --with protobuf==7.36.2 python -c 'from google import protobuf; print(protobuf.__version__)'
```

## Сборка и проверка

Запускай из корня проекта с заданной переменной `PWM_PROTOBUF_DIR`. Укажи новый каталог внутри временной папки. На этом этапе сеть не нужна.

```bash
work=$(mktemp -d)
bash experiments/morphe/messages/build.sh "$work/messages"
jar tf "$work/messages/lesson-messages.jar"
```

1. [Генератор](../experiments/morphe/messages/generate.py) выбирает три дескриптора из `pwm.protocol.catalog.COMMANDS` и пять вспомогательных типов для полей персонажа. Даже пустой список требует их при генерации.
2. Компилятор получает `lesson.pb` и создаёт `generated/lab/pwm/dialog/LessonWire.java`. Разбери вызовы `parseFrom`, `newBuilder` и `toByteArray` в классе урока. Номера полей и кодирование задаёт схема.
3. [Python](../experiments/morphe/messages/check.py) строит оба ответа, а [тест на Java](../experiments/morphe/messages/LessonMessagesTest.java) проверяет их и возвращает запрос с фиксированной строкой `lesson-example`. Python сравнивает его с собственной моделью и проверяет чтение через серверную функцию `game_ticket`. Передавать реальные данные в тест нельзя.

17 декабря две чистые сборки прошли все три положительные проверки и отклонили 18 ошибочных примеров. Среди них обрыв поля, повтор сообщения, отсутствие явного нуля, непустой список персонажей и повреждённая строка. Дескриптор, сгенерированный Java-файл и все файлы классов совпали побайтно. Временные отметки упаковки JAR не сравнивались. Тестовый класс в поставляемый JAR не входит.

## Подключение к учебной сборке

Передай в `javac` оба JAR в пути классов. Для `d8` передай их же как два отдельных входа вместе с классами учебного приложения. Не включай повторно классы из `generated` или `classes`.

```bash
messages="$work/messages/lesson-messages.jar"
lite="$work/messages/protobuf-javalite-3.25.5.jar"
javac --release 17 -classpath "$api:$messages:$lite" -d classes "${sources[@]}"
"$tools/d8" --min-api 34 --lib "$api" --output . classes/lab/pwm/dialog/*.class "$messages" "$lite"
```

В этом фрагменте `api`, `tools` и список исходников `sources` задаёт учебный проект. Совместимость с конкретной сборкой Android проверяется отдельно.
