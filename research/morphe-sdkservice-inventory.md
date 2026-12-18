# Методы `SDKService` Global 252 и границы нашего входа

Исследование от 18 декабря 2026 года. Просмотрены все 137 методов `com.wm.shh.zx.SDKService` в DEX Google Play Global 1.799.0 (252): 114 именованных методов и конструкторов, 23 синтетических `access$...`. Для сравнения просмотрен тайваньский клиент 1.799.10 (239): 124 метода, из них 20 синтетических; у двух вариантов совпадают 100 сигнатур без синтетических методов. Локальные файлы DEX и smali использовались только для чтения и в Git не добавляются. Unity-файлы менять не требуется для предлагаемой проверки.

Матрица ниже описывает **кандидаты на правку**, а не уже работающий патч. Метки отражают прямые вызовы из тела метода. `K` не означает, что весь дальнейший путь безопасен: метод может вызывать другой метод `SDKService`, который обращается к внешней службе. Номера строк относятся к локальному извлечённому `SDKService.smali` Global 252.

[Подробные контракты методов](morphe-sdkservice-contracts.md) описывают аргументы, ответы и побочные действия по группам.

| Метка | Решение | Число |
|---|---|---:|
| A | Перенаправить к собственному Android-модулю входа | 3 |
| B | Точечно изменить инициализацию, сохранив локальные Android-настройки | 2 |
| X | Прекратить обращение к внешней службе или вернуть честный отказ | 20 |
| R | Проверить непрямой вызов или семантику ответа, затем решить | 17 |
| K | Оставить для первой проверки, наблюдать при запуске | 72 |

## Минимальный маршрут авторизации

`SDKService.jniCall` вызывает `doCall`, который отправляет сообщение в Android Handler. В исходном XAPK проверен `SDKService$1.handleMessage`: для `what=0x12d` он извлекает `FunctionName` и `paramJson` и вызывает `onFuncCall`. Тот запускает `SDKService$5.run` на UI-потоке. В диспетчере строка `doLogin` вызывает `SDKService.doLogin`; её можно направить в наш Android-модуль без изменения Unity. На UI-потоке нужно показать форму, а HTTPS выполнять асинхронно. `doLogout` должен завершать **нашу** сессию только при явном выходе. `enterUserCenter` должен открыть нашу форму аккаунта с кэшированными именем сервера и логином. При попытке смены аккаунта или сервера действующая сессия сохраняется до первого успешного входа в новый аккаунт.

Успешный вход WPSDK проходит через `SDKService$3.onLoginSuccess`: прямой `UnityPlayer.UnitySendMessage("AndroidHelper", "onLogin", accountId + "\t" + token)`. Третий аргумент callback игнорируется. `SDKService.onLoginCallback` **не повторяет** этот маршрут: он вызывает `unity3dCallback`, который посылает `AndroidHelper.OnCallResult` с JSON `{"func":"onLogin","json":...}`. Эти два Unity-метода нельзя считать взаимозаменяемыми без отдельной проверки. Тайваньский `doLogin` использует иной SDK, но его успешный ответ тоже идёт в прямой `AndroidHelper.onLogin`. Для выхода также найдены разные маршруты: `SDKService$4.onLogoutSuccess` отправляет `AndroidHelper.OnSDKLogout` с `succeed`, а `onLogoutCallback` отправляет `AndroidHelper.OnCallResult` с `func=onLogout`. Перед правкой нужно трассой определить, какие сообщения принимает обычная ветка Unity, и не объявлять успех при отказе сервера. Также нужно проверить на APK, что обычная ветка кладёт билет в ожидаемое сервером поле `CG_LOGIN` и удерживает игровое соединение до карты. Учебная форма сейчас расходует билет на отдельный запрос списка и закрывает соединение.

