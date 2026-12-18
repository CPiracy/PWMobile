# Контракты методов `SDKService` Global 252

Исследование Android DEX Google Play Global 1.799.0 (252), 18 декабря 2026 года. Это описание наблюдаемого поведения методов, а не утверждение, что новая авторизация уже работает в обычном APK. Номера строк относятся к локально извлечённому `SDKService.smali`; APK и smali в репозиторий не добавлены. [Перечень всех 137 методов и зависимостей](morphe-sdkservice-inventory.md) остаётся индексом покрытия.

Здесь покрыты все 114 методов `SDKService` без синтетических `access$...`, все 63 команды строкового диспетчера и обратные вызовы вложенных классов `$1`–`$23` (включая `$21$1`). Назначение 23 синтетических методов приведено в индексе. `void` означает отсутствие синхронного результата Java. Входные строки названы по фактическому использованию, а не по предположению, что любая из них содержит JSON.

## Вызов из Unity и диспетчер

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `jniCall(String function, String paramJson)`, 2780 | Две строки; `void` | Записывает обе строки целиком в Android log и вызывает `instance.doCall`. До `SDKService.init` поле `instance` может быть пустым; защита от этого в методе не видна. |
| `doCall(String function, String paramJson)`, 2473 | Две строки; `void` | Создаёт `Message` с `what=0x12d`, кладёт строки в `Bundle` под ключами `FunctionName` и `paramJson`, отправляет в `handler`. Успех `sendMessage` не проверяет. |
| `onFuncCall(String function, String paramJson)`, 5637 | Две строки; `void` | Создаёт `SDKService$5` и ставит его `run` на UI-поток через `Activity.runOnUiThread`. |
| `SDKService$5.run()`, вложенный класс | Сохранённые строки; `void` | Сначала пишет имя команды и весь `paramJson` в Android log, затем сравнивает имя команды со строковым диспетчером. Для известных команд вызывает соответствующий метод `SDKService`; для неизвестной команды пишет сообщение об ошибке. Если `paramJson == null`, вызов `toString()` в записи журнала может завершиться исключением ещё до диспетчеризации. |
| `SDKService$1.handleMessage(Message message)`, вложенный класс | Сообщение Android; `void` | Обрабатывает `what=0x12d`: читает `FunctionName` и `paramJson` из Bundle и вызывает `SDKService.onFuncCall`. Любое исключение в этой ветке печатает; сообщения с другим `what` игнорирует. |

Вся цепь `jniCall → doCall → SDKService$1.handleMessage → onFuncCall → SDKService$5.run` подтверждена в исходном XAPK. Диспетчер сравнивает имя с **63** строками с учётом регистра:

| Группа | Команды |
|---|---|
| Аккаунт | `doLogin`, `doLogout`, `enterUserCenter` |
| Платежи и окна издателя | `doPay`, `GetProductsInfo`, `ShowRefineGiftBag`, `ShowJingXuan`, `ShowReturnBack`, `ShowContact`, `OpenSurvey`, `OpenUrlBySDK`, `SetSDKLanguage`, `SetUpConfigAppID`, `SetSDKType`, `TranslateBySdk` |
| Роль и события | `RecordEvent`, `OnRoleCreat`, `OnRoleLogin`, `OnRoleLevelUp`, `OnRoleLogout`, `OnRoleReconnect`, `ShowActivity` |
| Уведомления | `notification`, `cleanNotification` |
| Изображения и публикация | `pickImage`, `pickImageOnly`, `ShareMoments`, `ShareWeiChat`, `ShareWeiBo`, `ShareQQZone`, `ShareFacebook`, `ShareLine`, `ShareInstagram`, `ShareVK`, `SaveImageToGallery` |
| Трансляция | `AnchorDoStart`, `AnchorDoStop`, `AnchorDoStartByRoomId`, `AnchorGetRoomList`, `AnchorSendChat`, `AnchorSendGift` |
| Устройство | `showQuit`, `CopyToClipboard`, `seeQRCode`, `IsWifiEnable`, `OpenWifiSetting`, `CheckCameraPermmision`, `CheckStorePermmision`, `DoScanMediaPath` |
| Голос | `TheVoiceStartRecord`, `TheVoiceStopRecord`, `TheVoiceStartPlay`, `TheVoiceStopPlay`, `TheVoicePausePlay`, `TheVoiceContinuePlay`, `TheVoiceGetDuration` |
| COS | `CosUpload`, `CosDownload`, `CosDeleteFile`, `CosCreateDir`, `CosDeleteDir` |
| Запись экрана | `beginScreenRecord`, `stopScreenRecord` |

