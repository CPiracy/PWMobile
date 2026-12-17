# Глава 2. Свой патч для локальной копии Global 252

[Первая глава](morphe-course.md) · [Эталон Kotlin](../experiments/morphe/LabIdentity.kt) · [Задача #278](https://github.com/CPiracy/PWMobile/issues/278)

После занятия у тебя будет собственный MPP с одной операцией `Lab identity`. На выходе ожидаем `local.pwrd.pwm`, новый значок и прежнее имя Perfect World во всех локалях исходной сборки. Стартовая Activity, заставка и код клиента сохраняются. Результат подписываем одноразовым учебным ключом и проверяем без установки. В §3 будет свой файл `identity.mpp` только с этой операцией. У эталонной сборки из первого урока есть одноимённый файл, в который входит ещё и `OpenDialogs`. Для этого занятия используй файл из §3.

| В первой главе | Здесь |
| --- | --- |
| Учебный APK 1.0 | Копия APK 1.799.0 с кодом версии 252 из локального XAPK |
| `lab.pwm.dialog` → `lab.pwm.practice` | `com.pwrd.pwm` → `local.pwrd.pwm` |
| Ссылка тестовой instrumentation следует за пакетом | Уточняем только ссылки манифеста, привязанные к собственному идентификатору |
| `OpenDialogs` открывает наши формы | В MPP входит только `LabIdentity.kt`. Штатная точка входа остаётся прежней |
| Нет внешних файлов | Для двух OBB меняется только путь копии |

## 1. Отдели исходник от результата

Подготовь [инструменты из первого урока](morphe-learning-plan.md#подготовка), Bash, unzip, Python 3 и OpenSSL. Проверь место на диске для рабочей копии. Два OBB вместе занимают около 3,94 ГБ. Укажи абсолютные пути в `ANDROID_HOME`, `MORPHE_DESKTOP` и переменной `archive`. Для повторения без сети укажи также `MORPHE_TEMPLATE` с локальным клоном шаблона, `GRADLE_BIN` с Gradle 9.9.4 и подготовленный кеш Gradle. Все команды выполняй в одной отдельной сессии Bash из корня PWMobile. При ошибке сеанс с `set -e` завершается. Запиши показанный путь `work`.

```bash
archive='/путь/к/Perfect-World-Mobile_1.799.0_apkcube.xapk'
set -euo pipefail
umask 077
src="$PWD/experiments/morphe"
work=$(mktemp -d)
tools="$ANDROID_HOME/build-tools/36.0.0"
desktop=$(realpath "$MORPHE_DESKTOP")
cd "$work"
echo "$work"
echo "7d6a28a58bd772f80646f6c4aa3bf5fae7836ded0702705750a5bd5d6144b583  $desktop" | sha256sum -c -
unzip -p "$archive" com.pwrd.pwm.apk > global.apk
echo 'aff0d52a2b4185064058c14da4d330ff7fe9034e1fa919b012f186444b95283a  global.apk' | sha256sum -c -
"$tools/aapt2" dump badging global.apk > original.txt
head -1 original.txt
grep -c '^application-label' original.txt
git clone --quiet --no-local "${MORPHE_TEMPLATE:-https://github.com/MorpheApp/morphe-patches-template.git}" student
git -C student switch --quiet --detach 14c57f5ed8013ca20bc8e39b0b5fd558a859331e
pkg=student/patches/src/main/kotlin/app/template/patches
mv "$pkg/example" "$work/example"
mkdir "$pkg/lab"
file="$pkg/lab/LabIdentity.kt"
```

Контроль — обе суммы совпали, в первой строке стоят `com.pwrd.pwm`, `252` и `1.799.0`, затем напечатано `95`. При отличии остановись и сверь сборку. В архиве здесь один `com.pwrd.pwm.apk`. Ничего не распаковывай поверх каталога игры.

## 2. Набери Kotlin за пять шагов

Открой в редакторе путь из `echo "$file"`. Создай пустой файл UTF-8 с переводами строк LF. Будем набирать по одному фрагменту [нашего кода](../experiments/morphe/LabIdentity.kt) и после сохранения сравнивать написанную часть. Вызов `fragment` выводит фрагмент, `verify_prefix` сверяет весь текст от начала до заданной строки. Пустой вывод сравнения означает точное совпадение. Пока есть расхождения, разбери их по одной строке. До завершения пятого шага блоки Kotlin открыты.

```bash
fragment() {
    local first=$1 last=$2
    sed -n "${first},${last}p" "$src/LabIdentity.kt"
}
verify_prefix() {
    diff -u <(head -n "$1" "$src/LabIdentity.kt") "$file" || echo "Review lines 1–$1"
}
fragment 1 25
```

| Выведи и набери | Разберись перед продолжением | Запусти после сохранения |
| --- | --- | --- |
| `fragment 1 25` | Раздели имя цели и пакет приложения. Фильтр Morphe видит `1.799.0`. Конкретную ревизию 252 мы уже проверили по заголовку APK и SHA-256 | `verify_prefix 25` |
| `fragment 26 40` | `check(!icon.exists())` предотвращает замену существующего ресурса. Три контура создают наш треугольник. Вектор должен получить собственный путь в `drawable` | `verify_prefix 40` |
| `fragment 41 49` | Найди единственный `application`. Меняется `android:icon`. Почему не требуется запись в `android:label`? На какой ветке `when` остановится Global? | `verify_prefix 49` |
| `fragment 50 57` | Ветка `instrumentation` относится к учебной программе. В Global объявление и ссылка на собственное разрешение AndroidX должны сохранить одинаковое имя после переноса. Уровень защиты и запрошенные права сохраняются | `verify_prefix 57` |
| `fragment 58 68` | Отбери только собственные `authorities` с точкой после старого полного идентификатора. Общие имена внешних SDK остаются прежними. Последним запиши пакет в корне и закрой блоки | `verify_prefix 68` |

Контрольный вопрос. Почему глобальная замена текста `com.pwrd.pwm` опасна для результата? Она может изменить полные имена существующих классов и ссылки вне согласованного списка. Проверка манифеста отклонит такие изменения.

## 3. Собери только этот патч

```bash
cmp "$src/LabIdentity.kt" "$file"
(
    cd student
    if [[ -n ${GRADLE_BIN:-} ]]; then
        "$GRADLE_BIN" --offline clean buildAndroid --no-build-cache
    else
        bash gradlew clean buildAndroid --no-build-cache
    fi
) > build.log 2>&1
grep 'BUILD SUCCESSFUL' build.log
cp student/patches/build/libs/patches-1.0.0.mpp identity.mpp
```

Дождись `BUILD SUCCESSFUL`. Если сборка остановилась, начни с `tail -40 build.log`. Проверь, что в `"$pkg/lab"` лежит один исходник. Пример шаблона вынесен из дерева сборки. Папки с клиентом и OBB туда не попадают.

## 4. Примени, подпиши и попробуй ошибиться

```bash
java -jar "$desktop" patch --unsigned -p identity.mpp -o unsigned.apk global.apk > patch.log 2>&1
grep 'Applied:' patch.log
test "$(grep -c 'Applied:' patch.log)" -eq 1
grep -Fq 'Applied: Lab identity' patch.log
"$tools/zipalign" -P 16 4 unsigned.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=OfflineLab -validity 1
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out local.apk aligned.apk
unset LAB_PASSWORD
"$tools/apksigner" verify local.apk > verify.log 2>&1
"$tools/zipalign" -c -P 16 4 local.apk
python3 -B "$src/check.py" "$tools/aapt2" global.apk local.apk local.pwrd.pwm
if python3 -B "$src/check.py" "$tools/aapt2" global.apk local.apk lab.pwm.practice 2>negative.log; then
    echo 'Wrong target accepted' >&2
    exit 1
fi
grep -F 'ValueError: Unexpected package or version' negative.log
```

Ожидай ровно одну строку `Applied: Lab identity` и результат `95 unchanged labels, icon and payload OK`. Последняя строка `ValueError: Unexpected package or version` подтверждает отрицательный тест. Мы предложили [проверяющему коду](../experiments/morphe/check.py) старую цель из первой главы при том же самом APK. Если проверка её приняла, остановись. Предупреждения `apksigner` о записях `META-INF` смотри в `verify.log`, код возврата должен быть нулевым.

## 5. Проверь обещание про значок

```bash
"$tools/aapt2" dump badging local.apk > result.txt
diff -u <(grep '^application-label' original.txt) <(grep '^application-label' result.txt)
grep '^application-icon-' result.txt | cut -d: -f2- | sort | uniq -c
for apk in global local; do
    "$tools/aapt2" dump xmltree "$apk.apk" --file AndroidManifest.xml \
        | sed -E 's/ \(line=[0-9]+\)//g' > "$apk.xmltree"
done
test "$(wc -l < global.xmltree)" -eq "$(wc -l < local.xmltree)"
paste global.xmltree local.xmltree | awk -F '\t' '$1 != $2 {n++} END {print n, "changed lines"}'
```

Ожидай пустой вывод `diff`, затем восемь ссылок на один `res/drawable/pwm_lab_icon.xml` и 16 изменённых строк. Считать строки полезно для разбора, точный состав изменений уже проверил `check.py`. Из 810 строк манифеста отличаются пакет, значок, две записи одного разрешения AndroidX и 12 собственных имён поставщиков. Проверка также сравнивает содержимое файлов внутри APK по SHA-256. Вне файлов подписи допускаются изменения манифеста и таблицы ресурсов и добавление единственного XML. В частности, оригинальные изображения, DEX и файлы ролика не заменяются. Поведение запуска требует отдельной проверки.

## 6. Сверь копии OBB

```bash
mkdir -p Android/obb/local.pwrd.pwm
for part in main patch; do
    unzip -p "$archive" "Android/obb/com.pwrd.pwm/$part.252.com.pwrd.pwm.obb" \
        > "Android/obb/local.pwrd.pwm/$part.252.local.pwrd.pwm.obb"
done
sha256sum -c - <<'HASHES'
f2ee8b2f9990e60b735dafbf1e417d5cf5d40fb43a155977cd051758502b504b  Android/obb/local.pwrd.pwm/main.252.local.pwrd.pwm.obb
00397495a68e94a9391c24dcaba49b3043d8ee743da8819595a93cc8725aa26f  Android/obb/local.pwrd.pwm/patch.252.local.pwrd.pwm.obb
HASHES
```

Оба результата должны заканчиваться на `OK`. Число 252 относится к коду версии, а `local.pwrd.pwm` в пути и имени файла соответствует установочному идентификатору. Внешние файлы Morphe не обрабатывает.

## 7. Выбери границу опыта

Для статической проверки достаточно первых шести шагов. В этом случае перейди к очистке в конце главы. Для сравнения запусков оставь каталог `work` с собранным APK и копиями OBB до конца §8.

В [отдельном прогоне на Android 14](morphe-learning-plan.md#global-на-отдельном-android-14-avd) совместная установка с исходной игрой остановилась на `INSTALL_FAILED_CONFLICTING_PROVIDER` у внешнего поставщика. При таком отказе остановись. Оставь сторонние идентификаторы и исходное приложение без изменений. Для опыта нужен пустой профиль. Вход в игру и загрузка по сети в программу занятия не входят.

## 8. Сравни холодные запуски на одноразовом эмуляторе

Пользуйся только отдельным пустым профилем. В контрольном опыте 17 декабря использовали Android 14 x86_64 с поддержкой arm64-v8a. Устройство не имело сетевых маршрутов и перенаправлений ADB. На каждом шаге ставили заново один и тот же APK `local.pwrd.pwm` ревизии 252. Перед запуском проверяли отсутствие лишних OBB и SHA-256 каждой перенесённой копии. Уведомления отклоняли. После появления ролика переходили к экрану загрузки.

| Что лежит в каталоге OBB | Первое наблюдение после запуска | Что произошло дальше |
| --- | --- | --- |
| Пусто | `No Table Assetbundle` | Нет запроса версии |
| Только `main` | Та же ошибка таблиц | Нет запроса версии |
| Только `patch` | Ошибка таблиц исчезла | `gameResReqBegin`, `ResVersion.txt`, затем `gameResReqError` |
| Оба файла | Ошибка таблиц отсутствует | Тот же запрос и сообщение об отсутствии соединения на 0% |
| Снова пусто после переустановки | Вернулась ошибка таблиц | Нет запроса версии |

Сверяй только маркеры текущего процесса. До установки проверь [изоляцию профиля](morphe-trust-lab.md#2-проверь-профиль-и-запусти). В отдельном Bash задай переменной `ANDROID_SERIAL` серийный номер этого эмулятора, а `LAB_AVD` — его точное имя из настроек. Укажи тот же порт ADB, который использовал при старте. Для каждого опыта запусти штатную Activity, дождись окончания ролика и выполни весь блок. Если хотя бы одна проверка завершается с ошибкой, дальше не продолжай.

```bash
(
    set -euo pipefail
    [[ ${ANDROID_SERIAL:?Choose an isolated emulator} =~ ^emulator-[0-9]+$ ]]
    device=(adb -s "$ANDROID_SERIAL")
    name=$("${device[@]}" emu avd name | tr -d '\r')
    [[ ${name%%$'\n'*} == "${LAB_AVD:?Name the empty lab profile}" ]]
    reverse=$("${device[@]}" reverse --list | tr -d '\r')
    [[ -z $reverse ]]
    "${device[@]}" shell dumpsys connectivity | grep -F 'Active default network: none'
    for family in -4 -6; do
        routes=$("${device[@]}" shell ip "$family" route show table all | tr -d '\r')
        while read -r route; do
            [[ -z $route || $route =~ (^|[[:space:]])dev[[:space:]](lo|dummy0)([[:space:]]|$) ]]
        done <<< "$routes"
    done
    pid=$("${device[@]}" shell pidof local.pwrd.pwm | tr -d '\r')
    [[ "$pid" =~ ^[0-9]+$ ]]
    "${device[@]}" logcat -d --pid="$pid" -v tag |
        grep -Eo 'No Table Assetbundle|gameResReq(Begin|Error)|ResVersion\.txt|Cannot connect to destination host' |
        sort | uniq -c
)
```

Отдельно на испытуемых копиях отслеживали открытия файлов штатной утилитой Android `toybox inotifyd`. До запуска контрольное чтение восьми байтов дало события открытия и закрытия, событие доступа не пришло. В отдельном 40-секундном интервале старта с двумя файлами получили четыре открытия `main` и пятнадцать открытий `patch`. Событие не указывает процесс и объём прочитанных данных. Отсутствие такого события доступа не доказывает, что чтения не было.

Последовательность запусков подтверждает зависимость загрузки стартовых таблиц от `patch` при новом имени пакета. Для `main` нужно увидеть применение ресурса, который встречается только в этом архиве. Сетевое обновление CDN и вход в игровой мир остаются отдельными проверками. После пятого запуска удалили тестовый пакет и проверили отсутствие обеих копий OBB. Исходные файлы остались на месте.

## 9. Заверши занятие

Если ставил учебную копию, удали только `local.pwrd.pwm` из одноразового профиля и сверь отсутствие её каталога OBB. Останови тестовый эмулятор. В сеансе сборки выполни `cd "$src"`, сохрани собственный Kotlin вне временного каталога и сверь абсолютный путь `work` с записью из §1. Удали только временный каталог этого опыта вместе с одноразовым ключом. Исходный XAPK остаётся без изменений.