`SDKService.init` сохраняет Activity, создаёт локальные Android-средства и вызывает `SetUpConfigAppID` и `initSDK`. Замена всей функции лишит игру этих локальных средств. Кандидат — убрать из неё только издательские действия; `initSDK` должен инициализировать наш модуль или безопасно завершаться, если отдельная инициализация не нужна. Применимость проверяется запуском. В `init` также есть строка журнала с каналом, MAC и `PwrdID`; её надо убрать, если эти данные не должны оставаться в журнале. Инициализация WPSDK в `GlobalApplication` и стартовой Activity лежит **вне** `SDKService`, поэтому эта матрица сама по себе не доказывает отсутствие внешних соединений.

## Внешние вызовы и специальные случаи

У 22 методов есть прямой вызов WPSDK. Два метода `UTDlePic` и `UTUpdloadPic` прямо используют Tencent Upload. `OnRoleLevelUp` косвенно вызывает рекламный `AustomAdEvent`. Восемь методов `Share...` передают выполнение в `SaveShareImage`, а тот обращается к WPSDK. `SDKService$5.run` содержит отдельные команды `notification` и `cleanNotification`, вызывающие Android `NotificationUtil`; при принятом отказе от внешних уведомлений их тоже надо отключить. Внутриигровые сообщения сервера находятся на другом пути и от этого не зависят.

`GetProductsInfo` и `doPay` обращаются к платёжным методам WPSDK. Покупки для нашего сервера отключены, поэтому возвращать успешный платёж нельзя. Сейчас `onPayCallback` при вызове посылает Unity строку `onPay` со значением `1`; отключённый платёж не должен попадать в этот callback. `OpenSurvey`, `OpenUrlBySDK`, `ShowContact` и четыре `Show...` открывают функции издателя. `showUpdate` запускает системный браузер для переданного URL и требует отдельной проверки адреса. `Cos...`, `Anchor...` и `seeQRCode` в просмотренном DEX являются пустыми методами; `onRoleCreate` только возвращает пустую строку. `ShowActivity` сохраняет данные о роли в локальном поле. Удалять их ради авторизации не нужно. Статический анализ не подтверждает, какие из публичных методов вызываются Unity в реальном запуске.

## Полная матрица

