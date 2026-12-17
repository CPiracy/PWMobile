# Контракты методов `SDKService` Global 252

Исследование Android DEX Google Play Global 1.799.0 (252), 18 декабря 2026 года. Это описание наблюдаемого поведения методов, а не утверждение, что новая авторизация уже работает в обычном APK. Номера строк относятся к локально извлечённому `SDKService.smali`; APK и smali в репозиторий не добавлены. [Перечень всех 137 методов и зависимостей](morphe-sdkservice-inventory.md) остаётся индексом покрытия.

Здесь `void` означает отсутствие синхронного результата Java. Входные строки названы по фактическому использованию, а не по предположению, что любая из них содержит JSON.

## Вызов из Unity и диспетчер

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `jniCall(String function, String paramJson)`, 2780 | Две строки; `void` | Записывает обе строки целиком в Android log и вызывает `instance.doCall`. До `SDKService.init` поле `instance` может быть пустым; защита от этого в методе не видна. |
| `doCall(String function, String paramJson)`, 2473 | Две строки; `void` | Создаёт `Message` с `what=0x12d`, кладёт строки в `Bundle` под ключами `FunctionName` и `paramJson`, отправляет в `handler`. Успех `sendMessage` не проверяет. |
| `onFuncCall(String function, String paramJson)`, 5637 | Две строки; `void` | Создаёт `SDKService$5` и ставит его `run` на UI-поток через `Activity.runOnUiThread`. |
| `SDKService$5.run()`, вложенный класс | Сохранённые строки; `void` | Сначала пишет имя команды и весь `paramJson` в Android log, затем сравнивает имя команды со строковым диспетчером. Для известных команд вызывает соответствующий метод `SDKService`; для неизвестной команды пишет сообщение об ошибке. Если `paramJson == null`, вызов `toString()` в записи журнала может завершиться исключением ещё до диспетчеризации. |

Цепь `jniCall → doCall` и `onFuncCall → SDKService$5.run` видна непосредственно. Связь между сообщением Handler `0x12d` и `onFuncCall` ещё надо подтвердить в `SDKService$1`, отсутствующем в этой локальной выборке. Диспетчер принимает в том числе `doLogin`, `doLogout`, `enterUserCenter`, `OnRoleLogout`, `notification` и `cleanNotification`; полный набор команд сверяется отдельно. `jniCall` и диспетчер нельзя использовать для передачи пароля или токена без исправления записи аргументов в журнал.

## Вход, выход и кабинет

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `doLogin()`, 5160 | Нет аргументов; `void` | Открывает экран входа `GlobalSDKUIPlatform.loginBySdkView(unity3DActivity)`. Сам Unity-ответ здесь не формирует. |
| `doLogout()`, 2512 | Нет аргументов; `void` | Вызывает `GlobalSDKUIPlatform.logout(unity3DActivity)`. Прямого сообщения Unity в теле нет. |
| `enterUserCenter()`, 5175 | Нет аргументов; `void` | Открывает кабинет `GlobalSDKUIPlatform.openUserCenterBySdkView` с callback `SDKService$16`. Поведение `$16` ещё не извлечено. |
| `onLogin(String value)`, 5653 | Строка; `void` | Передаёт её в `onLoginCallback`. |
| `onLoginCallback(String value)`, 5662 | Строка; `void` | Вызывает `unity3dCallback("onLogin", value)`, то есть общий маршрут `AndroidHelper.OnCallResult`. |
| `onLogout(String value)`, 5673 | Строка; `void` | Передаёт её в `onLogoutCallback`. |
| `onLogoutCallback(String value)`, 5682 | Строка; `void` | Вызывает `unity3dCallback("onLogout", value)`, также общий маршрут `AndroidHelper.OnCallResult`. |
| `onChangeAccount(String value)`, 5599 | Строка; `void` | Передаёт её в `onChangeAccountCallback`. |
| `onChangeAccountCallback(String value)`, 5608 | Строка; `void` | Вызывает `unity3dCallback("onChangeAccount", value)`. |
| `onExit(String value)`, 5619 | Строка; `void` | Передаёт её в `onExitCallback`. |
| `onExitCallback(String value)`, 5628 | Строка; `void` | Передаёт её в `onLogoutCallback`; отдельного события `onExit` не создаёт. |
| `unity3dCallback(String function, String value)`, 2918 | Две строки; `void` | Собирает JSON с полями `func` и `json`, пишет его в Android log и отправляет `UnityPlayer.UnitySendMessage("AndroidHelper", "OnCallResult", serializedJson)`. Исключения внутри метода перехватываются; синхронного результата нет. |

