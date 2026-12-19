# Собственный патч Morphe за три правки

[Практикум живых форм Android](morphe-live-forms.md) показывает ввод реальных данных и проверку ответов локального API в самостоятельном приложении.

[Глава 5. Layout, резервирование ошибок, HTTPS и загрузка CDN](morphe-centered.md)

[К задаче #278](https://github.com/CPiracy/PWMobile/issues/278) · [Сводка и ограничения](morphe-learning-plan.md) · [Глава 2. Global 252](morphe-global-252.md)

Пройдём путь от пустого файла Kotlin до четырёх окон на Android. В начале значок открывает инструкцию. В конце он открывает выбор сервера. Проверим, что между ними изменилось, на собственном пакете `lab.pwm.dialog`. Игровые файлы и данные аккаунта не нужны. В приложении нет разрешений на сеть и полей для ввода секретов.

На занятии набирай каждый фрагмент Kotlin сам. До запуска следующего шага покажи преподавателю последние строки проверки и ответь на вопрос к шагу. При ошибке сначала найди первую отличающуюся строку. Не продолжай с неясным результатом.

## Подготовка. Получи контрольный APK

В Linux или Pengwin подготовь [JDK, SDK и Morphe Desktop по инструкции](morphe-learning-plan.md#подготовка). Нужны также Bash, Git, Python 3 и OpenSSL. Присвой `MORPHE_DESKTOP` абсолютный путь к проверенному файлу `desktop.jar`. Команды выполняй в одной отдельной сессии Bash, начиная из корня PWMobile. Для подготовки включи остановку при ошибке. Проверки отдельных шагов выполняй в дочерней оболочке. Тогда после ошибки можно исправить файл и повторить только этот шаг. Запиши показанный путь `lab`, чтобы сохранить работу между занятиями. При первом запуске понадобятся шаблон и зависимости из сети. С локальным клоном шаблона и прогретым кешем можно указать абсолютные пути `MORPHE_TEMPLATE` и `GRADLE_BIN` для автономной сборки.

```bash
set -eu
repo=$PWD/experiments/morphe
tools=$ANDROID_HOME/build-tools/36.0.0
lab=$(mktemp -d)
echo "$lab"
bash "$repo/build.sh" "$lab/reference"
grep 'Applying 0 patches' "$lab/reference/newer.log"
base=$lab/reference/baseline.apk
"$tools/aapt2" dump badging "$base" | grep -E '^package:|^application-label:|^launchable-activity:'
```

Первая сборка готовит контрольную версию `baseline.apk`, эталон `dialog.apk` и журнал отрицательной проверки. Для практики возьми только `baseline.apk`. Его имя — `Offline practice`, стартовый класс — `lab.pwm.dialog.Intro`. Проверь, что эталонную сборку Morphe не применяет к учебной версии 1.1. В `newer.log` должны быть две строки `Skipping` с указанием несовместимости и строка `Applying 0 patches`. Desktop 2.7.0 даже в этом случае завершился с кодом 0 и записал файл. Поэтому отсутствие ошибки процесса не доказывает применение патча.

Теперь подготовь отдельный экземпляр [официального шаблона](https://github.com/MorpheApp/morphe-patches-template/tree/14c57f5ed8013ca20bc8e39b0b5fd558a859331e). Вынеси примеры за пределы исходников. Запомни путь к файлу ученика в переменной `file`.

```bash
git clone --quiet --no-local "${MORPHE_TEMPLATE:-https://github.com/MorpheApp/morphe-patches-template.git}" "$lab/student"
cd "$lab/student"
git switch --quiet --detach 14c57f5ed8013ca20bc8e39b0b5fd558a859331e
pkg=patches/src/main/kotlin/app/template/patches
mv "$pkg/example" "$lab/example"
mkdir "$pkg/lab"
file=$pkg/lab/Practice.kt
```

Определи один раз функцию проверки. Каждое имя шага должно быть новым. Каталог шага хранит исходник, MPP, журнал, неподписанный APK и отчёт Android. Входом всегда служит один исходный APK. После подготовки выполни `set +e` один раз во внешней оболочке. Внутри скобок останется `set -eu`. Запускай каждый блок отдельно и переходи к следующему только после проверки результата. При ошибке Gradle прочитай вывод сборки. Если ошибка возникла позже, посмотри `apply.log` в каталоге шага. Исправь файл и дай повтору новое имя. Например, замени `one` на `one_retry` в вызове `test_step`, путях проверки и отката.

```bash
set +e
test_step() (
    set -eu
    step=$lab/$1
    mkdir "$step"
    if [[ -n ${GRADLE_BIN:-} ]]; then
        "$GRADLE_BIN" --offline clean buildAndroid --no-build-cache
    else
        bash gradlew clean buildAndroid --no-build-cache
    fi
    cp "$pkg/lab/"*.kt "$step"
    cp patches/build/libs/patches-1.0.0.mpp "$step/student.mpp"
    cd "$step"
    java -jar "$MORPHE_DESKTOP" patch --unsigned -p student.mpp -o result.apk "$base" >apply.log 2>&1
    grep -F 'Applied: Practice' apply.log
    "$tools/aapt2" dump badging result.apk >report.txt
    grep -E '^application-label(-ru)?:|^launchable-activity:' report.txt
)
```

## 1. Задаём отдельный идентификатор

Открой `$file` в редакторе и набери текст целиком. Эта версия работает только с нашим учебным APK.

```kotlin
package app.template.patches.lab

import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.resourceFile
import app.morphe.patcher.patch.resourceXml

val practice = patch(
    name = "Practice",
    description = "Give the offline application a separate ID and icon.",
) {
    compatibleWith(
        Compatibility(
            name = "Offline practice",
            packageName = "lab.pwm.dialog",
            apkFileType = ApkFileType.APK,
            targets = listOf(AppTarget(version = "1.0")),
        )
    )
    execute {
        resourceXml("AndroidManifest.xml").use { xml ->
            check(xml.root.attribute("package") == "lab.pwm.dialog")
            val result = "lab.pwm.practice"
            xml.elements("instrumentation").single().setAttribute("android:targetPackage", result)
            xml.root.setAttribute("package", result)
        }
    }
}
```

- `package` в начале файла задаёт пространство имён Kotlin. `ApkFileType`, `AppTarget` и `Compatibility` задают фильтр применимости. `patch` создаёт патч. `resourceXml` открывает XML. `resourceFile` понадобится на втором шаге.
- `val practice` позволяет Morphe найти объявление. `name` появится в журнале. `description` описывает цель.
- `compatibleWith` принимает описание приложения. `name` — понятное название. `packageName` — точный входной идентификатор. `apkFileType` и `targets` уточняют формат файла и версию.
- Тело `execute` выполняется при применении. `use` закрывает XML, `check` требует исходный пакет. `result` содержит будущий Android applicationId.
- `single()` проверяет, что в нашем приложении ровно один тестовый компонент. Записываем его цель, затем идентификатор приложения. Java-классы сохраняют полные имена.

```bash
(
    set -eu
    test_step one
    grep -F "package: name='lab.pwm.practice'" "$lab/one/report.txt"
    grep -Fx "application-label:'Offline practice'" "$lab/one/report.txt"
    grep -Fx "application-label-ru:'Учебный режим'" "$lab/one/report.txt"
    grep -F "launchable-activity: name='lab.pwm.dialog.Intro'" "$lab/one/report.txt"
)
```

Вопрос. Почему имя класса по-прежнему начинается с `lab.pwm.dialog`? Декларации классов не менялись. В [манифесте](../experiments/morphe/dialog/AndroidManifest.xml) они указаны полностью. На этом шаге новый идентификатор есть, новой иконки ещё нет. Обе локализованные подписи остались прежними. Если результат другой, вернись к `$base`, исходник приложения не менялся.

## 2. Добавляем собственную векторную иконку

Сразу за строкой `execute {` вставь следующий фрагмент.

```kotlin
        val icon = resourceFile("res/drawable/pwm_lab_icon.xml", false)
        check(!icon.exists())
        icon.parentFile.mkdirs()
        icon.writeText(
            """
            <vector xmlns:android="http://schemas.android.com/apk/res/android"
                android:width="108dp" android:height="108dp"
                android:viewportWidth="108" android:viewportHeight="108">
                <path android:fillColor="#143151" android:pathData="M0,0h108v108h-108z"/>
                <path android:fillColor="#61E7CD" android:pathData="M54,19L88,78H20Z"/>
                <path android:fillColor="#143151" android:pathData="M54,39L71,68H37Z"/>
            </vector>
            """.trimIndent()
        )
```

- `resourceFile` получает путь для нового файла. Второй аргумент отключает распаковку существующего файла. `check` проверяет, что в рабочем каталоге нет файла с таким именем. Итоговый тест отдельно проверит отсутствие пути во входном APK.
- `mkdirs` создаёт каталог, `writeText` записывает XML, `trimIndent` убирает отступы Kotlin.
- Ширина и высота задают размер значка. `viewportWidth` и `viewportHeight` задают сетку. Три контура рисуют тёмную подложку, бирюзовый треугольник и тёмную середину.

В уже существующем блоке `resourceXml`, сразу за `xml ->`, вставь две строки.

```kotlin
            val app = xml.elements("application").single()
            app.setAttribute("android:icon", "@drawable/pwm_lab_icon")
```

Первая строка ищет единственный элемент приложения. Вторая указывает ссылку на новый рисунок. Ссылку `android:label` и ресурсы переводов не трогай.

```bash
(
    set -eu
    test_step two
    grep -Fx "application-icon-160:'res/drawable/pwm_lab_icon.xml'" "$lab/two/report.txt"
    grep -F "launchable-activity: name='lab.pwm.dialog.Intro'" "$lab/two/report.txt"
)
```

Вопрос. Можно ли по новой картинке понять, что формы уже откроются? Нет. Запуск всё ещё ведёт в `Intro`. Для отрицательной проверки запусти финальный тест на текущем APK. Здесь ожидается строго определённый отказ.

```bash
(
    set -eu
    if python3 "$repo/check.py" "$tools/aapt2" "$base" "$lab/two/result.apk" lab.pwm.practice 2>"$lab/two/error.txt"; then
        echo "Unexpected acceptance"
        exit 1
    fi
    grep -F 'ValueError: Unexpected practice launcher' "$lab/two/error.txt"
)
```

Откат — `cp "$lab/one/Practice.kt" "$file"`. Для продолжения оставь вариант второго шага.

## 3. Открываем готовые упражнения

После последней скобки добавь второе объявление в том же файле.

```kotlin
val openDialogs = patch(
    name = "Open offline dialogs",
    description = "Open the four offline lessons.",
) {
    compatibleWith(
        Compatibility(
            name = "Offline practice",
            packageName = "lab.pwm.dialog",
            apkFileType = ApkFileType.APK,
            targets = listOf(AppTarget(version = "1.0")),
        )
    )
    execute {
        resourceXml("AndroidManifest.xml").use { xml ->
            check(xml.root.attribute("package") in setOf("lab.pwm.dialog", "lab.pwm.practice"))
            val launcher = xml.elements("activity").single()
            check(launcher.attribute("android:name") in setOf(".Intro", "lab.pwm.dialog.Intro"))
            launcher.setAttribute("android:name", "lab.pwm.dialog.Lab")
        }
    }
}
```

Фильтр повторяется, потому что Morphe выбирает каждый патч по отдельности. Проверка внутри XML принимает только исходный или уже переименованный учебный пакет. Порядок применения двух патчей не важен. `single()` требует единственную Activity. Проверяем краткую и полную запись имени `Intro`. Только после этого меняем имя на класс `Lab`, уже входящий в наше приложение. Его окна написаны на Java, патч только выбирает первую Activity.

```bash
(
    set -eu
    test_step three
    grep -F 'Applied: Open offline dialogs' "$lab/three/apply.log"
    python3 "$repo/check.py" "$tools/aapt2" "$base" "$lab/three/result.apk" lab.pwm.practice
)
```

Вопрос. Изменился ли `classes.dex`? Должны появиться две записи `Applied`, стартовый класс `lab.pwm.dialog.Lab` и итог `unchanged labels, icon and payload OK`. [Проверка](../experiments/morphe/check.py) сравнивает содержимое всех файлов APK, кроме записей подписи. Допускает изменения только манифеста, таблицы ресурсов и нового значка. Отрицательная проверка уже выполнена на предыдущем шаге. Для отката восстанови `cp "$lab/two/Practice.kt" "$file"`.

## 4. Подписываем результат ученика

Здесь понадобится одноразовый ключ учебного APK. Выравнивание файла выполняется до подписи. Временный пароль существует только в дочерней оболочке. Храни `test.p12` исключительно в локальном временном каталоге до конца занятия.

```bash
(
    set -eu
    cd "$lab/three"
    if "$tools/apksigner" verify result.apk >unsigned.log 2>&1; then
        echo "Unexpected signature on result.apk"
        exit 1
    fi
    grep -F 'DOES NOT VERIFY' unsigned.log
    "$tools/zipalign" -P 16 4 result.apk aligned.apk
    LAB_PASSWORD=$(openssl rand -hex 18)
    export LAB_PASSWORD
    keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
        -alias lab -dname CN=OfflineLab -validity 1
    "$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out dialog.apk aligned.apk
    "$tools/apksigner" verify dialog.apk
    "$tools/zipalign" -c -P 16 4 dialog.apk
    python3 "$repo/check.py" "$tools/aapt2" "$base" dialog.apk lab.pwm.practice
)
```

Ожидаем повторное `unchanged labels, icon and payload OK`. Команда `apksigner verify` должна успешно завершиться на `dialog.apk` и отказать на неподписанном `result.apk`. При ошибке остановись до установки и повтори шаг на новой копии.

## 5. Проверяем четыре окна на Android

Выбери [отдельный одноразовый эмулятор](morphe-dialog-lab.md#сборка-и-контрольный-прогон-android) без сети и без сторонних пакетов. Задай его серийный номер в `SERIAL`. Если сборка и эмулятор работают в одной ОС, переходи к проверке имени AVD.

### Сборка в Pengwin, эмулятор на Windows

Оставь текущий сеанс Bash и переменные `base`, `lab`, `ANDROID_HOME` с путями Linux. В отдельном окне Windows запусти одноразовый AVD и его собственный ADB-сервер. Задай ниже реальный путь к Windows ADB и порт этого сервера. Для занятия использовали `5193`. Вариант ниже обрабатывает команды урока с `-s` и одним файлом без флагов `install` или `push`. Ключ остаётся в Pengwin.

```bash
win_adb='/mnt/c/Users/имя/AppData/Local/Android/Sdk/platform-tools/adb.exe'
lab_port=5193
test -x "$win_adb"
adb() {
    local -a args=("$@")
    [[ ${1:-} == -s && ${2:-} == "$SERIAL" && $SERIAL =~ ^emulator-[0-9]+$ ]] || return 2
    case "${3:-}" in
        install|push)
            [[ -f ${4:-} && $4 == /* ]] || return 2
            args[3]=$(wslpath -w "$4") || return 2
            ;;
    esac
    "$win_adb" -P "$lab_port" "${args[@]}" </dev/null
}
```

В проверенном сеансе Pengwin с Windows ADB 37.0.3 оба APK установились из каталога Linux. Ученическая сборка прошла 887 проверок диалогов и все девять проверок учебных OBB. После удаления `lab.pwm.practice` исходное приложение не прошло проверку запуска изменённой Activity, как и ожидалось.

Команда `wslpath -w` меняет только путь локального файла для Windows. Адрес в Android и пути для Linux `aapt2` и `apksigner` остаются прежними. Используй функцию до конца проверки OBB. Затем выполни `unset -f adb` или закрой учебный Bash.

### Проверка профиля и установка

```bash
adb -s "$SERIAL" emu avd name
adb -s "$SERIAL" shell pm list packages -3
```

Продолжай только после сверки профиля, пустого списка сторонних пакетов и [отсутствия внешних маршрутов](morphe-trust-lab.md#2-проверь-профиль-и-запусти).

```bash
adb -s "$SERIAL" install "$base"
practice_apk="$lab/three/dialog.apk"
adb -s "$SERIAL" install "$practice_apk"
adb -s "$SERIAL" shell am instrument -w lab.pwm.practice/lab.pwm.dialog.Exercise
```

Сверь результат с [практикумом по диалогам](morphe-dialog-lab.md). Убедись, что в меню два одинаковых названия. Открой значок с бирюзовым треугольником. Пройди выбор адреса, доверие, вход, код. Повтори на другом языке через меню сценариев. Откажись при замене отпечатка и открой тот же адрес повторно. Старый отпечаток должен сохраниться.

До отката проверь [пути двух учебных OBB](morphe-dialog-lab.md#проверь-путь-и-содержимое-двух-учебных-obb). Оставь значение `practice_apk` из блока установки. Оно будет использовано повторно. Проверь, что приложение отклоняет подмену каждой метки по отдельности и принимает восстановленную пару. Исходные OBB из XAPK оставь в стороне.

Откат — `adb -s "$SERIAL" uninstall lab.pwm.practice`. Для оставшегося приложения запусти `adb -s "$SERIAL" shell am instrument -w lab.pwm.dialog/.Exercise`. Ожидается `The launcher must resolve to the patched dialog activity`. Инструкция должна снова открываться с иконки. Удали учебное приложение командой `adb -s "$SERIAL" uninstall lab.pwm.dialog`, проверь пустой список и останови одноразовый AVD. После занятия удали только созданные тобой временные файлы с тестовым ключом. Ученический Kotlin можно сохранить отдельно.

Продолжение — [реальное HTTPS-соединение внутри другого учебного APK](morphe-trust-lab.md). Работа окон и доверие TLS проверяются отдельно. Демонстрация не меняет механизм входа в Global.

## 6. Сверяем результат с чистой сборкой

Повтори этапы из конкретного снимка проекта. Следующие команды выполняй из корня PWMobile с настроенным окружением из раздела подготовки. Переменная `GLOBAL_APK` при необходимости указывает на твою локальную копию исходного APK версии 1.799.0 (252). За пределами своего стенда эту копию и результаты сборки не размещай.

```bash
set -euo pipefail
out=$(mktemp -d)
mkdir "$out/src"
git archive 224dccb5:experiments/morphe | tar -xf - -C "$out/src"
(
    cd "$out/src"
    python3 -B -m unittest -v test_check
    (cd model && python3 -B -m unittest -v)
    bash build.sh "$out/reference" ${GLOBAL_APK:+"$GLOBAL_APK"}
    bash trust/build.sh "$out/transport"
)
```

Ранний прогон `deee890a` 17 декабря 2026 года прошёл четыре проверки файлов и 13 сценариев модели. Эталонный и ученический APK на Android 14 каждый прошли 887 проверок. Изменение идентификатора на `local.pwrd.pwm` применялось отдельно к локальной копии Global. В ней остались прежними 95 строк названий, исходная Activity, код и файлы заставки. Среди новых ресурсов появился только `res/drawable/pwm_lab_icon.xml`. Ограничение параллельной установки из-за имени стороннего провайдера описано [в отчёте](morphe-learning-plan.md#global-на-отдельном-android-14-avd). Четыре диалога в Global не добавлялись.

В `deee890a` была проверка 29 локальных обменов TLS. Проверка учебных OBB там ещё отсутствовала. Для повторения команд выше выбран `224dccb5`, где уже есть этот режим, две локализации и [практикум доверия](morphe-trust-lab.md). Сборка APK сама по себе не запускает тест на Android.

## 7. Проверяем имена провайдеров на этапе сборки своего приложения

У разных APK могут быть разные имена пакетов, но одинаковое имя провайдера данных. Android откажет при попытке установить обе программы. В собственном Android-проекте привязывай имена к итоговому идентификатору установки. Покажем это на минимальном примере с двумя вариантами. Здесь нужен Gradle 9.9.4 и Android Gradle Plugin 9.5.3. Используй отдельный чистый каталог. Для первого прогона Gradle может потребоваться сеть. К Android-устройству этот опыт не обращается.

В `settings.gradle` укажи источники плагинов и зависимостей.

```groovy
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = 'Practice'
```

В `build.gradle` задай один пакет и суффикс для отладочного варианта. `namespace` остаётся общим. Итоговый `applicationId` получает суффикс только при отладке.

```groovy
plugins {
    id 'com.android.application' version '9.5.3'
}
android {
    namespace 'lab.pwm.dialog'
    compileSdk 37
    defaultConfig {
        applicationId 'lab.pwm.dialog'
        minSdk 26
    }
    buildTypes {
        debug {
            applicationIdSuffix '.preview'
        }
    }
}
```

Создай `src/main/AndroidManifest.xml`. Объявление разрешения и обращение к нему должны совпадать. Поставщика не экспортируем. `Files` обозначает воображаемый локальный компонент. Для задачи слияния манифеста его реализация не требуется. APK из этого фрагмента не собираем.

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <permission android:name="${applicationId}.LOCAL_ONLY" android:protectionLevel="signature"/>
    <uses-permission android:name="${applicationId}.LOCAL_ONLY"/>
    <application>
        <provider android:name="lab.pwm.dialog.Files"
            android:authorities="${applicationId}.files" android:exported="false"/>
    </application>
</manifest>
```

Укажи путь к установленному Gradle в `GRADLE_BIN`. Выполни обе задачи и сравни имена.

```bash
"$GRADLE_BIN" processDebugMainManifest processReleaseMainManifest
find build/intermediates/merged_manifest -name AndroidManifest.xml -print \
    -exec grep -E 'authorities|LOCAL_ONLY' {} \;
```

В контрольном запуске release получил `lab.pwm.dialog.files`, debug — `lab.pwm.dialog.preview.files`. Расширение `.LOCAL_ONLY` записано дважды для каждого пакета, с тем же различием в префиксе. Для отрицательного примера укажи одинаковую фиксированную строку `lab.pwm.dialog.files` вместо значения `android:authorities`. Повтори слияние. Оба варианта получат одно имя, хотя Gradle завершится успешно. Верни шаблон и проверь, что имена снова различаются.

В готовом APK подстановка уже выполнена. Для стороннего провайдера с внешним именем это упражнение не решает конфликт. См. [результат отдельной проверки Global](morphe-learning-plan.md#global-на-отдельном-android-14-avd).
