# Глава 2. Свой патч для локальной копии Global 252

[Глава 3. Ролик, HTTPS-вход и локальный CDN](morphe-https-entry.md) — целевой порядок запуска. Сборка главы 2 с одной операцией служит только для контроля упаковки и сохраняет исходный адрес CDN. Для проверки входа используй обе операции и изолированный эмулятор.

[Первая глава](morphe-course.md) · [Эталон Kotlin](../experiments/morphe/LabIdentity.kt) · [Задача #278](https://github.com/CPiracy/PWMobile/issues/278)

После занятия у тебя будет собственный MPP с одной операцией `Lab identity`. На выходе ожидаем `local.pwrd.pwm`, новый значок и прежнее имя Perfect World во всех локалях исходной сборки. Стартовая Activity, заставка и код клиента сохраняются. Включаем стартовые ресурсы в APK и ставим его рядом с оригиналом. В §3 будет свой файл `identity.mpp` только с этой операцией. У эталонной сборки из первого урока есть одноимённый файл, в который входит ещё и `OpenDialogs`. Для этого занятия используй файл из §3.

| В первой главе | Здесь |
| --- | --- |
| Учебный APK 1.0 | Копия APK 1.799.0 с кодом версии 252 из локального XAPK |
| `lab.pwm.dialog` → `lab.pwm.practice` | `com.pwrd.pwm` → `local.pwrd.pwm` |
| Ссылка тестовой instrumentation следует за пакетом | Уточняем только ссылки манифеста, привязанные к собственному идентификатору |
| `OpenDialogs` открывает наши формы | В MPP входит только `LabIdentity.kt`. Штатная точка входа остаётся прежней |
| Нет внешних файлов | Только содержимое `patch.obb` в `assets/`. Внешние OBB для копии не нужны |

## Короткий путь с готовым MPP

Подготовь окружение из §1. Если у тебя уже есть проверенный MPP с одной операцией, выполни из корня проекта в Bash

```bash
bash experiments/morphe/single.sh "$archive" /путь/PWM-Single.mpp "$PWD/local.pwrd.pwm.apk"
```

[Сценарий](../experiments/morphe/single.sh) проверит входные файлы, вызовет Morphe, перенесёт ресурсы и подпишет APK. Укажи свободный путь. Для каждого запуска создаётся новый учебный ключ. Обновить прежнюю тестовую установку поверх неё с другим ключом нельзя. Для проверки используй отдельный эмулятор. Сохрани данные до удаления любой тестовой копии. Оригинал удалять не нужно.

## 1. Отдели исходник от результата

Подготовь [инструменты из первого урока](morphe-learning-plan.md#подготовка), Bash, unzip, Python 3 и OpenSSL. Проверь место на диске для рабочей копии. Для временных файлов и результата оставь порядка 12 ГБ помимо XAPK. Укажи абсолютные пути в `ANDROID_HOME`, `MORPHE_DESKTOP` и переменной `archive`. Для повторения без сети укажи также `MORPHE_TEMPLATE` с локальным клоном шаблона, `GRADLE_BIN` с Gradle 9.9.4 и подготовленный кеш Gradle. Все команды выполняй в одной отдельной сессии Bash из корня PWMobile. При ошибке сеанс с `set -e` завершается. Запиши показанный путь `work`.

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
| `fragment 58 72` | Отбери только собственные `authorities` с точкой после старого полного идентификатора. У FacebookContentProvider есть отдельный адрес с фиксированным значением. Только для этого адреса запиши `$result.FacebookContentProvider`. Класс поставщика остаётся прежним. Последним запиши пакет в корне и закрой блоки | `verify_prefix 72` |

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
unzip -p "$archive" Android/obb/com.pwrd.pwm/patch.252.com.pwrd.pwm.obb > patch.obb
echo '00397495a68e94a9391c24dcaba49b3043d8ee743da8819595a93cc8725aa26f  patch.obb' | sha256sum -c -
python3 -B "$src/assemble.py" unsigned.apk patch.obb merged.apk
"$tools/zipalign" -P 16 4 merged.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=OfflineLab -validity 3650
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out local.apk aligned.apk
unset LAB_PASSWORD
"$tools/apksigner" verify local.apk > verify.log 2>&1
"$tools/zipalign" -c -P 16 4 local.apk
python3 -B "$src/check.py" "$tools/aapt2" global.apk local.apk local.pwrd.pwm patch.obb
if python3 -B "$src/check.py" "$tools/aapt2" global.apk local.apk lab.pwm.practice patch.obb 2>negative.log; then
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

Ожидай пустой вывод `diff`, затем восемь ссылок на один `res/drawable/pwm_lab_icon.xml` и 17 изменённых строк. Считать строки полезно для разбора, точный состав изменений уже проверил `check.py`. Из 810 строк манифеста отличаются пакет, значок, две записи одного разрешения AndroidX и 13 адресов поставщиков, включая фиксированный адрес FacebookContentProvider. Проверка также сравнивает содержимое файлов внутри APK по SHA-256. К исходным файлам добавляются вектор значка и 32 881 файл из `patch.obb`. В исходной полезной нагрузке меняются только манифест и таблица ресурсов. В частности, оригинальные изображения, DEX и файлы ролика не заменяются. Поведение запуска требует отдельной проверки.

## 6. Проверь состав APK

Открой [assemble.py](../experiments/morphe/assemble.py). Найди три решения.

1. `entries` отвергает повторы и выход из каталога. Сравнение ключей двух архивов останавливает сборку при совпадении путей.
2. Убираем корневой `unity_obb_guid`. Для остальных записей требуем путь `assets/` и наличие `assets/ResData/common/table.data`. Файл OBB внутрь APK целиком не вкладываем. Так же устроены стартовые данные [AppGallery](cdn-resources.md#apk-google-play-со-встроенным-patchobb).
3. Записываем содержимое потоками с исходным методом сжатия. Сначала завершаем ZIP, затем выравниваем и подписываем. Изменение архива после подписи испортит её.

```bash
python3 - local.apk <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as apk:
    paths = set(apk.namelist())
    assert len(paths) == len(apk.namelist())
    assert "assets/ResData/common/table.data" in paths
    assert "unity_obb_guid" not in paths
    assert not any(name.lower().endswith(".obb") for name in paths)
    print(sum(not name.startswith("META-INF/") for name in paths))
PY
```

Контроль — 34 183 записи. Объясни, откуда взялись 32 881 новая запись ресурсов и одна новая иконка. Отдельно проверь, что `main.obb` нигде не передавался программе сборки. Его содержимое относится к дополнительным данным CDN.

## 7. Установи рядом с оригиналом

Работай только на одноразовом AVD с поддержкой arm64-v8a. На время проверки обоих порядков установки выдели раздел данных с запасом, например 16 ГБ. Выбери серийный номер из `adb devices`, проверь имя AVD. Используй ADB той системы, где запущен эмулятор. Для Windows перенеси готовый APK на локальный диск и в PowerShell используй `& $adb -s $serial` вместо `"${device[@]}"`. Команды ниже рассчитаны на Bash.

```bash
adb devices
device=(adb -s "${SERIAL:?Set the disposable emulator serial}")
"${device[@]}" emu avd name
"${device[@]}" shell pm list packages -U | grep -F pwrd || true
"${device[@]}" shell df -h /data
```

На чистом AVD сначала поставь одну копию. Проверь, что до запуска нет оригинала и внешних OBB. Пустая папка, которую создаёт Android, допустима.

```bash
"${device[@]}" install --streaming local.apk
"${device[@]}" shell pm list packages -U | grep -F pwrd
"${device[@]}" shell find /sdcard/Android/obb -type f -name "'*.obb'"
"${device[@]}" shell am start -n local.pwrd.pwm/com.wanmei.pwim.UnityPlayerActivity
```

Пропусти ролик, когда он появится. Без сети ожидай попытку получить `ResVersion.txt`. С сетью проверь диалог размера обновления и завершение загрузки. Никаких данных аккаунта вводить не нужно.

На том же тестовом AVD установи исходный `global.apk`. Только оригиналу для обычного запуска понадобятся его собственные файлы. Следующий блок нужен исключительно для контрольного прогона оригинала на пустом тестовом устройстве. Никогда не перезаписывай файлы действующей установки.

```bash
"${device[@]}" install --streaming global.apk
stock=/sdcard/Android/obb/com.pwrd.pwm
"${device[@]}" shell mkdir -p "$stock"
for part in patch main; do
    name="$part.252.com.pwrd.pwm.obb"
    "${device[@]}" shell test ! -e "$stock/$name"
    unzip -p "$archive" "Android/obb/com.pwrd.pwm/$name" > "$name"
    "${device[@]}" push "$name" "$stock/$name"
done
"${device[@]}" shell pm list packages -U | grep -F pwrd
"${device[@]}" shell "sha256sum $stock/*.obb" > before.txt
```

Открой обе иконки по очереди. Сравни адреса пакетов через `adb -s "$SERIAL" shell dumpsys window` по строке `mCurrentFocus`. Дождись закрытия системного диалога уведомлений перед сравнением. Затем проверь откат и обратный порядок. Команда удаления ниже стирает данные только тестовой копии.

```bash
"${device[@]}" uninstall local.pwrd.pwm
"${device[@]}" shell pm path com.pwrd.pwm
"${device[@]}" shell "sha256sum $stock/*.obb" > after.txt
diff -u before.txt after.txt
"${device[@]}" install --streaming local.apk
"${device[@]}" shell pm list packages -U | grep -F pwrd
"${device[@]}" shell "sha256sum $stock/*.obb" > again.txt
diff -u before.txt again.txt
```

Ожидай разные UID, одинаковые названия и разные иконки. Оба сравнения пустые. Запусти оба приложения повторно. При `INSTALL_FAILED_CONFLICTING_PROVIDER` сверь §2 и используемый MPP. При `INSTALL_FAILED_INSUFFICIENT_STORAGE` проверь `df -h /data` после перезагрузки AVD. Не удаляй оригинал на личном устройстве.

## 8. Сравни холодные запуски на одноразовом эмуляторе

17 декабря 2026 года, Global 1.799.0 (252), Android 14 x86_64 с arm64-v8a, AVD `PwmSingle278`, `emulator-5786`.

| Проверка | Результат |
| --- | --- |
| Только копия, без OBB и сети | Ролик, экран обновления и запрос версии. Ошибка отсутствия таблиц не появилась |
| Оригинал установлен вторым | Оба пакета установились. Android назначил UID 10192 копии и 10193 оригиналу |
| Удаление копии | UID оригинала и контрольная сумма списка SHA-256 трёх файлов его внешних данных сохранились |
| Копия установлена второй | При 1,3 ГБ свободного места получили отказ. После перезагрузки освободилось место до 4,9 ГБ. Тот же APK установился, SHA-256 обоих OBB оригинала совпали с исходными |
| Холодный запуск двух пакетов | После перезагрузки с GPU хоста изображение исказилось и AVD завис. На SwiftShader оба клиента отдельно прошли ролик и открыли экран обновления. Папка OBB копии пуста |
| Только копия, сеть включена | В профиле нет внешних OBB. Обновление 76 169 КБ дошло до 100 %. Все 72 файла в `ResData` совпали с `VersionData/Update.info` по размеру и MD5, всего 77 996 895 байт. Затем штатный WPSDK показал сетевую ошибку на экране входа |

Размер обновления зависит от ревизии CDN. Эти проверки охватывают установку и стартовые ресурсы. Авторизацию, публикацию через Facebook, игровой мир и дальнейшую загрузку ресурсов не проверяли. [Предыдущие опыты с внешними OBB](https://github.com/CPiracy/PWMobile/blob/0967c389419cd2a8b4b9aa8dfbbe59485fe9763a/research/morphe-global-252.md#8-сравни-холодные-запуски-на-одноразовом-эмуляторе) относятся к предыдущей схеме поставки.

## 9. Заверши занятие

Если ставил учебную копию, удали только `local.pwrd.pwm` из одноразового профиля и сверь отсутствие её каталога OBB. Останови тестовый эмулятор. В сеансе сборки выполни `cd "$src"`, сохрани собственный Kotlin вне временного каталога и сверь абсолютный путь `work` с записью из §1. Удали только временный каталог этого опыта вместе с одноразовым ключом. Исходный XAPK остаётся без изменений.
