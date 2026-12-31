# Вход в мир на оригинальных Android-сборках

В Global 1.799.0 и RU 1.781.3 штатный интерфейс выбирает ID уже загруженного мира. Ввод адреса своего сервера не подтверждён. Для игрового прогона нужен поддерживаемый локальный маршрут до выбора персонажа и игрового транспорта.

Для проверки локального CDN собрана отдельная копия Global из релизного APK. Адрес CDN задан в ресурсной таблице. Запросы, результаты контроля сертификатов и граница игрового входа записаны отдельно. [Чистый запуск лабораторной сборки](global-local-bootstrap.md)

[Учебное приложение Morphe](morphe-api-lab.md) проверяет [собственный режим HTTPS](../prototype/config/client.md) на loopback. У него отдельные сохранённые входы на устройствах. Только принятие игрового билета заменяет активное соединение. Эти проверки проведены отдельно от штатного входа в Global.

## Откуда берутся адреса

| Наблюдение | Global | RU |
|---|---|---|
| `classes4.dex`, `PlatformHelper.getServerListPath` | `0x4386F0` | `0x3C8998` |
| Значение из `resources.arsc` | `conf/serverlist/Android_HW.txt` | `conf/serverlist/Android_XScolla.txt` |
| `LaunchSceneLogic.<LoadServerList>.MoveNext` | `0x3DD0C38` | `0x3C5884C` |
| Числовые строки сохранённого публичного списка | 158 | 14 |
| Адресные слоты с наиболее частым портом | 310 из 316 с `5222` | 22 из 28 с `3341` |

