# Две задачи Android и одна игра

[К уроку о входе](morphe-dialog-lab.md#5-два-устройства-и-одна-игра) · [Модель](../experiments/morphe/pair/Device.java) · [Проверки](../experiments/morphe/pair/Exercise.java)

**Когда A уступает игру B?** Только после допуска B в игру. Сам вход в аккаунт и запрос допуска сохраняют игру на A. Проверь это по кнопкам в двух задачах Android одного учебного APK.

У A и B разные экземпляры Activity и отдельные файлы настроек. Сохраняются только флаг входа и число входов. Третья запись хранит виртуальный день и условный срок для каждого устройства. На стенде срок равен трём дням. Активная игра и незавершённый запрос допуска живут в памяти процесса. В приложении нет разрешений, сети, паролей, кодов и токенов. Нажатия воспроизводят сигналы API локально.

## Практика

Используй новый одноразовый AVD Android 14 с параметром `-no-snapshot` и отдельным диском для перезагрузки. Перед началом и после перезагрузки [проверь профиль и отсутствие внешней сети](morphe-trust-lab.md#2-проверь-профиль-и-запусти). Не устанавливай другие приложения. Укажи серийный номер только этого AVD в `SERIAL`. Начни из корня PWMobile с [подготовленным SDK](morphe-learning-plan.md#подготовка).

```bash
run=$(mktemp -d)
bash experiments/morphe/pair/build.sh "$run/output"
adb -s "$SERIAL" install "$run/output/pair.apk"
exercise() {
    adb -s "$SERIAL" shell am instrument -w -e phase "$1" lab.pwm.pair/.Exercise
}
exercise prepare
adb -s "$SERIAL" shell am force-stop lab.pwm.pair
if adb -s "$SERIAL" shell pidof lab.pwm.pair; then echo "Process still running"; fi
```

Команда `pidof` должна вернуть пустой ответ и ненулевой статус. Затем выполни команды по одной. Перед перезагрузкой ещё раз сверь имя AVD. Перезагружай только одноразовый эмулятор.

```bash
exercise restart
adb -s "$SERIAL" emu avd name
adb -s "$SERIAL" shell settings get global boot_count
adb -s "$SERIAL" reboot
```

Дождись `sys.boot_completed=1`, повтори проверку сети и убедись, что счётчик загрузок увеличился. В профиле должен оставаться только учебный пакет. Не переустанавливай его.

```bash
adb -s "$SERIAL" shell getprop sys.boot_completed
adb -s "$SERIAL" shell settings get global boot_count
exercise reboot
adb -s "$SERIAL" uninstall lab.pwm.pair
```

## Результат на Android 14

| Этап | Контрольное наблюдение |
| --- | --- |
| `prepare` | 56 проверок. Вход B и запрос допуска сохраняют A в игре. После допуска B на A показана смена устройства. Пауза в два дня и ошибка сети сохраняют вход A. Повтор успешен без нового кода |
| `restart` | 14 проверок. После остановки процесса A и B сразу готовы, у обоих по одному входу. Игра и незавершённый запрос сброшены. B снова начинает игру |
| `reboot` | 32 проверок. Счётчик загрузок AVD вырос с 1 до 2. После перезагрузки оба входа сохранились. Игра начинается на A. Отзыв B и сетевая ошибка оставляют локальную отметку до ответа об отказе. После отказа B видит вход, A продолжает игру. Выход A очищает его отметку |

Для каждого этапа ожидай `INSTRUMENTATION_CODE: -1`. Для самостоятельного повторения установи чистый экземпляр на отдельном тестовом AVD и пройди те же действия вручную. В `act` найди различие между `play` и `accept`. В `reconnect` проверь, почему при отказе B запись A не меняется.

**Что проверять на сервере.** На игровом сервере ещё нужно проверить сроки и отзыв по устройствам, восстановление из базы после перезапуска сервера, потерю ответа при продлении, одновременное принятие двух запросов и защиту от повторного допуска. Здесь два локальных окна одного процесса, а двухдневная пауза задаётся виртуальными часами.

## Две независимые установки

Теперь у каждой установки собственный диск Android. Два эмулятора запускают один учебный пакет `lab.pwm.twins`. Общий [стенд](../experiments/morphe/twins/board.py) хранит в SQLite виртуальный день, игрока и две записи с метками A и B. [Клиент](../experiments/morphe/twins/Seat.java) сохраняет только флаг и счётчик. События кнопок идут пустыми POST через HTTPS на `127.0.0.1:19544`. Каждое устройство связывает этот адрес со случайным портом стенда на компьютере через собственный `adb reverse`. В APK входит только публичный сертификат опыта с областью доверия `127.0.0.1`. Ключ остаётся в одноразовом каталоге сборки.

### Подготовка

Понадобятся Python 3.11 или новее, [инструменты предыдущего урока](morphe-trust-lab.md#1-собери-одноразовый-стенд), Android Emulator и два новых пустых AVD Android 14. Назови их строго `PwmTwins278A` и `PwmTwins278B`. Используй разные каталоги данных, без снимков, сетевых маршрутов и учётных записей. Запускай из корня PWMobile. Оставь место для обоих дисков сверх резерва в 5 ГиБ. В проверенном окружении до старта было свободно 25 ГиБ.

```bash
python3 experiments/check_lab_space.py --path prototype
python3 -B -m unittest discover -s experiments/morphe/twins
run=$(mktemp -d)
bash experiments/morphe/twins/build.sh "$run/output"
```

Если все инструменты на Linux, запусти оба AVD в этом же Bash.

```bash
export ANDROID_ADB_SERVER_PORT=5187
adb -P 5187 start-server
emulator -avd PwmTwins278A -port 5748 -no-window -no-snapshot -no-audio -feature -Wifi -qemu -nic none &
emulator -avd PwmTwins278B -port 5750 -no-window -no-snapshot -no-audio -feature -Wifi -qemu -nic none &
```

Для разделённого стенда выполни в Pengwin команды только до сборки APK включительно. Передай путь к каталогу через `wslpath -w "$run/output"`. В PowerShell на Windows из корня PWMobile задай `$runDir` равным полученному пути, а `$env:ANDROID_HOME` — каталогу Windows SDK. Проверь существование обоих учебных AVD. Запусти только эту ветку вместо Linux-команд запуска.

```powershell
$runDir = Read-Host 'Путь из wslpath'
$adb = Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'
$emulator = Join-Path $env:ANDROID_HOME 'emulator\emulator.exe'
$env:ANDROID_ADB_SERVER_PORT = '5187'
if (!(Test-Path -LiteralPath $runDir -PathType Container)) { throw 'Проверь каталог сборки' }
$profiles = & $emulator -list-avds
if ($profiles -notcontains 'PwmTwins278A' -or $profiles -notcontains 'PwmTwins278B') { throw 'Проверь AVD' }
& $adb -P 5187 start-server
if ($LASTEXITCODE) { throw 'Ошибка ADB' }
foreach ($pair in @(@('PwmTwins278A',5748), @('PwmTwins278B',5750))) {
    $options = "-avd $($pair[0]) -port $($pair[1]) -no-window -no-snapshot -no-audio -feature -Wifi -qemu -nic none"
    Start-Process -FilePath $emulator -ArgumentList $options -WindowStyle Hidden
}
```

Дождись загрузки, сверь соответствие имён и портов и [проверь изоляцию](morphe-trust-lab.md#2-проверь-профиль-и-запусти) отдельно для обоих AVD. Для всех команд ADB используй порт 5187 и точный серийный номер. В PowerShell замени `adb` в командах ниже на `& $adb`. Для второго прогона собери заново в другой пустой каталог.

В Linux выполни

```bash
python3 -B experiments/morphe/twins/run.py "$run/output" \
    --first emulator-5748 --second emulator-5750 --wait-reboot
```

В PowerShell на Windows выполни

```powershell
python -B experiments/morphe/twins/run.py "$runDir" --adb "$adb" --first emulator-5748 --second emulator-5750 --wait-reboot
```

[Сценарий](../experiments/morphe/twins/run.py) проверит имена, отсутствие других установленных приложений, перенаправлений и активной сети. Допустимы только интерфейсы `lo` и `dummy0`. После строки `WAIT` в отдельном терминале проверь ещё раз имя каждого AVD. В течение пяти минут перезагрузи оба учебных устройства. Без флага `--wait-reboot` сценарий проходит автоматически, с остановкой процесса перед каждой проверкой.

```bash
adb -P 5187 -s emulator-5748 emu avd name
adb -P 5187 -s emulator-5750 emu avd name
# Только после сверки имён PwmTwins278A и PwmTwins278B на этих портах
adb -P 5187 -s emulator-5748 reboot
adb -P 5187 -s emulator-5750 reboot
```

### Что увидишь

1. Сначала проследи за `play` и `accept` в `Board.apply`. До допуска B повторное открытие A показывает `playing`. Запрос `pending` не передаёт игру. При холодном запуске B заново запрашивает допуск и подтверждает его. Только тогда A видит `replaced`.
2. В `Device.connected` найди снятие только одного перенаправления. Оставшись без него, приложение при следующем запуске получает отказ соединения и показывает `retry`. [Проверка экрана](../experiments/morphe/twins/Verify.java) отдельно сравнивает заголовок со счётчиком, состояние, отметку сохранения и активного игрока. При отсутствии ответа день и игрок неизвестны, на стенде выводятся 0 и прочерк.
3. После перемотки на два дня обработчик HTTPS запускается заново и открывает тот же файл SQLite. Системное время не меняется. При запуске с перезагрузкой жди две строки `BOOT` с возросшими счётчиками загрузок. После восстановления связи у каждого счётчик входов равен 1.
4. A возвращает себе игру, B видит `replaced`. После выхода на B следующий запуск B показывает форму входа, A продолжает игру. В конце ожидай 17 строк `PASS` и код завершения 0. Сценарий удаляет тестовое приложение и свои перенаправления. Закрой оба учебных AVD и удали одноразовые профили и каталог сборки с ключом.

В обоих прогонах на Android 14 прошли 17 проверок по четыре значения. Во втором прогоне счётчики загрузок обоих AVD выросли с 1 до 2. Сценарии выполняются последовательно. Главный вопрос к следующему серверному тесту — что увидят клиенты, когда два запроса допуска придут одновременно. Здесь нет соединения с Global, имитации реальных токенов, открытой игровой сессии и принудительного отключения игрового сокета.