`OnRoleReconnect` в диспетчере ничего не делает. Возвращаемые строки `ShowRefineGiftBag`, `ShowJingXuan`, `ShowReturnBack` и булевы результаты проверок разрешений здесь отбрасываются; синхронного ответа на `jniCall` нет. `ShowCashBox` существует как метод `SDKService`, но этой строки в диспетчере нет. Для неизвестной команды пишется ошибка в Android log. `jniCall` и диспетчер нельзя использовать для передачи пароля или токена без исправления записи аргументов в журнал.

## Вход, выход и кабинет

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `doLogin()`, 5160 | Нет аргументов; `void` | Открывает экран входа `GlobalSDKUIPlatform.loginBySdkView(unity3DActivity)`. Сам Unity-ответ здесь не формирует. |
| `doLogout()`, 2512 | Нет аргументов; `void` | Вызывает `GlobalSDKUIPlatform.logout(unity3DActivity)`. Прямого сообщения Unity в теле нет. |
| `enterUserCenter()`, 5175 | Нет аргументов; `void` | Открывает кабинет `GlobalSDKUIPlatform.openUserCenterBySdkView` с callback `SDKService$16`. У `$16.onOpenSuccess` и `$16.onOpenFail` тела пустые, поэтому этот callback не сообщает Unity результат. |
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