В обоих сохранённых списках нет мира `9999` и loopback-адресов. `OnListItemClick` передаёт `worldID` в `SetSelectServer`. Вариант `IsFreeFlow` выбирает второй адрес из той же строки. Встроенный `assets/ServerList.txt` содержит адрес `127.0.0.1:3341`, который читают отдельные тестовые ветки. Все шесть найденных прямых вызовов `ShowChooseWindow` в каждой ARM64-сборке передают `isTest=false`. Другой вызов `LoadTestServer` идёт из `DebugInfo`. Создание этого интерфейса пропускается при штатном `isEnableDebugMode=0`. [Список Global](https://patch.playperfectworld.com/1799/conf/serverlist/Android_HW.txt), [список RU](https://cdn-pwm.infiplay.com/1781/conf/serverlist/Android_XScolla.txt).

Встроенный `ServerListReview.txt` относится к отдельному режиму и не содержит loopback-адресов. Дополнительный список Global `NewServerList_ZS.txt` даёт `NewServerNode` идентификатор, имя, время открытия и состояние. Поля подключения приходят из основного списка. Параметры `LastIP` и `LastPort` записываются при выборе адреса. Прямых вызовов их чтения в проверенных ARM64-ветках не найдено.

## От выбора мира до игрового TCP

| Шаг | Global RVA | RU RVA |
|---|---:|---:|
| `ServerChooseWindow.OnClickEnterGame` проверяет подресурсы | `0x37DCCA8` | `0x3695BBC` |
| `NormalEnterGame` вызывает `IsAccountAvailabel`, при неготовом аккаунте открывается SDK | `0x37DD19C` | `0x36960B0` |
| `BeginConnectToServer` проверяет выбранный мир и допуск | `0x37DD390` | `0x36962A4` |
| `OnConnectCheckResVersion` при `NONEEDUPDATE` вызывает `DoConnectToServer` | `0x3B5F270` | `0x39F4DE4` |
| `SocketAPI.Connect` вызывает `Socket.Connect` | `0x5A4A87C` | `0x57F6264` |
| Успешное игровое соединение приводит к `LoginData.SendLogin` | `0x3C133FC` | `0x3AA52A4` |

Проверка аккаунта использует имя и результат `GetAccountToken`. Даже после неё обычный режим проверяет ревизию ресурсов. `BillboardNetWork` также использует `SocketAPI`, со своим источником адреса для вспомогательного сервиса. В диагностике нужно различать его трафик и путь `NetManager.ConnectToServer4LoginScene`. [Ранее наблюдавшийся вход до выбора мира](local-lab.md).

Встроенный `UpdateHelper.CheckResVersion` сначала определяет локальную ревизию, затем запрашивает ревизию CDN через `DownloadHelper.GetCDNWWW` (вызов Global `0x4CC5AAC`, RU `0x4C66EEC`). Локальная ревизия используется для сравнения. Проверка содержимого файлов в загруженном каталоге сама по себе не проверяет этот шаг.

## Локальная регистрация и граница WPSDK

Повтор на Global AppGallery 1.799.0 с кэшем ASTC 3715 провели в Android Emulator без внешних маршрутов IPv4 и IPv6. Работали локальный HTTPS на 443, HTTPS API мира на 8060 и пассивный игровой приёмник на 3341. После Retry вернулся диалог `global_get_config_error_title` в `ActivityTransparent`. Приёмник записал ноль новых подключений. Ревизия кэша оставалась 3715. Системная кнопка «Назад» оставила тот же диалог. [Контроль TLS и локального порта](global-https-and-gameplay-data.md#подключение-релизного-global).

| Проверенная ветка | Global 1.799.0 |
|---|---|
| Вызов из Unity | `ServerChooseWindow.NormalEnterGame` вызывает `PlatformHelper.SDKLogin` на `0x37DD1F0`. `AndroidHelper` обращается к `com.wm.shh.zx.SDKService.jniCall` на `0x3AB16CC` |
| Вход Android | `classes4.dex`: `SDKService.doLogin` вызывает `GlobalSDKUIPlatform.loginBySdkView` на `0x43D0A0`. `SetUpConfigAppID` передаёт ID приложения тому же SDK |
| Возврат в Unity | `UnitySendMessage` вызывается на `0x43DB94` в `classes4.dex`. ARM64 `AndroidCallback.OnCallResult` на `0x3AAF694` передаёт событие входа в `onLogin` на `0x3AAF980` |
| Тестовый список миров | `LoadTestServer.MoveNext` на `0x3725C60` читает список из `StreamingAssets` и вызывает `LoginData.InitServerList` на `0x3725D70`. `SyncLoginRoleList` на `0x3C19124` отдельно отправляет `CB_REQ_CHAR_LIST` (1007) через `BillboardNetWork.SendPacket` |

Проверенные пути Android используют WPSDK даже при смене ID приложения. Собственная регистрация, создание персонажа и движение прошли по HTTPS в отдельном тестовом клиенте Android в сцене `lab-entry`. Встроенный тестовый маршрут Global позволяет передать допуск на игровой порт после локальной регистрации. [Регистрация на стенде](local-prototype.md#регистрация-и-вход), [тестовый запуск APK](#тестовый-запуск-без-ответа-wpsdk).

### Что проверяет Retry

| Этап | Результат |
|---|---|
| Причина появления диалога | Проверка `core.manager.b.A()` в `classes3.dex` возвращает `GetConfigBean`. Когда значение пустое, `core.platform.b.a` запускает `ActivityTransparent` с `FragmentGetConfigError` по `0x47716A`. Это происходит до показа формы аккаунта |
| Повтор загрузки | `FragmentGetConfigError.onClickRetry` (`0x489730`) вызывает `core.net.a.b` (`0x4706D0`) через платформенную обвязку. Этот метод обращается к API конфигурации WPSDK |
| Резервный путь | `core.platform.b.e` (`0x47800C`) обращается к `JsonFileManager` (`0x462168`). Ветка требует две модели приватного кэша приложения. В оглавлении исходного APK файлов `SDKInitCache_4.148.0` и `ThirdAccountCache_4.148.0` нет |
| Повторный запуск в лаборатории | Проверен ответ локального CDN с адресом мира на 3341. Нажатие Retry вызвало запросы DNS имени службы конфигурации `mapi.pilistarship.com`, получившие NXDOMAIN в изоляции. Диалог повторился, новых записей на 3341 не было. Оба файла кэша отсутствовали и в каталоге установленной тестовой копии |

Замер подтверждает недоступность службы конфигурации в изоляции. Поведение конфигурации на сети издателя и её реакция на лабораторную подпись этим запуском не проверены.

### Разрыв соединения при запуске исходного Global

12 декабря 2026 года, Android 14, одноразовая копия PublisherGuest20261209A,
960×540. SHA-256 исходного Global AppGallery 17990 совпал с
[проверенным APK](#региональный-отказ-guest-на-rtx). На форме входа
показана ревизия 3718. Сеть переключали в Android. Доступ к камере
и микрофону не предоставляли.

| Момент разрыва | Наблюдение после восстановления сети |
|---|---|
| Холодный старт без сети, PID 4326 | [Ошибка на 0%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/prompt-4.png). Через 32 секунды после первого кадра с маршрутами IPv4 и IPv6 [по-прежнему 0%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/net-returned-3.png). Перезапуск с сетью открыл форму входа. |
| Запрос списка серверов, PID 7141 | На 80% выключили сеть. [Через 72 секунды](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/server-list-60.png) оставалось 80%. При восстановлении сети тот же процесс дошёл до [100%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/server-list-first.png) и открыл [форму входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/server-list-restore.png) без повторного нажатия. |
| Открытая форма выбора способа входа, PID 5073 | [Guest без сети](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/guest-offline.png) показал **Network error**. Первый повтор после восстановления вернул тот же кадр. После подтверждения сети Android следующий Guest получил [региональный отказ 20024389](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/guest-validated.png). До выбора роли клиент не дошёл. |

| Кэш заполнен, PID 8405 | После [100%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/latecut-before.png) [форма входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/late-status.png) открылась ещё без сети. |
| Чистый профиль Android, PID 14429 | Загрузка обновления [остановилась на 99%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/fresh-state.png). После возврата сети [счётчик вырос](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/fresh-return-2.png) и [открылась форма входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-1212/fresh-return-3.png) в том же процессе. |

Автоматическое продолжение загрузки и повтор через кнопку Retry проверяются
отдельно. В этих прогонах кнопка не появилась. Вход в мир и восстановление
положения персонажа здесь не проверялись.

### Повтор Guest и Start на ноутбуке

14 декабря 2026 года по Москве, Global AppGallery 17990 / ASTC 3718, Android 14, US-098 Conquest. На ноутбуке отключали сеть только в одноразовом эмуляторе. Перед повтором проверяли наличие маршрута и статус VALIDATED у сети Android. Прокси не использовали.

| Где отключили сеть | Отказ | Что помогло |
| --- | --- | --- |
| [Окно загрузки на 30%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-prompt.png), процесс 2694 | После OK получена [ошибка загрузки на 10%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-offline.png) | Через 40 секунд после фиксации ошибки [на экране ещё 10%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-reconnected.png), сеть уже восстановлена. После перезапуска с сетью и подтверждения загрузка завершилась. |
| Выбор мира, процесс 4785 | Start показала [ошибку соединения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-start-offline.png) | После возврата сети Confirm [закрыла окно](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-start-confirm.png). Повторный Start открыл [выбор роли](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-start-roles.png). |
| Выбор способа входа, тот же процесс 4785 | Sign in with Guest показала [Network error](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-guest-offline.png) | Повторное нажатие после восстановления сети открыло [тот же мир](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-guest-return.png). После Start доступны [те же три тестовые роли](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/conquest-1214/retry-guest-roles.png). |

В обоих успешных повторах работал исходный сервер. Кнопка Retry при ошибке конфигурации WPSDK не появлялась. Вход в сцену и сохранение координат в этом прогоне не проверяли.

### Повтор Start на локальном мире

14 декабря 2026 года, Global AppGallery 17990 / ASTC 3715, один процесс Android 13440 на RTX. До первого входа отключили только локальный игровой порт 3462. API мира и CDN работали. Локальный аккаунт с одной ранее созданной ролью получил допуск до запуска приложения. После ошибки новый допуск не выдавали.

| Шаг | Что увидел игрок | Контроль сервера |
|---|---|---|
| Start при закрытом порте | [Ожидание](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-world-1214/b-connecting.png), затем [Failed to connect to the server](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-world-1214/b-failure.png) | Игровых входов 0 |
| Восстановили порт и нажали Confirm | [Снова видна Start](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-world-1214/b-returned.png) | Входов по-прежнему 0 |
| Повторный Start в том же процессе | [Одна прежняя роль HillCaptain](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-world-1214/b-roster.png) | В 15:16:12 UTC принят один вход, в списке одна роль |
| Enter | [Персонаж в Archosaur City](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/retry-world-1214/b-loaded.png) | В 15:16:33 выбрана роль 4, в 15:16:37 подтверждена сцена 6 |

С [прогоном на Conquest](#повтор-guest-и-start-на-ноутбуке) совпала последовательность при выборе мира. Ошибка соединения, Confirm, повторный Start и прежний список ролей без перезапуска. В исходном прогоне отключали сеть целиком, на стенде был недоступен один порт. Сравнение ограничено повтором Start до списка ролей. Вызов Retry при загрузке конфигурации WPSDK, создание нового аккаунта и сохранение координат сюда не входят.

### Тестовый запуск без ответа WPSDK

В лабораторной Global 1.799.0 (17990) включён встроенный режим `isEnableDebugMode=1`. По сравнению с предшествующей копией, настроенной на локальный CDN, изменена одна запись в `resources.arsc`. APK подписан тестовым ключом. Стенд с Android Emulator не имеет внешних маршрутов IPv4 и IPv6.

Ветка `ServerChooseWindow.NormalEnterGame` по `0x37DD000` использует тестовое имя. `get_LastAccount` по `0x3C79D3C` читает его из настроек Unity. WPSDK всё ещё пытается разрешить имя службы при запуске Activity. При NXDOMAIN в локальном DNS приложение проходит до `START` с выбранным `Local Lab`. Ответ конфигурации издателя для входа в этот мир больше не требуется.

| Шаг на реальном APK | Результат |
|---|---|
| Проверка ресурсов | Локальный HTTPS вернул список миров и индексы. В профиль скопированы 1 124 записи Sub и 286 Puffer из сверенного зеркала. После штатной проверки Global записал `ResVersion=3715`, `SubResVersion=-1`, `PufResVersion=-1` |
| Игровое приветствие | При `Play` с только что полученным кэшем или при `START` на повторном запуске APK открыл TCP к новому стенду. Ответ на `GC_SESSION` 10001 содержал `CG_LOGIN` 10002 с проверяемым CRC и нашим кодом в поле `accountname` |
| Локальная учётная запись | Контроль зарегистрировал тестовый аккаунт через `POST /accounts` и вошёл через `POST /session` по HTTPS. Код задан в `UserAccount` в профиле Unity. Приёмник принял его один раз, проверил текущий токен через `GET /characters` и вернул пустой список ролей через `GC_LOGIN_RET` 10003. APK открыл выбор класса и конструктор внешности |
| Создание персонажа | Для Human / Blademaster вручную введено имя. APK отправил `CG_CREATE_ROLE` 10004. Через `POST /characters` сохранены имя и ID под тем же аккаунтом, оба прочитаны обратно из SQLite. Журнал APK зафиксировал приём `GC_CREATE_ROLE_RET` 10005. Клиент остался на `Waiting` в ожидании дальнейшего игрового обмена |

HMS Core предоставляет сборкам AppGallery службы Huawei, включая вход с HUAWEI ID и игровые сервисы. На стенде в журнале `HMSSDK_AvailableAdapter` видно `HMS is not installed` и вызов `showHmsApkNotInstalledDialog`. После закрытия предупреждения кнопкой `OK` Global продолжает локальный процесс создания персонажа. Диалог `Notice Retry` возникает из отдельной проверки WPSDK. [Причина уведомления по справке Huawei](https://consumer.huawei.com/ie/support/content/en-gb15841704/).

Генератор случайного имени показал `Feature closed`. Введённое вручную имя прошло проверку. Профессия и часть внешности переданы в ответе из запроса APK. Постоянное хранение этих полей, повторный вход с сохранённой ролью и первая карта остаются открытыми. Тестовый режим даёт доступ к игровому TCP реальной сборки. Его пригодность для прохождения игровых сценариев определяется проверками после входа в сцену. [Кадры игрового обмена](network.md#сессия-и-персонажи-в-global-17990).

#### Первоначальный одноразовый стенд

Подготовить изолированный эмулятор с диагностической копией Global, полной ревизией ASTC 3715 и локальным списком миров. Указать в обеих сетевых колонках `10.0.2.2:3341` с ID мира 9999. В тестовом профиле задать свежий случайный код в настройке Unity `UserAccount`. Передать тот же код из временного файла в контрольный приёмник. `--tls-name` должен совпадать с именем в локальном сертификате. [Локальные ресурсы и TLS](global-https-and-gameplay-data.md#подключение-релизного-global).

```sh
python3 -B experiments/probe_global_login.py \
  --code-file /path/to/temporary-code.txt \
  --server-mask-file /path/to/local-client-receive-mask.bin \
  --tls-ca /path/to/root.crt --tls-cert /path/to/world-chain.pem \
  --tls-key /path/to/world.key --tls-name world.pwm-release-local.test
```

После события `ready` нажать `START` или `Play`, выбрать класс и создать персонажа с введённым вручную именем. Успех фиксируют `native_login_accepted` и `character_created_and_read_back`. Приёмник завершает игровой сеанс после создания и использует временную SQLite. Это вызвало пользовательский диалог `Failed to connect to the server` сразу после успешного `GC_CREATE_ROLE_RET`.

#### Постоянный локальный вход

Использовать отдельные файлы состояния, профиля сцены и параметра кадров в каталоге стенда. Минимальный профиль Etherblade — `{"class_id": 11, "spawn": [206.42, 323.463, 201.0], "player_data_ids": {"4:0": 2}}`. Ключ `4:0` означает профессию 4 и пол 0. ID 2 взят из `ProfessionConfigCom_JD[4].DataId[0]` исходного `common/table.data`. В таком виде профиль обслуживает фиксированную тестовую сцену. Таблица спавна по всем профессиям требует отдельной проверки.

```sh
python3 -B experiments/inspect_global_receive_mask.py \
  --apk "$global_appgallery_apk" --output "$lab/client-receive-mask.bin"
uv run --project prototype --locked python -B experiments/local_world.py \
  --state "$lab/world.sqlite3" --allow-registration --port 8061 \
  --tls-cert "$world_chain" --tls-key "$world_key" \
  --game-port 3345 --game-scene "$lab/etherblade.json" \
  --game-send-mask-file "$lab/client-receive-mask.bin"
```

Направить обе сетевые колонки локального списка миров на `10.0.2.2:3345`. После `POST /accounts` и `POST /session` выполнить `POST /game/tickets` с токеном сессии и пустым JSON-объектом. Билет действует до 120 секунд и погашается при первом подключении. Для диагностической сборки записать его в `UserAccount` лабораторного профиля перед запуском. Рабочий игровой сокет сохраняется после создания роли. В журнале видны `game_login_accepted`, `game_role_created` или `game_role_selected`, `game_scene_assigned` и `game_scene_acknowledged`. Следующий шаг для обычного запуска — форма выбора мира и локального входа с передачей билета в APK. [Локальный API](local-prototype.md#регистрация-и-вход).

## Случайное имя и импорт пресета в исходном Global

8 декабря на Windows Android 14 проверили штатную гостевую сессию Global AppGallery `1.799.0 (17990)`, EN, ASTC 3715, `[98S] US-098 Conquest`. Установленный APK совпал по SHA-256 с исходной копией AppGallery. Для прогона использован отдельный `emulator-5584` с Google SwiftShader. [Контрольные суммы сборок](offline-verification.md#контроль-входов-выпускного-профиля) · [#34](https://github.com/CPiracy/PWMobile/issues/34)

В пустом слоте выбрали Human → Blademaster и второй пресет. Форма `Your Name` открылась с именем `LaceyAmie`. Первое касание кубика дало `MargoLiza`, второе — `LeaArline`. В прежнем лабораторном прогоне кубик показал `Feature closed`. Доступность подтверждена в исходном мире. Локальный прогон описан ниже. [Первое имя](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/random-first.png) · [Повторная генерация](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/random-second.png) · [Лабораторный результат](#тестовый-запуск-без-ответа-wpsdk)

После отмены формы нажали **Save**. Редактор подтвердил запись пресета в альбом. Изменили `Hue` с 359 на 0 и прочитали сохранённый пресет через **Scan Code → Album**. `Hue` вернулся к 359. Вторым контролем выбрали другую причёску. Повторный импорт из того же файла восстановил исходную модель волос и выбранную ячейку. Роль не создавали. Полная матрица профессий и пола, создание роли из пресета и проверка отказа генератора в целевом мире остаются в приёмке. [Сохранение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/preset-saved.png) · [Изменённая модель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/hair-changed.png) · [Восстановленная модель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/hair-restored.png)

### Случайные имена по TCP

В AppGallery Global 17990 окно выбора профессии `RoleCreateWindow.OnEnable`
(`0x37CC094`) запрашивает пустой `12293`. Ответ `11972` несёт два списка
имён в полях 1 и 2 и флаг доступности в поле 3. Сериализатор расположен по
`0x41F2750`, а `UpdateRandomNameList` (`0x3C0F768`) обновляет флаг и списки
на клиенте. Кубик расходует кандидатов из выбранного списка.

20 декабря на RTX проверен [локальный источник имён](../prototype/config/scenario.md#select-the-character-name-dictionary).
В обновлениях CDN таблица найдена для CN, ES, GER и KR. На каждой из четырёх
таблиц сервер дважды выдал по два списка из восьми разных предложений.
Клиент теста создал роль из одного предложения и получил назначение карты.
Для EN таблицы в этом наборе нет. Способ сочетания групп задан сервером,
распределение имён и порядок полов в оригинале отдельно не проверены.

Локальный сервер до входа выбранной роли возвращает собственные
предложения, исключая занятые имена без учёта регистра. Запрос не создаёт
роль и не резервирует имена. TCP-тест проверил оба списка, создание роли
из предложенного имени и отказ для запроса с полями либо из активной роли.
Штатный показ предложения и повторное нажатие кубика на локальном сервере
подтверждены ниже. [TCP-тест](../prototype/tests/game/test_global_game.py) · [Вход #11](https://github.com/CPiracy/PWMobile/issues/11)

#### Приёмка кубика в Global

11 декабря в локальном Global AppGallery 17990 / ASTC 3715 игрок выбрал
Human → Blademaster и открыл форму **Your Name**. Два нажатия кубика
сменили `AlderDune` на `BayVale`, затем на `AlderLake`. На пустой `12293`
клиент получил один `11972` с двумя списками по восемь имён. Отдельных
запросов при нажатии кубика не было.

`10004` передал выбранное `AlderLake` и 45 параметров внешности.
Ответ `10005` подтвердил создание. После перезапуска локального мира
и выдачи нового билета селектор снова показал AlderLake. Роль 1 повторно
вошла в сцену 592. SQLite сохранила одну роль с этим именем.
Остальные сочетания класса и пола и отказы остаются в приёмке.

[Форма с предложенным именем](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/name11-20261211/name-form-generated-candidate.png) ·
[Селектор после перезапуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/name11-20261211/character-selector.png) ·
[Трасса создания и повторного входа](screenshots/native-entry/name11-20261211/acceptance.ndjson) ·
[#11](https://github.com/CPiracy/PWMobile/issues/11)

### Создание роли из импортированного пресета на стенде

8 декабря 2026 года в Windows Global AppGallery 17990 / ASTC 3715 на локальном сервере `ff21b34` выбрали свободный второй слот и второй пресет Human Blademaster. После **Save** редактор подтвердил запись файла в альбом. Другой вариант волос и Hue 0 изменили модель и выделенную ячейку. **Scan Code → Album** восстановил первоначальную причёску, её ячейку и Hue 359. [Сохранение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-preset-20261208/saved.png) · [Изменение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-preset-20261208/changed.png) · [Импорт](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-preset-20261208/restored.png)

Два отдельных нажатия кубика имени вернули локальное сообщение `Feature closed`. В этом состоянии форма сохранила пустое поле. В том же окне указали синтетическое имя PresetProbe. Сервер создал одну роль Human Blademaster с 45 значениями внешности. После **Settings → Characters** второй слот показал её ожидаемую причёску. Повторный **Enter** подтвердил тот же ID и неизменный хэш внешности в SQLite. Успешные случайные предложения имени сняты выше на исходном Conquest. Остальные сочетания профессии и пола остаются в приёмке. [Кубик](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-preset-20261208/dice-closed.png) · [Роль в списке](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-preset-20261208/role-list.png) · [Состояние и события](screenshots/role-editor-34/local-preset-20261208/observations.json) · [#34](https://github.com/CPiracy/PWMobile/issues/34)

### Матрица импорта пресетов на локальном стенде

9 декабря в Global AppGallery 17990 / ASTC 3715 проверили 29 видимых сочетаний 15 профессий и пола. Новые проверки прошли на одном изолированном Windows AVD с синтетическим аккаунтом. Результат Human Blademaster M взят из предыдущего прогона создания роли на стенде.

| Раса | Сочетания | Восстановили проверенные параметры |
|---|---:|---:|
| Human | 7 | 6 |
| Winged Elf | 6 | 6 |
| Earthguard | 8 | 8 |
| Untamed | 8 | 8 |

После **Save** меняли причёску или цвет, затем выбирали свежий снимок через **Scan Code → Album → Pictures**. У Wizard M оба проверенных пресета оставили изменённые значения. Для второго пресета приложение показало `No QR code identified`. Wizard F тем же способом восстановила исходный цвет `26/97/0`. У Barbarian M ползунок **Head size** в **Humanoid Form → Body** вернулся к исходной позиции. [Полная матрица значений](screenshots/role-editor-34/local-matrix-20261209/matrix.json) · [Ошибка Wizard M](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-matrix-20261209/wizard-m-import-early.png) · [Восстановление Wizard F](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-matrix-20261209/wizard-f-restored.png) · [Ползунок Barbarian M](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-matrix-20261209/barbarian-m-restored.png) · [#34](https://github.com/CPiracy/PWMobile/issues/34)

Локальный ZXing прочитал по одному корректному QR в сохранённых образцах Wizard M и Wizard F. Оба файла с расширением `.jpg` имеют сигнатуру PNG и размер 960×540. Причину отказа штатного импорта Wizard M предстоит установить.

#### Повторный импорт одиночного файла

В повторном прогоне каталог Pictures содержал один снимок. У Wizard M штатное сохранение показало `30/97/22`. После изменения на `269/67/77` штатный импорт оставил `269/67/77` и для исходного `.jpg`, и для тех же байтов под `.png`. У обоих вариантов совпал SHA-256 `4d20f9abdea15dc17c1450e50d9452805715d80845e9ee3eee8f82f8dd277669`. Wizard F в тех же условиях восстановила `26/97/0`. [Один файл](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-followup-20261209/wizard-m-picker.png) · [Wizard M после JPG](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-followup-20261209/wizard-m-after.png) · [Wizard M после PNG](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-followup-20261209/wizard-m-png-after.png) · [Контроль Wizard F](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-followup-20261209/wizard-f-after.png)

Для Barbarian M из **Beast Form → Body → Skin color** сохранили `36/93/3`, затем выставили `269/67/77` и выбрали единственный снимок в Album. Импорт открыл **Humanoid Form**, а после возврата в **Beast Form** восстановились `36/93/3` и положения маркеров. Все числа в этом разделе обозначают `Hue / Brightness / Saturability`. Критерий всей матрицы остаётся открытым из-за Wizard M. [Изменённая палитра Beast Form](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-followup-20261209/barbarian-beast-changed.png) · [Восстановленная палитра](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/local-followup-20261209/barbarian-beast-restored.png)

### Свежий ручной пресет Wizard M

9 декабря 2026 года в Global AppGallery 17990 / ASTC 3715 проверили ещё один штатный экспорт Wizard M. В редакторе вручную выбрали длинную причёску и задали цвет `135 / 80 / 50` по полям Hue, Brightness и Saturability. После Save выбрали короткую причёску и задали `267 / 68 / 69`. Через Scan Code → Album → Pictures клиент загрузил единственный сохранённый снимок и вернул длинную причёску, её ячейку и точные `135 / 80 / 50`. [Перед Save](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/wizard-m-fresh-20261209/export-a.png) · [После изменения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/wizard-m-fresh-20261209/altered-b.png) · [Выбор снимка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/wizard-m-fresh-20261209/album-one.png) · [Восстановленная модель](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/role-editor-34/wizard-m-fresh-20261209/restored-a.png)

Штатный файл сохранил имя, расширение и содержимое. SHA-256 совпал при чтении из гостя до и после импорта. С новым прогоном подтверждены 29 из 29 видимых сочетаний профессии и пола. Два сохранённых отказа Wizard M относятся к отдельным входным состояниям. Причина этих отказов остаётся открытой. [Сверка файлов и значений](screenshots/role-editor-34/wizard-m-fresh-20261209/result.json) · [Матрица и прежние отказы](#матрица-импорта-пресетов-на-локальном-стенде) · [#34](https://github.com/CPiracy/PWMobile/issues/34)

## Контроль первого входа в Etherblade

Для Global JD EN ASTC 3715 строка `SceneClass_JD[11]` задаёт открытый Etherblade (`Type=1`, `SceneResource=23`, `SceneRuleID=0`, `CopySceneID=0`). Координаты `Entry_x/y/z` равны `206.42 / 323.463 / 201`. Это значения из клиентской таблицы. Сохранённый журнал штатного входа содержит имя Etherblade, а числовые класс и экземпляр в нём отсутствуют. [Ресурсы сцены](world-data.md#карта-проверенной-ветки), [штатный вход](global-runtime.md#контроль-игрового-соединения).

В замыкании двух корневых Unity-бандлов прочитаны все 28 зависимостей. Для 10 файлов проверена CRC из APK, для 15 файлов Sub и 3 файлов Puffer сверены размер и MD5. Отдельно по индексу проверены 64 записи с префиксом `zc_jianxiancheng_block_` и `Map/Zc_jianxiancheng.poles`. Навигационный файл разбирается до конца как POLE v2 с сеткой 800 × 800. Проверка файлов подтверждает их наличие и целостность. [Формат POLE](navigation.md).

| Шаг приёмки | Условие в Global 1.799.0 |
|---|---|
| Локальная сессия и персонаж | С чистого состояния зарегистрировать аккаунт на своём сервере, войти, создать персонажа и получить того же персонажа после повторного входа. Зафиксировать игровое соединение клиента с локальным адресом |
| Назначение карты | `GC_ENTER_SCENE` (10954) проверяет класс по `0x58CF578` и записывает XYZ и ID своего объекта на `0x58CF748–0x58CF7A8`. `UpdateSceneInst` читает экземпляр по `0x3D66FE4`. Проверить фактические класс и экземпляр в клиенте и отрисовку карты |
| Создание своего объекта | `GC_CREATE_PLAYER` (12507) читает `_CHARBASEATTR`. На `0x58BC210–0x58BC244` проверяются наличие этого объекта, его `serverId` и `sceneClass`. На повторном входе APK показал LabPath и отправил подтверждение сцены. Отображение проверено для одной профессии и пола. Синхронизация игровых атрибутов остаётся открытой |
| Первое движение | После действия игрока `Obj_MainPlayer.SyncPosToServer` на `0x5535948` посылает `CG_MOVE` (13032) с XYZ, `ismoving` и текущим `serialid`. Проверить обработку движения и сохранение новой позиции у той же локальной роли. Входящий `GC_MOVE` (11542) пропускает свой объект на `0x58F1AEC` |

4 декабря сохранённая роль `LabTrail` вошла в класс сцены 11, экземпляр 1. После первоначальной догрузки геометрии APK показал площадку, мини-карту и название Etherblade. UI показал `Report In` из клиентских данных. Срабатывание задания требуется проверить на сервере.

Отдельный прогон в 03:33–03:36 по Москве зарегистрировал второй локальный аккаунт, вернул пустой список ролей и создал `LabPath` непосредственно из конструктора APK. После подтверждения имени сервер сохранил роль и 45 параметров внешности. APK загрузил Etherblade и прислал `CG_ENTER_SCENE_OK` в том же соединении. Проверки двух реальных APK в одной сцене остаются открытыми.

С лабораторной скоростью `4.0` реальный клиент отправил `CG_MOVE`, а SQLite сохранила `203.03029 / 323.16000 / 199.72285`. После перезапуска сервиса APK вернулся на ту же позицию. Добавленный серверный heartbeat удержал сокет после прежнего разрыва на 39-й секунде. Новый ввод через 97 секунд прошёл по тому же соединению. Значение скорости служит для проверки транспорта. Калибровка требует данных исходной игры.

В 04:15 по Москве повторный вход LabPath с сохранённой внешностью показал тело, лицо, волосы и портрет. Та же модель видна при выборе персонажа, в `Stats` и `Bag`. После движения сервер записал `203.08792 / 323.16000 / 200.05573`. Открытая из HUD карта показала округлённые `203 / 323 / 200`. В Android Emulator остались визуальные ограничения GLSL для окружения. Ошибка даты в `FunctionButtonController.UpdateCotBroadcastBtn` исчезла с локальным `OpenZhibo=0`. [Поля модели](network.md#поля-внешности), [проверки интерфейса](ui-acceptance.md).

## Выход из Archosaur City

Проверен локальный маршрут из экземпляра класса 12 в Etherblade класса 11. В отдельной копии профиля Archosaur City задан `"exit_to": 11`. Проверенный профиль Etherblade загружается следующим аргументом `--game-extra-scene`. Пример использует доступные локальные файлы POLE и обычные параметры TLS и игрового listener.

```sh
--game-scene "$lab/archosaur.json" --game-extra-scene "$lab/etherblade.json"
```

| Событие | Подтверждение |
|---|---|
| `Leave → Confirm` | APK отправил пустой `CG_LEAVE_COPYSCENE` (10449). Сервер выбрал цель из профиля текущей сцены |
| Переход | По тому же соединению ушли `GC_ENTER_SCENE` (10954) и `GC_CREATE_PLAYER` (12507) с классом 11 и точкой Etherblade `206.42 / 323.463 / 201` |
| Подтверждение | APK прислал `CG_ENTER_SCENE_OK` (10276), поле `isOK=1`. Затем показал Etherblade, персонажа и площадку |
| Движение | После перехода приняты восемь позиций. В базе сохранены класс 11 и точка `205.268 / 323.200 / 199.614` |
| Повторный запуск | После перезапуска игрового порта и холодного открытия APK та же роль вошла в класс 11 на сохранённые координаты |

Сервер сохраняет класс, положение и подпись поверхности одной записью. До положительного подтверждения сцены входящие координаты не записываются при включённых дополнительных профилях. Прогон подтверждает возврат из настроенного экземпляра. Выбор входа через экран активностей, граничные условия допуска и групповые экземпляры ещё требуют реализации и проверки.

## Проверка с отключённой сетью издателя

Оба клиента запущены с сохранёнными предвходовыми кэшами, Global 3715 и RU 3561, в Android Emulator без внешнего маршрута IPv4 или IPv6. Контрольный запрос из Android на локальный `/healthz` дал HTTP 200. После вступительного ролика обе сборки запросили `UpdateResPackage/ResVersion.txt` со своего CDN. В обоих журналах есть `gameResReqBegin`, затем `gameResReqError` и `Cannot connect to destination host`. Игровых TCP-подключений в журнале локального приёмника нет. Для повторения нужно ждать завершения стартового видео или появления события запроса. В обоих APK продолжительность `CG_FIRST.mp4` составляет 129,45 секунды. [Воспроизведение стенда](local-lab.md#воспроизведение).

В контрольном запуске RU с маршрутом только к `cdn-pwm.infiplay.com:443` и исходным TLS получены `gameResReqSuccess` и `gameGetServerListSuccess`. Клиент запрашивал `Android_XScolla.txt`. Службы аккаунтов и игровые адреса в этом опыте не использовались. Это воспроизводит на RU шаги, ранее измеренные на Global.

Доступность маршрута сверялась по базовым веткам ARM64 из этих APK. В сохранённых ASTC-патчах 3715 и 3561 прямых замен проверенных методов выбора мира и сетевой обвязки нет. Использование косвенных вызовов в штатном сеансе остаётся открытой проверкой. Официальное руководство RU описывает сетевой вход и выбор мира из списка. [Сверка IFix](android-release-study.md#сохранённые-обновления-ifix), [руководство первых шагов](https://infiplay.com/forum/thread/view?id=3709&page=1).

## Региональный отказ Guest на RTX

12 декабря на выделенном Android AVD на RTX установлен исходный
AppGallery Global 17990 с SHA-256
`409f17d5aa2b43285eb32d8d66dfb24ff4d125d8b8e640b597f84258a99fbaf9`.
При штатном запуске клиент обновил ASTC до 3718. Кнопка **Guest**
вернула **Your region is not supported. (20024247)** до выбора или
создания роли. Доступность из других окружений этим результатом
не определяется. В этом прогоне невозможно было сравнить штатные
серверные ответы внутри игрового мира.
[Предыдущий подтверждённый гостевой вход](#случайное-имя-и-импорт-пресета-в-исходном-global)

### Повторный вход на ноутбуке 12 декабря

В Windows AVD `PWMOriginalGuest34` тот же исходный APK после обновления
до ASTC 3718 открыл мир `[98S] US-098 Conquest` с сохранённым гостевым
профилем. После Start и предупреждения об отсутствии HMS Core открылись
три роли. Выбранная роль уровня 9 дважды вошла в Etherblade, в том числе
после остановки процесса и отказа в доступе к микрофону.
[Проверка в чате](voice-chat.md#настройка-party-после-перезапуска).

На RTX выбор Guest на форме входа давал региональный отказ. На ноутбуке
клиент использовал предыдущий вход автоматически. Условия различаются
и сетью, и состоянием профиля. Регистрация нового Guest на ноутбуке
не проверялась. Однозначно связать отказ с IP по этим запускам нельзя.

### Холодный запуск на ноутбуке без сети

После двух входов в Conquest на том же Windows AVD запустили клиент без
сети. В 23:08:33 МСК [загрузка на 0%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-boot-1212/offwin4.png)
предлагала проверить соединение или перезапустить игру. Включили обратно
сотовые данные и Wi-Fi. В 23:10:54 в том же процессе 9285 всё ещё были
[0% и прежняя ошибка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-boot-1212/offwin7.png). К этому
моменту в Android снова были маршруты IPv4 и IPv6. После остановки
приложения и запуска с сетью процесс 9843 дошёл до
[объявлений Global](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-boot-1212/onlineagain.png).

Остановка на 0% повторилась на двух хостах. Ранее сохранённый гостевой
вход на ноутбуке не помог возобновить загрузку. В этом состоянии на кадрах нет кнопки Retry.
Для сравнения ниже приведён случай потери сети уже внутри мира.

### Чистый профиль Google Play без сети

13 декабря 2026 года, Windows, Android 14 Google APIs, временный PWMPlay13
без аккаунта. SHA-256 исходного Global 1.799.0 (252) и двух установленных
OBB совпали с [эталонами Google Play](clients.md). Уведомления отклонены.
Время указано по Москве.

| Время | PID | Наблюдение |
|---|---:|---|
| 00:13:28 | 4451 | После запуска в режиме полёта [ошибка соединения на 0%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/play-1213/offline.png), клиент предлагает проверить сеть или перезапустить игру |
| 00:13:47 | 4451 | Android подтвердил доступность сети, на экране прежнее сообщение |
| 00:16:01 | 4451 | [Через 134 секунды](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/play-1213/restored.png) по-прежнему 0%. На трёх кадрах SHA-256 RGB-области `[210,470,735,534)` начинается с `70663f450d4105ff` |
| 00:19:54 | 6758 | После остановки приложения и запуска с сетью [приглашение скачать 76 011 КБ на 30%](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/play-1213/restarted.png) |

На этих кадрах нет Retry. Кнопки Cancel и OK относятся к загрузке
ресурсов. Приёмку повтора первоначального входа по кнопке в [#11](https://github.com/CPiracy/PWMobile/issues/11)
оставили открытой. На этом профиле загрузку не подтверждали.

### Потеря сети в мире на Conquest

12 декабря, Windows Android 14, Global 17990 / ASTC 3718, PID 5617.
В Etherblade открыта [Bag перед короткими разрывами](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/manualpre.png).
На тестовом AVD отключали Wi-Fi и мобильные данные, включали режим полёта,
затем возвращали прежние настройки. Время МСК по сохранению кадров.

| Проба | Наблюдения |
|---|---|
| Долгий разрыв, без нажатий | В 22:55:22 [Retry(13)](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/lost7.png), в 22:56:24 [Retry(12)](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/lost68.png). После возврата сети в 22:56:37 виден [Reconnecting](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/rest12.png), в 22:57:03 открыта [Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/rest37.png) |
| Короткий разрыв, без нажатий | В 22:57:50 виден [Retry(10)](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/return1.png), в 22:58:13 снова открыта [Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/aftershort2.png) |
| Короткий разрыв, касание Retry во время отсчёта | В 22:58:38 [Retry(10)](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/handreturn.png). В 22:58:48, уже после касания, виден [Retry(1)](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/handdone.png). В 22:59:01 открыта [Bag](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/guest-loss-1212/handlater.png) |

Сетка инвентаря (x от 522 до 824, y от 126 до 427 включительно)
на всех трёх итоговых кадрах совпала пиксель в пиксель с контрольным
кадром в 22:57:23. Этот кадр снят после долгого разрыва и до двух коротких.
Для долгого разрыва можно сравнить только восстановленные экраны.
Та же роль, 17/40 ячеек, Mirage Stone ×4.
Без касаний клиент восстанавливал экран. Немедленная реакция на ручной
повтор во время отсчёта не подтверждена. Координаты и серверное состояние
по кадрам сумки неизвестны. Это ориентир для [#11](https://github.com/CPiracy/PWMobile/issues/11).
Диалог после входа в мир не подтверждает [Retry на этапе инициализации](#что-проверяет-retry).

## Разрыв при загрузке роли в Local Lab

9 декабря 2026 года Global AppGallery 17990 / ASTC 3715 запустился на Windows WHPX со SwiftShader. Две попытки входа с просроченными билетами закончились отказом сервера и общим окном ошибки подключения. Свежий лабораторный билет позволил войти ролью EntryRowan в Celestial Vale `93/1`. Короткий штатный шаг сохранил координаты `256,04556 / 300,39001 / 278,53070`. [Ошибка при просрочке](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-load-loss-20261209/expired-ticket-ui.png) · [Снимок перед разрывом](screenshots/native-entry/entry-load-loss-20261209/before-loss.state.json)

Затем игрок вернулся к списку ролей и выбрал ту же роль. После назначения сцены `10954` и до подтверждения несколько следующих кадров сервер удерживал для контроля. Локальный процесс остановили. Клиент показал сначала 50%, затем 51%. Через 136 секунд кнопка Retry ещё отсутствовала. Сохранённое состояние роли при остановке совпало с состоянием до разрыва. [Перед остановкой](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-load-loss-20261209/during-loading.png) · [Экран после разрыва](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-load-loss-20261209/after-loss-120s.png) · [Снимок после разрыва](screenshots/native-entry/entry-load-loss-20261209/after-loss.state.json)

После перезапуска того же локального сервера и APK вход со свежим диагностическим билетом вернул ту же роль, сцену и точную позицию. Точка в игровом меню округлена до `256 / 300 / 278`. Для этого контроля время жизни свежего билета увеличено до 1800 секунд. Автоматический Retry и прочие варианты отказа из [#11](https://github.com/CPiracy/PWMobile/issues/11) остаются открыты. [Выбор роли](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-load-loss-20261209/recovered-role.png) · [Точка в игре](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-load-loss-20261209/recovered-map.png) · [Проверка состояния](screenshots/native-entry/entry-load-loss-20261209/recovered.state.json) · [События](screenshots/native-entry/entry-load-loss-20261209/entry-events.ndjson)

### Недоступный мир и отказ во входе

12 декабря 2026 года, Global 17990 / ASTC 3715, Android 14, EntryLaneA,
960×540. Выбран Local Lab. Проверка [#11](https://github.com/CPiracy/PWMobile/issues/11)
выполнена на отдельной копии состояния без смены профиля Android.

| Действие | Сервер | Экран |
|---|---|---|
| Остановить копию мира, нажать Start | Процесс завершён, новых событий входа нет | [Предложение проверить сеть](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-feedback-20261212/offline-late.png) |
| Запустить тот же мир, закрыть окно через Confirm и снова нажать Start | В 19:20:52 МСК записан один `game_login_rejected` | То же сообщение [через 6 с](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-feedback-20261212/online-6.png) и [на следующем кадре](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-feedback-20261212/online-late.png) |

В трёх PNG совпадают байты области текста (Pillow, `convert("L")`,
`crop((311, 246, 648, 326))`, начало SHA-256 `636ee8c3690a`).
В отдельной попытке после отказа [видна только кнопка Confirm](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-entry/entry-feedback-20261212/rejection.png).
Единичный кадр без текста не позволяет установить причину.

Повтор дошёл до сервера. Событие отказа само по себе не подтверждает
истечение срока билета. Успешное возвращение к роли в этой серии не проверено.
Для повторного измерения недоступности нужно контролировать завершение процесса.
При снятии одного проброса на этом стенде журнал всё ещё фиксировал попытку входа.

## Штатный вход RU 1.781.3

Свежий INFIPLAY APK на Android 14 с ревизией 3561 успешно сверил ресурсы и получил список миров. В полной панели `Способы входа` показаны Infiplay, Яндекс, Mail.ru, Facebook, Google и VK ID. Гостевого входа в панели не было. Форма Infiplay содержит поля почты и пароля и восстановление доступа. Руководство издателя для PWM описывает регистрацию через сайт игры как недоступную для новых игроков. [Руководство INFIPLAY](https://infiplay.com/forum/thread/view?id=3709&page=1).

Вызванная из клиента форма Яндекс ID предлагает телефон для регистрации либо вход существующего пользователя по логину. У Яндекса есть отдельная форма регистрации с внешней почтой. Код дошёл до созданного для опыта ящика и был принят. После заполнения имени и пароля сервис дважды вернул ошибку на шаге завершения регистрации. Вход по тому же адресу снова открыл создание аккаунта и запросил код. Для игрового сравнения RU остаётся использовать действующий аккаунт через один из штатных провайдеров. [Регистрация с внешней почтой](https://www.yandex.ru/support/id/ru/authorization/lite), [провайдер тестового ящика](https://mail.tm/).

## Ранее сохранённые клиенты

У локальных старых APK RU 1.265.1 и Global 1.581.0 в `resources.arsc` задан `conf/serverlist/Android_ZS.txt`. У обоих `isEnableDebugMode=0` и `isEnableUpdate=1`. В оглавлениях обоих APK нет отдельного файла списка миров и четырёх основных пакетов, отсутствующих в свежих каталогах. Оригинальный пакет Windows остаётся недоступен для исследования. Steam по-прежнему показывает статус снятия из магазина. [Уже проверенный способ получения Windows-сборки](clients.md#windows--steam), [карточка Steam](https://store.steampowered.com/app/2715240/).
