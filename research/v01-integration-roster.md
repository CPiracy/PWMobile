# Единая база для приёмки v0.1

27 декабря 2026 года. [Подготовка](../prototype/tests/game/acceptance_roster.py) создаёт 15 персонажей на шести локальных аккаунтах. При перезапуске меняются временные ключи, каждый персонаж входит по новому билету. Проверяются команды игры, наличие предметов и записи в SQLite. Экранные проверки выполняют отдельно. Исходная база игроков и платёжные сервисы не используются.

## Кого выбрать

| Тикет | Аккаунт и роль | Первый шаг и контроль |
|---|---|---|
| [#53](https://github.com/CPiracy/PWMobile/issues/53) | `fifth` → AscendStart, `local` → AscendReady | Обе роли 27 уровня у NPC 5522 на карте 6. У первой начать диалог 299 и прервать связь до подтверждения. У второй задание уже принято, в списке стоит ожидание входа, все 10 попыток сохранены. |
| [#86](https://github.com/CPiracy/PWMobile/issues/86) | `local` → PracticeReady | На уровне 9 у Guide в Etherblade пройдены 2273 и 2274. В кошельке 5 000 серебра. Повысить узлы 5020, 5021 и 5022. Проверить +15 к HP и изменение физической атаки с 23–23 до 38–38. Ожидается 500 серебра. |
| #86 | `second` → ChargeReady | Уровень 179, 79 узлов, 261 купленный ранг, сдано 4212. Осталось 242 серебра и пять пилюль 2075. Открыть ступень 17, проверить расход одной пилюли и 50% заряда. Проверить снова после входа. |
| [#89](https://github.com/CPiracy/PWMobile/issues/89) | `local` → FateReady | На уровне 259 открыть Fate Pack. Чарм 150000 и шесть единиц 150220 получены за 7115. Активен спутник 9201 в первой позиции, пресет 0 пуст. Проверить зависимый слот, усиление и другой пресет. Для одноцветной пары есть [отдельный контроль](fate-chart-preflight-20261227.md#проверка-в-apk). |
| [#18](https://github.com/CPiracy/PWMobile/issues/18) | `second` → Seller, `third` → Member, `fourth` → Visitor | Все трое на карте 1333, уровень 199. У продавца две единицы 2245 и две 2301, квота лавки 60. Два других экземпляра 2245 уже зарезервированы по одному в World и Guild League. У каждого 100 учебных кредитов. |
| [#286](https://github.com/CPiracy/PWMobile/issues/286) | `local`, `second`, `third` → Phoenix1–3. `fourth`, `fifth`, `sixth` → Phoenix4–6 | Собрать две тройки. У каждого уровень 15 и своя точка на 6/1. Начать Phoenix Vale. Назначения, второй этаж и возврат описаны в [сценарии двух прохождений](phoenix-visit-acceptance.md#оставшиеся-проверки-в-клиенте). |
| [#111](https://github.com/CPiracy/PWMobile/issues/111) | `sixth` → DiscardReady | Открыть сумку Blade Soul. Запасные привязанные стаки 85 ×1, 1021 ×2, 1105 ×1 и 6000 ×2. [Сравнить видимость действия и результат](discard-preflight-20261227.md#профиль-2815). Непривязанный предмет на исходном сервере остаётся отдельной проверкой. |

Для [#11](entry-acceptance-20261227.md) нужен отдельный пустой аккаунт. Лабораторный билет предсозданной роли пропускает регистрацию и выбор модели. Чистый путь на физическом Android зависит от готовности патча Morphe. Чтобы сохранить исходную точку для проверки после обновления, записывайте аккаунт, имя персонажа, класс сцены, экземпляр и положение до выхода.

## Как повторить

Используйте корень клона, PowerShell 7 и окружение `prototype` с зависимостями разработки. Задайте `$profilePaths` как путь к [манифесту 2815](quest-world-replay-v7.md#выходы) с четырьмя исходными слоями поддержки и `$results` как новый каталог за пределами CDN и Git. В `$practiceWorld` укажите карту с [восстановленными 85 узлами](quest-level-nine-pilot.md#сохранение-старших-узлов-практики). Ресурсы, ключи и данные персонажей остаются локальными.

```powershell
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $results) { throw 'Choose a new results directory' }
$run = (New-Item -ItemType Directory -Path $results).FullName
$base = Get-Content -Raw -Encoding utf8 -LiteralPath $profilePaths | ConvertFrom-Json
$env:PYTHONPATH = (@('prototype/src', 'experiments', 'prototype/tests/game', 'prototype/tests') |
    ForEach-Object { (Resolve-Path -LiteralPath $_).Path }) -join [IO.Path]::PathSeparator
$extra = @('integration-auction-bids.toml', 'fate-pack.toml') |
    ForEach-Object { (Resolve-Path "prototype/config/acceptance/$_").Path }
$support = (@($base.support) + @($extra)) | ForEach-Object { '--support'; $_ }
$maps = Join-Path $run 'maps'
$raw = python experiments/prepare_group_visit_acceptance.py --world $practiceWorld --combat $base.combat --output-dir $maps --deadline-seconds 21600 @support
if ($LASTEXITCODE) { throw 'Profile assembly failed' }
$raw | Set-Content -Encoding utf8NoBOM -LiteralPath "$run/profile.json"
$profile = $raw | ConvertFrom-Json
$layers = @($profile.world, $profile.combat) + @($profile.support)
$options = $layers | ForEach-Object { '--config'; $_ }
$env:PWM_ACCEPTANCE_PROFILE = $layers -join [IO.Path]::PathSeparator
pwm @options --database "$run/check.sqlite3" --api-port 0 --game-port 0 --check-acceptance-profile
if ($LASTEXITCODE) { throw 'Profile check failed' }
python -m pytest -q -s --basetemp "$run/roles" prototype/tests/game/acceptance_roster.py
if ($LASTEXITCODE) { throw 'Roster setup failed' }
$db = @(Get-ChildItem -LiteralPath "$run/roles" -Recurse -File -Filter 'v01-playable.sqlite3')
if ($db.Count -ne 1) { throw 'Expected one verified database' }
Copy-Item -LiteralPath $db[0].FullName -Destination "$run/ready.sqlite3"
[DateTimeOffset]::FromUnixTimeSeconds($profile.deadline)
```

У `pytest` каталог `--basetemp` очищается перед запуском. Каждый прогон выше использует новую папку. После успешного завершения сохраните `ready.sqlite3` без изменений. Для проверки берите рабочую копию. При перезапуске после действия игрока указывайте ту же рабочую копию.

Задайте `$accounts` как путь к закрытому JSON за пределами CDN с шестью именами из таблицы. Каждому нужен свой новый локальный ключ длиной 32–128 символов из букв ASCII, цифр, `-` и `_`. В SQLite тестовые ключи не сохраняются. Можно добавить седьмой аккаунт `newcomer` с пустым списком. Для локальной проверки слушателей без Android выполните следующие команды.

```powershell
$play = Join-Path $run 'play.sqlite3'
if (Test-Path -LiteralPath $play) { throw 'Reuse the current play database to resume' }
Copy-Item -LiteralPath "$run/ready.sqlite3" -Destination $play
pwm @options --database $play --api-port 0 --game-port 0 --no-allow-registration -- --accounts-file $accounts
```

Для APK используйте [проверенный запуск стенда](self-hosted-acceptance.md) со своими портами, сертификатами, списком миров и ресурсами. Сохраните порядок восьми слоёв, путь к рабочей базе и соответствие имён аккаунтов. Каждому новому входу нужен свежий билет. Время истечения двух учебных лотов и комнат задаётся абсолютным `deadline` при сборке профиля. Здесь окно шесть часов. После истечения соберите новый набор перед следующим сеансом. Проверку самого истечения выполните [на управляемых часах](../prototype/tests/game/acceptance_phoenix_visits.py).

## Одно окно проверки на 17 ролях

Для совместного прогона используйте [расширенный сценарий](../prototype/tests/game/acceptance_session.py). Он оставляет без изменений исходные восемь слоёв и базу с 15 персонажами. В отдельную копию добавляются три свитка активации, непривязанный предмет и правила строя. Шесть аккаунтов остаются теми же.

| Тикет | Аккаунт и роль | Что проверить до расходования предметов |
|---|---|---|
| [#347](pneuma-formation-preflight-20261227.md) | `third` → PneumaReady | Три открытые карты 1, 3 и 18 вне строя. Перед размещением HP 342/342. Назначить пару, проверить сочетание, заменить и снять карту, перезайти. |
| [#141](limit-shop-operator.md) | `fourth` → LimitShopReady | Уровень 99. В Limited Shop остатки 3, 1, 1. В Pavilion одна покупка за весь срок. Это значения лабораторного профиля. |
| [#111](discard-card-acceptance-20261227.md) | `sixth` → DiscardReady | К четырём привязанным стопкам добавлено три предмета 300120 без привязки. Сравнить карточки перед подтверждением действия. |

Выполните после первой сборки с действующим сроком Phoenix. Сохраните каталог целиком. В манифесте абсолютные пути к картам и новому файлу предметов. Копии базы без этих файлов недостаточно.

```powershell
$sessionRun = Join-Path $run 'session-check'
if (Test-Path -LiteralPath $sessionRun) { throw 'Choose a new session directory' }
$env:PWM_ACCEPTANCE_PROFILE = $layers -join [IO.Path]::PathSeparator
python -m pytest -q -s --basetemp $sessionRun prototype/tests/game/acceptance_session.py
if ($LASTEXITCODE) { throw 'Session preparation failed' }
$dbs = @(Get-ChildItem -LiteralPath $sessionRun -Recurse -File -Filter 'session.sqlite3')
if ($dbs.Count -ne 1) { throw 'Expected one prepared session' }
$preparedDb = $dbs[0].FullName
$manifest = Join-Path $dbs[0].DirectoryName 'profile.json'
$session = Get-Content -Raw -Encoding utf8 -LiteralPath $manifest | ConvertFrom-Json
$sessionLayers = @($session.world, $session.combat) + @($session.support)
if ($sessionLayers.Count -ne 9) { throw 'Expected nine session layers' }
$env:PWM_ACCEPTANCE_PROFILE = $sessionLayers -join [IO.Path]::PathSeparator
$sessionOptions = $sessionLayers | ForEach-Object { '--config'; $_ }
pwm @sessionOptions --database "$run/check-session.sqlite3" --api-port 0 --game-port 0 --check-acceptance-profile
if ($LASTEXITCODE) { throw 'Session validation failed' }
$workDb = Join-Path $run 'play-session.sqlite3'
if (Test-Path -LiteralPath $workDb) { throw 'Resume with the existing play database' }
Copy-Item -LiteralPath $preparedDb -Destination $workDb
[DateTimeOffset]::FromUnixTimeSeconds($session.deadline)
```

Для [сеанса Phoenix с двумя ведущими](phoenix-visit-acceptance.md#два-окна-клиента-и-четыре-тестовых-участника) укажите в `$accounts` ровно шесть аккаунтов. Консоль проверяет, что `$workDb` и `$preparedDb` существуют и указывают на разные файлы. Для обычного сервера используйте `@sessionOptions` и `$workDb`. При перезапуске сохраните рабочую копию. Седьмой аккаунт и парольный вход используют отдельный режим. Перед ним восстановите `$env:PWM_ACCEPTANCE_PROFILE` из `$layers`.

На девяти слоях после перезапуска отдельно проверены доступность трёх карт, исходные квоты и пять позиций в сумке. Два ведущих и четыре помощника вошли в комнаты 37 и 38, один участник отключился до подтверждения сцены. Оба прохождения восстановились, переход одной группы на этаж 212 сохранил вторую в исходной комнате. Номера относятся к этой чистой базе.

## Как сохранить исходное состояние

Основной сценарий создаёт 17 ролей и проверяет их состояние после перезапуска, сохраняя предметы и доступ к контрольным действиям. Затем скопируйте базу для игры. Для отдельных опытов [с освещением](lighting-pair-run.md#запуск-на-стенде) и [двумя площадками](map-preflight-v01-2026-12-27.md#отдельный-стенд-для-двух-ролей) вызывайте команду подготовки из инструкции и копируйте базу до первого подключения. Рабочая папка `pytest` после прохождения уже содержит изменённые позиции, а ключ 2111 потрачен на вход через Explore. В отдельной проверке на Windows исходные роли остались на местах, обе копии прошли свои маршруты и повторный вход.

В этих двух малых мирах предусмотрено по три сцены. Для них проверяются вход, нужный переход и восстановление роли. Полный `--check-acceptance-profile` ожидает также магазины и другие системы, отсутствующие в таком опыте. Используйте его для объединённого профиля.

При переходе с автотестов на лабораторный APK проверьте третий слой профиля. Укажите в `[scenario.inputs]` путь `send_mask_file` к локальному файлу стенда для выбранной версии клиента. Тестовые данные сетевого обмена используют только программные участники. При смене этого слоя повторите проверку сборки. Другие слои, владельцы ролей и срок действия комнат сохраняются.

## Повторить пропущенные сценарии с ресурсами

После `make full` из `prototype` укажите в `$fullXml` путь к отчёту `full.xml` той же ревизии. Запустите в отдельном сеансе PowerShell из корня репозитория с окружением проекта. Возьмите `$sessionLayers` и `$run` из подготовки 17 ролей. В этом снимке 93 пропуска с пометкой `composed` используют 18 параметров выбора профиля. У каждого сценария своя временная база. Подготовленные для игры сохранения в команду не передаются.

```powershell
$cases = @(([xml](Get-Content -Raw -LiteralPath $fullXml)).SelectNodes(
    '//testcase[skipped[starts-with(@message,"composed ")]]'
) | ForEach-Object {
    if ($_.classname -notmatch '^tests\.game\.(test_[a-z0-9_]+)$') { throw $_.classname }
    "prototype/tests/game/$($Matches[1]).py::$($_.name)"
})
if ($cases.Count -ne 93) { throw 'Check the selection against the matching revision' }
$selectors = @(
    'BRIDGED_TRIAL','COUPLE_BATTLE','COUPLE_GESTURE','CRANE_FATE','OBSERVATION_TRIAL','ACTED_TRIAL',
    'STATIONS_TRIAL','GESTURE_TRIAL','MOVEMENT_ROUTE','NATIVE_HANDOFF','ORDERED_TRIAL','PANDA_VALLEY',
    'PUBLIC_REFINEMENT','ROUTE_CASE','SWIM_TRIAL','TRAIL_CASE','TRAVEL_PASSAGE','VOID_TRIAL'
)
foreach ($key in $selectors) {
    [Environment]::SetEnvironmentVariable("PWM_${key}_PROFILE", $sessionLayers -join [IO.Path]::PathSeparator, 'Process')
}
python -B -m pytest -q -rs @cases --junitxml="$run/composed.xml"
if ($LASTEXITCODE) { throw 'Mounted scenarios failed' }
```

Сверьте число успешных сценариев и пропусков в `composed.xml`. После обновления набора тестов пересмотрите список параметров и количество сценариев. Чтобы в первом прогоне прошла и проверка поверхности Etherblade, задайте путь к её файлу в `PWSERVER_ETHERBLADE_POLE` до запуска `make full`.

## Подготовка входа по паролю

У специализированного [HTTPS-интерфейса](../prototype/config/client.md) имя `local` зарезервировано. Для этого варианта первый владелец называется `first`, остальные имена из таблицы сохраняются. Дополнительный `newcomer` имеет пустой список персонажей. [Подготовительный тест](../prototype/tests/game/acceptance_client_roster.py) регистрирует всех семерых до создания персонажей в новой базе. Регистрацию поверх уже существующих ролей сервер отклоняет. Экземпляры с ключами и с паролями запускайте раздельно.

После сборки слоёв в предыдущем разделе укажите в `$clientPasswords` путь к новому JSON в закрытой папке оператора вне Git и CDN. Команда генерирует случайные пароли для этого запуска. Для теста нужен OpenSSL в PATH. Сертификат для проверки создаётся на один день без изменения доверенных корней системы.

```powershell
$env:PWM_ROSTER_PASSWORDS = $clientPasswords
python -c "import json,os,secrets; names='first second third fourth fifth sixth newcomer'.split(); f=open(os.environ['PWM_ROSTER_PASSWORDS'],'x',encoding='utf-8'); json.dump({name:secrets.token_urlsafe(32) for name in names},f); f.close()"
if ($LASTEXITCODE) { throw 'Private password file was not created' }
$checkClient = Join-Path $run 'client-check'
if (Test-Path -LiteralPath "$run/client-ready.sqlite3") { throw 'Keep the earlier client database' }
if (Test-Path -LiteralPath $checkClient) { throw 'Choose a new client check directory' }
python -m pytest -q -s --basetemp $checkClient prototype/tests/game/acceptance_client_roster.py
if ($LASTEXITCODE) { throw 'Client account setup failed' }
$db = @(Get-ChildItem -LiteralPath $checkClient -File -Recurse -Filter 'v01-client.sqlite3')
if ($db.Count -ne 1) { throw 'Expected one verified client database' }
Copy-Item -LiteralPath $db[0].FullName -Destination "$run/client-ready.sqlite3"
```

Сервер использует только SQLite и слой подключения. Файл паролей нужен оператору. Для проверки входа укажите в `$clientLayer` путь к локальному TOML с `[server.client]` и двумя путями к сертификату и ключу из `[scenario.inputs]`. Для подключения устройства укажите порты стенда. Здесь для локального контроля обе службы запрашивают свободные порты.

```powershell
$clientPlay = Join-Path $run 'client-play.sqlite3'
if (Test-Path -LiteralPath $clientPlay) { throw 'Reuse the current client database to resume' }
Copy-Item -LiteralPath "$run/client-ready.sqlite3" -Destination $clientPlay
pwm @options --config $clientLayer --database $clientPlay --api-port 0 --game-port 0 --no-allow-registration
```

На Windows тест открыл отдельную копию базы, проверил по HTTPS вход каждого владельца, по TCP точный список имён и отказ при повторном использовании каждого билета. У `newcomer` было ноль ролей. В режиме клиентского API диагностический `/bootstrap` закрыт. В подготовленной базе нет сессий этого прогона. Для ручного входа потребуется клиент с поддержкой этого интерфейса.

## Условия и границы

В `UnlockNewFunction_JD` шести языков ASTC 3715 совпали уровни для аукциона (24 → 1), гильдии (5 → 17), лиги (45 → 55), Riverside (193 → 199), Phoenix Vale (17 → 15) и прорыва (130 → 179 с заданием 4212). В `ActivityInfo_JD` соответствуют строки 15, 161, 2015, 2056, 2076 и 2078. Поэтому приёмка торгов использует уровень 199, хотя для проверки прямой ставки по TCP хватало первого. Тестовые уровни, входные координаты, зачёт предшественников практики (338, 1959, 2002), срок членства в гильдии, запасы и цены относятся к стенду. Участники вступили больше суток назад по тестовым часам, лоты прошли минуту показа и не имеют ставок.

Для [торгов](world-auction.md#ставки-после-выбора-героя-в-игре) проверьте видимость публичного лота, закрытый список для Visitor, ставку Member и перебитую цену. Фиксированный выкуп, отмену и возврат проверяйте на свободном товаре Seller. Для [башни](quest-runtime.md#возврат-на-первый-этаж-по-обе-стороны-сброса) вход на первом этаже должен оставить девять попыток и пять очков. Переподключение к тому же бою сохраняет HP цели, оплаченная новая попытка восстанавливает полный запас. Повторная сдача 299 не выдаёт второй награды. После неё доступен учебный таймер 582.

В архиве исходной игры и в базе стенда проверяются разные вещи. Успешный запуск с настроенным составом подтверждает доступность на нашем сервере. Для статуса паритета требуются отдельно сопоставимые наблюдения в Global. Для скрытых витрин и маршрутов, требующих другой конфигурации, используйте отдельную копию базы.