## Платежи, реклама и службы издателя

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `doPay(String json)`, 2527 | JSON с `roleId`, `gameServerId`, `orderSerial`, `productId`, `payCbUrl`; `void` | Передаёт параметры в `GlobalSDKUIPlatform.gameAddCash` с callback `$6`. Ошибку JSON печатает. У `$6.onPaySuccess`, `onPayFail` и `onPayCancel` пустые тела: этот callback не сообщает Unity результат. |
| `onPay(JSONObject value)`, 5693 | JSON-объект; `void` | Передаёт его в `onPayCallback`. |
| `onPayCallback(JSONObject value)`, 5702 | JSON-объект; `void` | Игнорирует содержимое и вызывает `unity3dCallback("onPay", "1")`. Этот путь сообщает Unity успех даже без проверки платежа и не должен вызываться в сборке без покупок. |
| `GetProductsInfo(String value)`, 3222 | ID продуктов через `;`; `void` | Разбивает строку на список и вызывает `GlobalSDKUIPlatform.getProductList` с callback `$22`. При успехе `$22` отправляет напрямую `AndroidHelper.OnGetAndroidProcutsInfo` со строкой `productId!symbolPrice;` для каждого товара; при ошибке его тело пустое. Журнал `getProductList OK` означает только вызов метода. |
| `onPaymentGoodInfoList(String value)`, 5715 | Строка; `void` | Передаёт её в `onPaymentGoodInfoListCallback`. |
| `onPaymentGoodInfoListCallback(String value)`, 5724 | JSON-строка; `void` | Создаёт `JSONObject` и сразу отбрасывает его; при ошибке печатает исключение. Сообщения Unity нет. |
| `AustomAdEvent(String event)`, 3044 | Имя события; `void` | Вызывает `GlobalSDKUIPlatform.trackEventAD` с пустой картой параметров. |
| `AustomAdEventWithParam(String event)`, 3064 | Имя события; `void` | Делает тот же вызов `trackEventAD` с пустой картой; дополнительных параметров из строки не извлекает. |
| `RecordEvent(String json)`, 911 | JSON с `EventName`, дополнительные ключи зависят от события; `void` | Маршрутизирует события создания, входа, обновления и выхода роли, ролика, загрузки ресурсов, обновления ассетов и списка серверов, ошибки входа и переподключения в `GlobalSDKUIPlatform`. Для роли читает `roleID`, `serverID`, `Lev` и местами `IP`, `Port`; для загрузок — `Url`, `errorMsg`. Остальные события направляет в `sdkTrackEvent` при `wanmeiTrackEvent="TRUE"`, при другом значении — в `trackEventAD`. После основной ветки при `EventType="BOTH"` дополнительно вызывает `sdkTrackEvent`. Отсутствие обязательного ключа вызывает пойманную ошибку JSON. |
| `SetSDKLanguage(String language)`, 1487 | Строковый код языка; `void` | Выбирает `Locale` для известных кодов (`CN`, `GER`, `PT`, `ES`, `FR`, `KR`, иначе английский) и передаёт в `GlobalSDKUIPlatform.setLanguage`. Не меняет язык самой Unity напрямую. |
| `ShowContact(String json)`, 1620 | JSON с `roleName`, `gameServerId`, `roleId`; `void` | Открывает помощь издателя через `GlobalSDKUIPlatform.openAIHelpElva` с callback `$17`. Оба метода `$17` для успеха и ошибки пустые. |
| `OpenSurvey(String url)`, 3343 | Строка адреса; `void` | Вызывает `GlobalSDKGamePlatform.openUrlByGame(Activity, url, true)`. |
| `OpenUrlBySDK(String url)`, 3360 | Строка адреса; `void` | Тот же вызов `openUrlByGame(..., true)` и запись `OpenUrlBySDK OK` в журнал. |
| `TranslateBySdk(String json)`, 5045 | JSON с `strSrc`; `void` | Пишет вход в журнал, извлекает исходный текст (при ошибке использует `""`) и вызывает `GlobalSDKUIPlatform.translateBySdk` с callback `$23`. При успехе `$23` отправляет `PlatformListener.OnGetTranslateResult` с JSON `id` из исходного запроса и `strDes` из ответа; при ошибке отправляет `PlatformListener.OnGetTranslateResultFail` с исходным `id`. Если `id` не разобран, использует пустую строку. |
| `SaveShareImage(int platform, String path, String ignored)`, 3824 | Платформа, путь изображения и неиспользуемая строка; `void` | Проверяет доступ к хранилищу и декодирует файл. Если ширина больше 2000, уменьшает обе стороны вдвое и записывает JPEG качества 90 как `share.jpg`. Получает URI через file provider. Только для номеров 5, 7 и 8 создаёт `ShareObj` типа 2 с платформами SDK 1, 16 и 9 соответственно и вызывает `GlobalSDKUIPlatform.shareOtherPlatforms`; остальные номера завершаются без публикации. Методы успеха, ошибки и отмены у callbacks `$9`–`$11` пустые. |
| `ShowCashBox(String ignored)`, 4578 | Строка не используется; `"0"` или `"1"` | При уже активной загрузке возвращает `"0"`. Иначе выставляет флаг, строит `RoleInfo` и вызывает `getActivityDetails` с типом `payActivty` и callback `$18`, затем возвращает `"1"`; это не подтверждение получения данных. `$18` сбрасывает флаг при ошибке, JS-действии или закрытии веб-окна, не сообщая Unity результат. |
| `ShowJingXuan(String ignored)`, 4685 | Строка не используется; `"0"` или `"1"` | Аналогично `ShowCashBox`, но тип `roleLoginActivty` и callback `$20`. `$20` сбрасывает флаг при ошибке, JS-действии или закрытии веб-окна, не сообщая Unity результат. |
| `ShowRefineGiftBag(String json)`, 4792 | JSON с `giftTag`; `"0"` или `"1"` | При активной загрузке возвращает `"0"`; иначе создаёт `RoleInfo`, запрашивает `getActivityDetails` с типом `specialPayActivty` и callback `$19`, возвращает `"1"`. `$19` сбрасывает флаг при ошибке, JS-действии или закрытии веб-окна, не сообщая Unity результат. |
| `ShowReturnBack(String ignored)`, 4935 | Строка не используется; `"0"` или `"1"` | Аналогично выставляет флаг, создаёт `RoleInfo` и вызывает `getActivityList` с типом `returnActivty` и callback `$21`. При успешном непустом списке `$21` запрашивает детали каждого элемента через callback `$21$1`, у которого все методы пустые. В конце списка, при пустом ответе или ошибке `$21` сбрасывает флаг; Unity ничего не сообщает. |

`RecordEvent` различает точные значения `EventName`:

