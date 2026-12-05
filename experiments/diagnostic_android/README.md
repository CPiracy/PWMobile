# Диагностический APK PWMobile

Приложение `org.cpiracy.pwmobile.diagnostics` показывает версию Android, время запроса, HTTP-код и ответ локального API. Кнопка «Проверить API» отправляет `GET http://127.0.0.1:18061/bootstrap`. Запрос выполняется через loopback без прокси и перенаправлений. Для подключения и чтения задан тайм-аут 3 с. На экране помещаются первые 4096 байт ответа или подробности ошибки.

## Сборка

Из корня клона в Linux или WSL. Нужны Bash, JDK 17+ (проверено на 21), Android SDK Platform 34 и Build Tools 36.0.0. Укажите путь к SDK в `ANDROID_HOME`.

```sh
export ANDROID_HOME=/path/to/sdk
sdkmanager --sdk_root="$ANDROID_HOME" "platforms;android-34" "build-tools;36.0.0"
bash experiments/diagnostic_android/build.sh --output out/diagnostic-android
```

Скрипт проверяет выравнивание и подпись `pwmobile-diagnostics.apk`. Тестовый ключ `diagnostic-debug.p12` создаётся в каталоге сборки и нужен для установки последующих версий поверх этой сборки. APK рассчитан на Android 7.0 (API 24) и новее.

## Проверка

Запустите локальный API с пустой базой, временным ключом и без игрового порта. Понадобится Python 3.11+.

```sh
PWM_LAB_ACCESS_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(16))') \
  python3 -B experiments/local_world.py \
  --state out/diagnostic-android/world.sqlite3 --port 18061
```

На выделенном Android-устройстве пробросьте порт через ADB, который имеет доступ к тому же loopback. Укажите серийный номер устройства.

```sh
adb -s "$serial" reverse tcp:18061 tcp:18061
adb -s "$serial" install -r out/diagnostic-android/pwmobile-diagnostics.apk
adb -s "$serial" shell am start -n org.cpiracy.pwmobile.diagnostics/.MainActivity
```

Кнопка «Проверить API» должна показать `HTTP 200`, `api_version` со значением `1` и `world` со значением `lab`. Удалите выделенный проброс командой `adb -s "$serial" reverse --remove tcp:18061` и повторите запрос, чтобы увидеть ошибку подключения. После восстановления проброса снова ожидается `HTTP 200`.

Настольный тест HTTP-проба покрывает успешный ответ, отказ сервера, переадресацию и ограничение длины тела.

```sh
probe=experiments/diagnostic_android
javac -encoding UTF-8 -d out/diagnostic-android/test-classes \
  "$probe/src/org/cpiracy/pwmobile/diagnostics/LabProbe.java" "$probe/test/LabProbeTest.java"
java -cp out/diagnostic-android/test-classes org.cpiracy.pwmobile.diagnostics.LabProbeTest
```


## Результат на Android 14

| Проверка | Кадр |
| --- | --- |
| С пробросом, HTTP 200 и `world=lab` за 68 мс | ![Ответ API](screens/bootstrap-ok.png) |
| После снятия проброса, ошибка подключения за 55 мс | ![API недоступен](screens/bootstrap-unavailable.png) |