Успешный callback WPSDK находится в **другом** классе: `SDKService$3.onLoginSuccess(userId, token, unused)` напрямую отправляет `UnitySendMessage("AndroidHelper", "onLogin", userId + "\t" + token)`. `SDKService$4.onLogoutSuccess` напрямую отправляет `AndroidHelper.OnSDKLogout` со строкой `succeed`. Общий `OnCallResult` и эти прямые методы Unity не равнозначны на основании одного имени `onLogin` или `onLogout` внутри JSON. При отказе или отмене входа callback `$3` не сообщает Unity об успехе.

Для своего входа требуется подтвердить в работающем APK, какой прямой callback запускает обычную ветку Unity, куда она кладёт билет в `CG_LOGIN`, и сохраняется ли игровое соединение до карты. Для выхода нужно отдельно подтвердить, какой из двух маршрутов ожидает Unity. До этого момента таблица описывает интерфейс Android, но не закрывает критерий игрового входа.

## Создание и настройка

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `<clinit>()`, 95 | Нет аргументов; `void` | Тело пустое. |
| `<init>()`, 101 | Нет аргументов; экземпляр | Инициализирует `handler`, объекты проигрывателя и записи как `null`, флаги записи, воспроизведения и загрузки предложений как `false`. Внешних вызовов нет. |
| `init(Activity activity)`, 5250 | Activity; `void` | Сохраняет экземпляр и Activity в статических полях, открывает SharedPreferences `sdktype_info`, инициализирует `PlatformHelper`, выбирает и сохраняет тип SDK, при отдельной ветке вызывает `SetUpConfigAppID("1000035")`, затем вызывает `initSDK`. После этого пишет в Android log канал, имя канала, MAC и `PwrdID`, получает `WifiManager`, вызывает пустой `InitCos`, создаёт Handler `$1`, `MediaRecorder` и `DisplayMetrics` реального дисплея. При замене всего метода потеряются и локальные средства, не относящиеся к WPSDK. |
| `GetSDKType()`, 3278 | Нет аргументов; строка | Читает `sdkType` из SharedPreferences; значение по умолчанию — пустая строка. До `init` поле SharedPreferences не задано. |
| `SetSDKType(String value)`, 4128 | Строка; `void` | Записывает `sdkType` в SharedPreferences через `commit`; результат `commit` игнорирует. |
| `SetUpConfigAppID(String appId)`, 4149 | Строка; `void` | Передаёт `appId` и Activity в `GlobalSDKGamePlatform.setUpConfigAppID`, затем пишет сообщение в Android log. |
| `initSDK()`, 5480 | Нет аргументов; `void` | Вызывает `GlobalSDKGamePlatform.initSdk` с Activity и тремя callback: `$2` для завершения инициализации, `$3` для входа, `$4` для выхода. Сам метод не ждёт их ответов и пишет журнал до и после вызова. |
| `InitCos(Context context)`, 3295 | Context; `void` | Пустое тело. |
| `setConfig(int width, int height, int dpi)`, 5846 | Три числа; `void` | Сохраняет размеры экрана и DPI в полях экземпляра; внешних вызовов нет. |