| Имена событий | Метод WPSDK |
|---|---|
| `Create_role`, `roleLoginSDK`, `roleUpdateSDK`, `roleLogoutSDK`, `roleLoginErrorSDK` | Соответствующие `trackEventRoleCreate`, `trackEventRoleLogin`, `trackEventRoleUpdate`, `trackEventRoleLogout`, `trackEventRoleLoginError` |
| `gameBeginCG`, `gameSkipCG`, `gameEndCG`, `roleReconnection` | `sdkTrackEvent` |
| `gameResReqBegin`, `gameResReqSuccess`, `gameResReqError` | `trackGameResReqEvent` |
| `gameUpdateAssetBegin`, `gameUpdateAssetSuccess`, `gameUpdateAssetError` | `trackGameUpdateAssetEvent` |
| `gameGetServerListBegin`, `gameGetServerListSuccess`, `gameGetServerListError` | `trackGameGetServerListEvent` |
| Остальное | `sdkTrackEvent` при `wanmeiTrackEvent="TRUE"`, иначе `trackEventAD` |

После этой маршрутизации `EventType="BOTH"` вызывает ещё один `sdkTrackEvent`; для событий, уже попавших туда, возможен повторный вызов. Для семейств загрузки метод читает и `Url`, и `errorMsg` даже при вариантах `Begin` и `Success`. Строки `"1"` в `Show...` означают только запуск запроса; обратные вызовы `$18`–`$21` не передают Unity результат сети.

Эти методы не участвуют в проверке нашего HTTPS-пароля. Для сборки без внешних покупок и аналитики их вызовы нужно исключить или вернуть честный отказ, но нельзя превращать `onPayCallback` в ложное подтверждение платежа. Наличие `RecordEvent` означает, что удаление Android-разрешений само по себе не отключает отправку событий: разрешение `INTERNET` остаётся необходимым игре.

## Внешний браузер обновления

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `GetUpdateBrowser(Uri uri)`, 562 | URI; `Intent` либо `null` | Ищет установленное приложение для `ACTION_VIEW` с категорией `BROWSABLE`, формирует адресный `Intent` для выбранного браузера. Выбор зависит от установленных пакетов. |
| `showUpdate(String url)`, 5955 | Строка URL; `void` | Создаёт URI, берёт `Intent` из `GetUpdateBrowser` или общий `ACTION_VIEW`, запускает его и завершает игровую Activity. Валидации доверенного домена в теле нет. |

## Пустые интерфейсы в Global

У следующих методов тело состоит только из `return-void`. Строковые аргументы игнорируются, Android- и Unity-вызовов нет. Это описание именно Global 252; наличие метода в API не доказывает работающую функцию.

| Метод, строка | Вход и ответ |
|---|---|
| `AnchorDoStart(String value)`, 2996 | Строка; `void` |
| `AnchorDoStartByRoomId(String value)`, 3002 | Строка; `void` |
| `AnchorDoStop()`, 3008 | Нет аргументов; `void` |
| `AnchorGetRoomList(String value)`, 3014 | Строка; `void` |
| `AnchorPause()`, 3020 | Нет аргументов; `void` |
| `AnchorSendChat(String value)`, 3026 | Строка; `void` |
| `AnchorSendGift(String value)`, 3032 | Строка; `void` |
| `AnchorSetInfoListener()`, 3038 | Нет аргументов; `void` |
| `CosCreateDir(String value)`, 3168 | Строка; `void` |
| `CosDeleteDir(String value)`, 3174 | Строка; `void` |
| `CosDeleteFile(String value)`, 3180 | Строка; `void` |
| `CosDownload(String value)`, 3186 | Строка; `void` |
| `CosUpload(String value)`, 3192 | Строка; `void` |
| `seeQRCode()`, 5840 | Нет аргументов; `void` |

## Обёртки публикации изображений

Каждый метод берёт **первый** фрагмент строки до `#` как путь изображения и вызывает `SaveShareImage(platform, path, "")`. Из восьми обёрток до издательского модуля публикации доходят только Facebook, Instagram и VK. Остальные пять всё равно декодируют изображение и получают URI, но `shareOtherPlatforms` не вызывают. Несколько обёрток дополнительно записывают исходную строку в Android log. При уменьшении изображения код создаёт файл в `getFilesDir()`, а последующий путь формирует как `getFilesDir().getPath() + "share.jpg"` без разделителя; результат требует проверки на устройстве. Пустой результат `BitmapFactory.decodeFile` не проверяется перед обращением к ширине.