| Метод | Строка | Прямой вызов | Метка |
|---|---:|---|:---:|
| `<clinit>` | 95 | — | K |
| `<init>` | 101 | — | K |
| `DoScanMediaPath` | 144 | Unity callback | K |
| `GetUpdateBrowser` | 562 | — | R |
| `OnRoleCreat` | 691 | — | K |
| `OnRoleLevelUp` | 755 | — | R |
| `OnRoleLogin` | 834 | WPSDK | X |
| `RecordEvent` | 911 | WPSDK | X |
| `SetSDKLanguage` | 1487 | WPSDK | X |
| `ShowContact` | 1620 | WPSDK | X |
| `TheVoiceContinuePlay` | 1677 | — | K |
| `TheVoiceGetCurrentPosition` | 1694 | — | K |
| `TheVoiceGetDuration` | 1715 | Unity callback | K |
| `TheVoicePausePlay` | 1753 | — | K |
| `TheVoiceSetLooping` | 1770 | — | K |
| `TheVoiceSetMediaPlayerListener` | 1787 | — | K |
| `TheVoiceSetOnPlayerCompletionListener` | 1799 | — | K |
| `TheVoiceSetOnPlayerErrorListener` | 1820 | — | K |
| `TheVoiceStartPlay` | 1841 | — | K |
| `TheVoiceStartRecord` | 1904 | Unity callback | K |
| `TheVoiceStopPlay` | 2031 | — | K |
| `TheVoiceStopRecord` | 2063 | — | K |
| `UTDlePic` | 2102 | Tencent Upload | X |
| `UTUpdloadPic` | 2136 | Tencent Upload | X |
| `buildTransaction` | 2398 | — | K |
| `createVirtualDisplay` | 2436 | — | K |
| `doCall` | 2473 | — | K |
| `doLogout` | 2512 | WPSDK | A |
| `doPay` | 2527 | WPSDK | X |
| `getVersionName` | 2600 | — | K |
| `initRecorder` | 2645 | — | K |
| `jniCall` | 2780 | — | K |
| `pickImage` | 2814 | — | K |
| `pickImageOnly` | 2840 | — | K |
| `startScreenCapture` | 2866 | — | K |
| `unity3dCallback` | 2918 | Unity callback | K |
| `AnchorDoStart` | 2996 | — | K |
| `AnchorDoStartByRoomId` | 3002 | — | K |
| `AnchorDoStop` | 3008 | — | K |
| `AnchorGetRoomList` | 3014 | — | K |
| `AnchorPause` | 3020 | — | K |
| `AnchorSendChat` | 3026 | — | K |
| `AnchorSendGift` | 3032 | — | K |
| `AnchorSetInfoListener` | 3038 | — | K |
| `AustomAdEvent` | 3044 | WPSDK | X |
| `AustomAdEventWithParam` | 3064 | WPSDK | X |
| `CheckCameraPermmision` | 3084 | — | K |
| `CheckMicPermmision` | 3101 | — | K |
| `CheckStorePermmision` | 3118 | — | K |
| `CopyToClipboard` | 3147 | — | K |
| `CosCreateDir` | 3168 | — | K |
| `CosDeleteDir` | 3174 | — | K |
| `CosDeleteFile` | 3180 | — | K |
| `CosDownload` | 3186 | — | K |
| `CosUpload` | 3192 | — | K |
| `GetActivityRealSize` | 3198 | — | K |
| `GetProductsInfo` | 3222 | WPSDK | X |
| `GetSDKType` | 3278 | — | K |
| `InitCos` | 3295 | — | K |
| `IsWifiEnable` | 3301 | Unity callback | K |
| `OpenSurvey` | 3343 | WPSDK | X |
| `OpenUrlBySDK` | 3360 | WPSDK | X |
| `OpenWifiSetting` | 3384 | — | K |
| `SaveImageToGallery` | 3406 | Unity callback | K |
| `SaveShareImage` | 3824 | WPSDK | X |
| `SetSDKType` | 4128 | — | K |
| `SetUpConfigAppID` | 4149 | WPSDK | X |
| `ShareFacebook` | 4171 | — | R |
| `ShareInstagram` | 4234 | — | R |
| `ShareLine` | 4297 | — | R |
| `ShareMoments` | 4360 | — | R |
| `ShareQQZone` | 4391 | — | R |
| `ShareVK` | 4422 | — | R |
| `ShareWeiBo` | 4485 | — | R |
| `ShareWeiChat` | 4516 | — | R |
| `ShowActivity` | 4547 | — | K |
| `ShowCashBox` | 4578 | WPSDK | X |
| `ShowJingXuan` | 4685 | WPSDK | X |
| `ShowRefineGiftBag` | 4792 | WPSDK | X |
| `ShowReturnBack` | 4935 | WPSDK | X |
| `TranslateBySdk` | 5045 | WPSDK | X |
| `beginScreenRecord` | 5129 | — | K |
| `doLogin` | 5160 | WPSDK | A |
| `enterUserCenter` | 5175 | WPSDK | A |
| `getSaveDirectory` | 5194 | — | K |
| `init` | 5250 | — | B |
| `initSDK` | 5480 | WPSDK | B |
| `insertVideoToMediaStore` | 5519 | — | K |
| `onAccountLogin` | 5553 | — | K |
| `onChangeAccount` | 5599 | — | R |
| `onChangeAccountCallback` | 5608 | — | R |
| `onExit` | 5619 | — | K |
| `onExitCallback` | 5628 | — | K |
| `onFuncCall` | 5637 | — | K |
| `onLogin` | 5653 | — | K |
| `onLoginCallback` | 5662 | — | K |
| `onLogout` | 5673 | — | K |
| `onLogoutCallback` | 5682 | — | K |
| `onPay` | 5693 | — | R |
| `onPayCallback` | 5702 | — | R |
| `onPaymentGoodInfoList` | 5715 | — | R |
| `onPaymentGoodInfoListCallback` | 5724 | — | R |
| `onRoleCreate` | 5747 | — | K |
| `roleEnterGame` | 5756 | — | K |
| `roleLogout` | 5817 | WPSDK | X |
| `seeQRCode` | 5840 | — | K |
| `setConfig` | 5846 | — | K |
| `showQuit` | 5861 | — | K |
| `showUpdate` | 5955 | — | R |
| `startAlbum` | 5991 | — | K |
| `startCapture` | 6032 | — | K |
| `startPickImage` | 6111 | — | K |
| `startRecord` | 6159 | — | K |
| `stopScreenRecord` | 6200 | — | K |