`SDKService$2.finish()` после `initSdk` только пишет `finish SDK` в Android log. Другие callback имеют отдельный прямой маршрут в Unity, описанный выше. В `init` есть ветка выбора `kr` или `int` по сохранённому типу SDK и языку, но сравнение с пустой строкой и `ko` выполнено через ссылочную операцию Dalvik (`if-ne`), а не `String.equals`; фактическую развилку надо проверить в запуске. Наличие MAC и `PwrdID` в журнале само по себе не доказывает отправку этих данных по сети.

`SDKService` не единственная точка запуска издательской библиотеки: `GlobalApplication.onCreate` вызывает `GlobalSdk.init`, а `UnityPlayerActivity.onCreate` отдельно вызывает `GlobalSDKUIPlatform.onCreate`. Поэтому изменение одного `initSDK` не доказывает отключение WPSDK и не заменяет проверку запуска.

## События аккаунта и персонажа

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `onAccountLogin(String json)`, 5553 | JSON с `ServerID`, `UserID`; всегда `""` | Сохраняет обе строки в статических полях `serverID`, `userId`. Ошибку разбора печатает, но результатом об ошибке не сообщает. Это учёт события, а не проверка пароля. |
| `OnRoleCreat(String json)`, 691 | JSON с `gameServerName`, `gameServerId`, `roleId`; `void` | Сохраняет эти значения в `serverName`, `serverID`, `roleId`, устанавливает `level="0"`. Ошибку ловит и пишет в журнал. Имя `Creat` сохранено как в DEX. |
| `OnRoleLogin(String json)`, 834 | JSON с `gameServerName`, `gameServerId`, `roleId`, `lv`; `void` | Сначала вызывает рекламное событие `roleLoginSDK`. Затем сохраняет четыре поля и вызывает `GlobalSDKUIPlatform.registerSdkPush(Activity, roleId, serverID)`. Ошибку JSON ловит; первый рекламный вызов стоит вне этого блока. |
| `OnRoleLevelUp(String json)`, 755 | JSON с числом `lv`; `void` | Для уровня 2 отправляет `Level02`, для 5 — `Level05`, для `lv <= 150`, кратного 10, — `Level` с числом в `AustomAdEvent`. Нижней границы нет, поэтому 0 тоже проходит проверку. Иные значения не вызывают этот метод. Ошибку JSON печатает. |
| `roleEnterGame(String json)`, 5756 | JSON с `AccountId`, `RoleLevel`, `ServerName`, `ServerId`; всегда `""` | Читает все поля, но `RoleLevel` не сохраняет; записывает `AccountId` в `roleId`, а имя и ID сервера в статические поля. Ошибку JSON печатает. Не создаёт игровое соединение. |
| `onRoleCreate(String value)`, 5747 | Любая строка; всегда `""` | Пустая заглушка без разбора аргумента. Отличается от `OnRoleCreat`. |
| `roleLogout()`, 5817 | Нет аргументов; `void` | Отправляет `GlobalSDKUIPlatform.trackEventRoleLogout` с Activity, сохранёнными `roleId`, `serverID`, `level` и константой `"0"`. Не завершает учётную сессию. |
| `ShowActivity(String value)`, 4547 | Строка, разбиваемая по `#`; `void` | Берёт второй фрагмент и сохраняет в `roleinfo`. Проверяет только, что фрагментов больше нуля; при строке без второго фрагмента возможна ошибка индекса. Внешний экран из этого метода не открывается. |

Разница между `OnRoleCreat`, `OnRoleLogin` и `onRoleCreate` существенна: первый сохраняет метаданные роли, второй дополнительно обращается к рекламному событию и push SDK, третий ничего не делает. `roleLogout` — аналитическое событие, а не `doLogout` учётной записи. Отключение рекламы и внешних уведомлений требует проверить именно эти побочные действия, сохранив нужное игре локальное состояние роли. Факт реального вызова каждого метода Unity в обычном сценарии пока не установлен.