| Метод, строка | Вход и ответ | Номер платформы |
|---|---|---:|
| `ShareFacebook(String value)`, 4171 | Путь с необязательным `#...`; `void` | 5 |
| `ShareInstagram(String value)`, 4234 | То же; `void` | 7 |
| `ShareLine(String value)`, 4297 | То же; `void` | 6 |
| `ShareMoments(String value)`, 4360 | То же; `void` | 1 |
| `ShareQQZone(String value)`, 4391 | То же; `void` | 4 |
| `ShareVK(String value)`, 4422 | То же; `void` | 8 |
| `ShareWeiBo(String value)`, 4485 | То же; `void` | 3 |
| `ShareWeiChat(String value)`, 4516 | То же; `void` | 2 |

## Голосовой проигрыватель и запись

Эти методы работают через Android `MediaPlayer` и `MediaRecorder`. Они не вызывают WPSDK напрямую. При отсутствии проигрывателя большинство операций ничего не делает.

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `TheVoiceContinuePlay()`, 1677 | Нет аргументов; `void` | Вызывает `MediaPlayer.start`, если объект существует. |
| `TheVoiceGetCurrentPosition()`, 1694 | Нет аргументов; миллисекунды как `int` | Возвращает текущую позицию `MediaPlayer`, либо `0`, если его нет. |
| `TheVoiceGetDuration()`, 1715 | Нет аргументов; `void` | При наличии проигрывателя отправляет длительность строкой в `AndroidHelper.OnTheVoicePlayerGetDuration`; иначе молчит. |
| `TheVoicePausePlay()`, 1753 | Нет аргументов; `void` | Вызывает `MediaPlayer.pause`, если объект существует. |
| `TheVoiceSetLooping(boolean enabled)`, 1770 | Флаг; `void` | Задаёт повторение в существующем `MediaPlayer`; иначе молчит. |
| `TheVoiceSetMediaPlayerListener()`, 1787 | Нет аргументов; `void` | Вызывает две следующие функции регистрации слушателей. |
| `TheVoiceSetOnPlayerCompletionListener()`, 1799 | Нет аргументов; `void` | При наличии проигрывателя устанавливает callback `$14`: по завершении он напрямую отправляет `AndroidHelper.OnTheVoicePlayerComplete` с пустой строкой. |
| `TheVoiceSetOnPlayerErrorListener()`, 1820 | Нет аргументов; `void` | При наличии проигрывателя устанавливает callback `$15`: при ошибке он напрямую отправляет `AndroidHelper.OnTheVoicePlayerError` с JSON из чисел `what` и `extra`, затем возвращает `false`. |
| `TheVoiceStartPlay(String path)`, 1841 | Путь к файлу; `void` | Создаёт `MediaPlayer`, ставит оба слушателя, задаёт источник, синхронно вызывает `prepare` и `start`, затем выставляет `mIsVoicePlaying=true`. Ошибки пишет в журнал; прямого сообщения Unity в теле нет. |
| `TheVoiceStartRecord(String path)`, 1904 | Путь выходного файла; `void` | Проверяет `RECORD_AUDIO`. При отказе посылает `AndroidHelper.OnTheVoiceRecordError` с пустой строкой и не начинает запись. При разрешении создаёт `MediaRecorder`, настраивает источник, формат и кодек, пишет в файл, вызывает `prepare` и `start`, выставляет флаг записи. Ошибки запуска только пишет в журнал. |
| `TheVoiceStopPlay()`, 2031 | Нет аргументов; `void` | Если проигрыватель есть, сбрасывает флаг, вызывает `stop` и `release`, очищает ссылку. |
| `TheVoiceStopRecord()`, 2063 | Нет аргументов; `void` | Если рекордер есть, сбрасывает флаг, вызывает `stop` и `release`, очищает ссылку и пишет журнал. |