## Синтетические методы

Эти 23 `access$...` дают вложенным классам доступ к закрытым методам и полям. Их не нужно подменять отдельно при правке целевого метода.

| Метод | Строка | Цель |
|---|---:|---|
| `access$000` | 2191 | `doLogout` |
| `access$100` | 2200 | `doPay` |
| `access$1000` | 2209 | `TheVoiceStopRecord` |
| `access$1100` | 2218 | `TheVoiceStartPlay` |
| `access$1200` | 2227 | `TheVoiceStopPlay` |
| `access$1300` | 2236 | `TheVoicePausePlay` |
| `access$1400` | 2245 | `TheVoiceContinuePlay` |
| `access$1500` | 2254 | `TheVoiceGetDuration` |
| `access$1600` | 2263 | `DoScanMediaPath` |
| `access$1700` | 2272 | `ShowContact` |
| `access$1800` | 2281 | `SetSDKLanguage` |
| `access$1902` | 2290 | `mIsCashBoxLoading` |
| `access$200` | 2299 | `unity3DActivity` |
| `access$2002` | 2308 | `mIsRefineGiftLoading` |
| `access$2102` | 2317 | `mIsJingXuanLoading` |
| `access$2202` | 2326 | `mIsReturnBackLoading` |
| `access$300` | 2335 | `pickImage` |
| `access$400` | 2344 | `pickImageOnly` |
| `access$500` | 2353 | `RecordEvent` |
| `access$600` | 2362 | `OnRoleCreat` |
| `access$700` | 2371 | `OnRoleLogin` |
| `access$800` | 2380 | `OnRoleLevelUp` |
| `access$900` | 2389 | `TheVoiceStartRecord` |

Вложенные классы `$1`–`$23` из исходного XAPK просмотрены. `$1` получает сообщения Handler, `$2.finish` только пишет в журнал, `$3` обрабатывает результат входа, `$4` передаёт успешный выход, `$5` распределяет 63 команды. Побочные действия и ответы остальных callbacks описаны в [контрактах методов](morphe-sdkservice-contracts.md). Это статическая проверка; фактический путь Unity до мира всё ещё требует запуска обычного APK.

## Проверка после правки Android

1. После ролика обычная Unity-ветка вызывает наш вход; при сохранённой сессии обновляет её без запроса TOTP; до успеха не запрашивает CDN.
2. При входе и переключении аккаунта выдаётся свежий билет. Лог фиксирует единственный `CG_LOGIN`, список персонажей и вход в мир на непрерывном соединении.
3. Ошибки входа и отказ пользователя не порождают `AndroidHelper.onLogin`. Отмена переключения сохраняет прежний аккаунт.
4. На эмуляторе с доступом только к собственным HTTPS, CDN и игровому серверу проходят первый и повторный вход. Журнал DNS и соединений не показывает успешных обращений к издателю; отдельный запуск с блокировкой внешней сети выявляет попытки и зависания.
5. Проверяется отсутствие внешних уведомлений, аналитики, оплаты и загрузки изображений через сторонние службы. Прямые вызовы в других Android-классах исследуются отдельно.

[Общий путь входа](morphe-auth-bridge.md) · [Практикум](morphe-centered.md) · [Критерии выпуска](self-hosted-acceptance.md).