## Локальные Android-средства

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `CheckCameraPermmision()`, 3084 | Нет аргументов; `boolean` | Передаёт `android.permission.CAMERA` в `UnityPlayerActivity.CheckMyPerssion` и возвращает его результат. Запрашивает ли Activity разрешение, по телу этого метода не установить. |
| `CheckMicPermmision()`, 3101 | Нет аргументов; `boolean` | Так же делегирует `android.permission.RECORD_AUDIO`. |
| `CheckStorePermmision()`, 3118 | Нет аргументов; `boolean` | На Android API 33 и новее сразу возвращает `true`. На более ранних версиях делегирует проверку `WRITE_EXTERNAL_STORAGE` в `CheckMyPerssion`. |
| `CopyToClipboard(String value)`, 3147 | Строка; `void` | Записывает её через Android `ClipboardManager.setText`. |
| `GetActivityRealSize()`, 3198 | Нет аргументов; `Point` | Возвращает реальный размер дисплея из `Display.getRealSize`. |
| `IsWifiEnable()`, 3301 | Нет аргументов; `void` | Проверяет `WifiManager.isWifiEnabled` и отправляет прямое сообщение `AndroidHelper.OnWifiEnable` со строкой `"1"` либо `"0"`; при отсутствующем менеджере отправляет `"0"`. |
| `OpenWifiSetting()`, 3384 | Нет аргументов; `void` | Открывает системный `android.settings.WIFI_SETTINGS`, если Activity существует. |
| `getVersionName()`, 2600 | Нет аргументов; строка | Читает `PackageInfo.versionName` текущего приложения; при `NameNotFoundException` печатает ошибку и возвращает `"1.0.0"`. |
| `getSaveDirectory()`, 5194 | Нет аргументов; строка пути | Запрашивает `MediaStore.Images.Media.EXTERNAL_CONTENT_URI`, берёт `_data` из первой строки курсора и возвращает его. Метод не выбирает папку и не проверяет пустой ответ; курсор явно не закрывает. |
| `showQuit(String ignored)`, 5861 | Строка не используется; `void` | Собирает системный `AlertDialog` из строк `exit_title`, `exit_info`, `exit_ok`, `exit_cancel` и показывает окно. Положительная кнопка `$7` закрывает диалог, завершает Activity и вызывает `System.exit(0)`; отрицательная `$8` только закрывает диалог. |

Эти функции не являются авторизацией. Для требований к приватности важны фактические вызовы `CheckMyPerssion` и чтение MediaStore, а для интерфейса — сообщения Unity и поведение кнопок диалога.

## Фото, галерея и загрузка изображений

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `buildTransaction(String prefix)`, 2398 | Префикс либо `null`; строка | Добавляет к префиксу текущее время в миллисекундах; при `null` возвращает только число времени. |
| `pickImage(String name)`, 2814 | Основа имени; `void` | Записывает `name + ".jpg"` в `UnityPlayerActivity.TMP_PATH`, затем вызывает `startAlbum`. |
| `pickImageOnly(String name)`, 2840 | Основа имени; `void` | Так же записывает `TMP_PATH`, затем вызывает `startPickImage`. |
| `startAlbum()`, 5991 | Нет аргументов; `void` | Открывает Android `ACTION_PICK` для `image/*` с request code `0x64`. Исключение печатает. |
| `startPickImage()`, 6111 | Нет аргументов; `void` | Открывает тот же `ACTION_PICK` с request code `0x190`. При отсутствии обработчика печатает исключение. |
| `startCapture()`, 6032 | Нет аргументов; `void` | Открывает `IMAGE_CAPTURE`, передаёт `output` как файловый URI для `filesDir/TMP_PATH`, request code `0xc8`. Ошибку печатает. |
| `DoScanMediaPath(Context context, String path)`, 144 | Контекст и путь изображения; `void` | Декодирует файл и сохраняет копию в галерею. На API 29+ создаёт запись MediaStore в `Pictures/`; раньше проверяет разрешение хранилища, пишет файл и посылает broadcast сканеру. На нескольких путях отправляет пустую строку в `PlatformListener.OnScanMediaPathComplete`. |
| `SaveImageToGallery(Context context, String path)`, 3406 | Контекст и путь изображения; `void` | Практически тот же путь сохранения, но Unity-адрес — `PlatformListener.OnSaveImageToGallery`. При отказе разрешения старой ветки только пишет журнал. |
| `UTDlePic(String a, String b, String c, String auth)`, 2102 | Четыре строки; `void` | Создаёт Tencent `UploadManager` для типа Photo, `FileDeleteTask` с `c` и `b`, устанавливает `auth` и отправляет команду удаления с callback `$13`. При успехе `$13` напрямую посылает `AndroidHelper.OnUTPicDelSuccess` с пустой строкой, при ошибке — `AndroidHelper.OnUTPicDelFailed` с сообщением SDK; числовой код только пишет в журнал. Значения `a`, `b`, `c` передаются SDK позиционно; их предметные имена по одному телу метода не подтверждены. |
| `UTUpdloadPic(String a, String path, String bucket, String fileId, String auth)`, 2136 | Пять строк; `void` | Создаёт Tencent `UploadManager`, `PhotoUploadTask(path)`, задаёт bucket, file ID и auth, вызывает `upload` с callback `$12`. При успехе `$12` напрямую посылает `AndroidHelper.OnUTPicUploadSuccess` с полученным `FileInfo.fileId`, при ошибке — `AndroidHelper.OnUTPicUploadFailed` с сообщением SDK. Прогресс только пишет в журнал, смену состояния игнорирует. |

Оба метода сохранения на API 29+ объявляют изображение как `.jpg` и `image/jpeg`, а фактически кодируют `Bitmap.CompressFormat.PNG`. Unity получает пустую строку в нескольких ветках успеха и исключения, поэтому её нельзя трактовать как надёжный признак успешного сохранения. Ответы `ACTION_PICK` и камеры обрабатывает `UnityPlayerActivity.onActivityResult`, а не `SDKService`; Activity перед своей обработкой также вызывает `GlobalSDKGamePlatform.onActivityResult`. Загрузка и удаление через Tencent являются прямыми внешними операциями, их нельзя оставлять в режиме «только наш сервер» без отдельного решения.

## Запись экрана

| Метод, строка | Вход и ответ | Наблюдаемое действие |
|---|---|---|
| `beginScreenRecord()`, 5129 | Нет аргументов; `void` | Если проверка микрофона не прошла или `isRecording` уже истинен, выходит. Иначе вызывает `startScreenCapture` и сразу выставляет `isRecording=true`, не дожидаясь разрешения пользователя и фактического старта записи. |
| `startScreenCapture()`, 2866 | Нет аргументов; `void` | Проверяет микрофон и хранилище; при отказе выходит без ответа. Иначе получает `MediaProjectionManager`, открывает системный запрос захвата с request code `0x3a99`. |
| `initRecorder()`, 2645 | Нет аргументов; `void` | Настраивает `MediaRecorder` для аудио и видео, имя файла как текущее время + `.mp4`, выход как `getSaveDirectory() + videoName`, размер из `screenWidth`/`screenHeight`, битрейт и частоту кадров, затем вызывает `prepare`. Ошибку `IOException` печатает, вызывающему результат не передаёт. |
| `createVirtualDisplay()`, 2436 | Нет аргументов; `void` | Создаёт у `mediaProjection` виртуальный дисплей `MainScreen` с размерами и DPI из `setConfig`, поверхностью `mediaRecorder`, сохраняет ссылку. |
| `startRecord()`, 6159 | Нет аргументов; `boolean` | При отказе микрофона или хранилища возвращает `false`. Иначе вызывает `initRecorder`, `createVirtualDisplay`, `MediaRecorder.start` и возвращает `true`. Сам не получает согласие MediaProjection. |
| `stopScreenRecord()`, 6200 | Нет аргументов; `void` | На API 29+ передаёт остановку существующему `ScreenRecorderService` и выходит. На более ранних версиях при активной записи останавливает и сбрасывает рекордер, останавливает проекцию, освобождает дисплей, сбрасывает флаг и вызывает `insertVideoToMediaStore`; если рекордера нет, пишет ошибку в журнал. |
| `insertVideoToMediaStore(String path)`, 5519 | Путь видео; `void` | Добавляет запись в `MediaStore.Video` с `_data=path` и MIME `video/mp4`; результат `insert` не проверяет. |

`UnityPlayerActivity.onActivityResult` для `0x3a99` сначала передаёт ответ в WPSDK. После согласия он задаёт `setConfig`; на API 29+ запускает `ScreenRecorderService`, а раньше получает `MediaProjection` и вызывает `startRecord`. При отмене Activity выходит раньше этих шагов, но `beginScreenRecord` уже выставил `isRecording=true`; сброс флага в просмотренной ветке отмены не виден. Также `getSaveDirectory` возвращает путь первой фотографии, а не каталог, поэтому формирование выходного имени видео требует отдельной проверки на устройстве. Это не часть входа и не основание менять весь `SDKService`.
