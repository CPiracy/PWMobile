# Журнал дефектов и снимки Global

Кадры относятся к проверкам Global 1.799.0 с ASTC 3715, если в строке не указана другая среда. В таблице отмечен результат каждой конкретной проверки. Открытые сценарии учитываются в [общей приёмке](self-hosted-acceptance.md).

| Симптом и воспроизведение | Причина и исправление | Кадры |
|---|---|---|
| `Notice → Retry` до формы аккаунта в изолированном AppGallery | В штатной ветке входа требуется `GetConfigBean` из WPSDK. Для локального стенда подтверждён путь через тестовый список миров и одноразовый билет собственного HTTPS API. Пользовательскую форму входа ещё предстоит подключить | [Retry](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/notice-retry.png), [локальный вход](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/local-start.png). [Исследование](client-entry.md#что-проверяет-retry) |
| `Failed to connect` после имени персонажа | Одноразовый приёмник закрывал сокет сразу после `GC_CREATE_ROLE_RET`. Постоянный игровой TCP хранит роль, отправляет `10954` и `12507` и держит сеанс после создания с heartbeat. APK прошёл создание и вход в Etherblade | [Ошибка в конструкторе](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/role-connect-before.png), [первый игровой мир](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/role-enter-after.png). [События входа](client-entry.md#контроль-первого-входа-в-etherblade) |
| `Failed to connect` после долгой загрузки при нажатии `START` на стенде | Лабораторный билет истёк до игрового подключения. Со свежим билетом и нажатием сразу после загрузки APK вошёл в Etherblade. В пользовательском запуске билет предстоит получать непосредственно перед передачей клиенту | [Отказ после ожидания](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/ticket-expired.png), [вход после повторного запуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/role-enter-after.png). [Срок билета и порядок входа](client-entry.md#постоянный-локальный-вход) |
| В `Stats` видны волосы, тело отсутствует. Модель отсутствовала и на карте | Исправлены параметры модели, ID данных профессии, визуальные маркеры и повторная выдача внешности в списке ролей. В APK LabPath виден на карте, в `Stats` и при повторном входе | [Модель до](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/model-before.png), [модель после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/stats-after.png). [Поля внешности](network.md#поля-внешности) |
| У LabTrail на экране выбора видны тело и одежда, голова отсутствует | Исправление нормализует поля штатной модели и внешности при выдаче списка ролей и при входе в мир. Повторный запуск Global 1.799.0 с сохранённым LabTrail показал голову и тело на выборе, в Etherblade, Stats и Bag | [Присланный кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/role-selection-head-before.png), [исправление модели](https://github.com/CPiracy/PWMobile/commit/d40064cf34f45b1c2258a0f8bae8498dcd473040) |
| `Error: 缺字典` и шаблонные числа `999` в `Details` | Сервер стал отвечать `10333` на запрос `12356` и отправлять `12432` при входе. Английский словарь проверен по MD5. В APK появились английские подписи и сохранённые значения. Формулы боевых параметров ещё требуют проверки | [До](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/stats-before.png), [после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/stats-after.png). [Аудит Stats](ui-acceptance.md) |
| `Luck = 999` после восстановления остальных характеристик | Добавлены хранение `luck` и явное нулевое значение в `10333` и `12432`. Регрессия покрывает чтение и переподключение. В APK у LabPath отображается `0` | [Luck до](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/luck-before.png), [Luck после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/stats-after.png). [Фикс 619e402](https://github.com/CPiracy/PWMobile/commit/619e402) |
| AppGallery предупреждает об отсутствии HMS Core | Предупреждение вызывает SDK Huawei. В AppGallery на стенде `OK` позволял продолжить вход. Исторический контроль штатного Google Play на телефоне прошёл этот этап без предупреждения. Приёмка собственной сборки для пользователей открыта | [Предупреждение](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/hms-warning.png). [Разница каналов](client-entry.md#тестовый-запуск-без-ответа-wpsdk) |
| Чёрный пол в Archosaur City класса 12 | `Entry_y=100.04` помещала роль под видимой площадкой. Нижний слой `300.01` сохранял тот же симптом. Проверенный вход на верхнем слое `353.06` отрисовал пол. Пеший профиль сохраняет связь с этим слоем, а позиция старого профиля восстанавливается на подтверждённой точке | [Чёрный пол](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/archosaur-before.png), [кадр после перезапуска](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/archosaur-after.png), [после движения](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/archosaur-walk.png). [Замеры](navigation.md#высота-входа-в-archosaur-city) |
| `Confirm` закрывал диалог `Leave`, персонаж оставался в Archosaur City | Игровой обработчик пропускал `10449`. Добавлен переход на цель из профиля. APK получил класс 11, вышел в Etherblade и сохранил движение в новой сцене | [Роль осталась в экземпляре](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/leave-before.png), [Etherblade после выхода](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/leave-after.png). [Обмен и результаты](client-entry.md#выход-из-archosaur-city) |
| Чёрная поверхность на штатном AppGallery у `Guide` | Открыто. Для этого места требуется восстановить фазу и координаты входа и повторить сравнение | [Штатный APK](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/terrain-official.png). [Журнал ландшафта](progress.md) |
| Два одинаковых окна на Windows, пустой просмотрщик WSLg | Оба зеркала обращались к `emulator-5592`. Остановлен только просмотрщик WSL. Процесс Android сохранился, управление осталось в нативном окне `PWMobile-Windows` | [Рабочее окно](screenshots/bugs/windows-native.jpg) |
| Пустая серая панель под `>>>` | Это второй уровень отладочного меню. Подпись формируется из активной телеметрии. Удержание по прямоугольнику открыло зарегистрированные пункты | [До второго нажатия](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/debug-menu/second-button.png), [открытое меню](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/debug-menu/main.png). [Разбор](debug-menu.md#как-открыть) |
| `返回` отладочной панели активировала карту под кнопкой | В живом прогоне отладочное меню вернулось на верхний уровень, а игровой HUD открыл карту. Для устранения требуется проверка обработки касаний у наложенной панели. Текущий обход — закрыть карту отдельным нажатием | [Оба эффекта в одном кадре](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/debug-menu-click-through.png) |
| `Error: 缺字典` в тестовом окне Puffer | Причина подтверждена. Все девять подписей хранят китайский текст в prefab с `mUseDicTable=0`. Переключатель `切换UILabel显示` убрал маркеры в APK и вернул исходные подписи. Для английских подписей нужно подключить словарь с подходящими ключами | [До](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/debug-menu/puffer-debug-marker.png), [после](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/debug-menu/puffer-original-labels.png). [Аудит](client-properties.md#что-показывает-puffertestwin) |
| Кнопка `Shader Lod 400` расходится с диспетчером | Статически установлено расхождение в одном пробеле. Живой контроль и исправление пункта открыты | [Кнопка в меню](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/debug-menu/performance-tests.png). [Адреса и результаты](debug-menu.md#подменю) |

Сортировка в пустой сумке отправила `10562`, для которого пока нет обработчика. В тестовой копии при `105/105` EXP клиент показал заполненную шкалу и сохранил второй уровень. Эти прогоны входят в [открытые сценарии интерфейса](ui-acceptance.md). [Пустая сумка](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/bag-sort-empty.png), [шкала EXP](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/xp-threshold.png).

Для сбоя есть кадр симптома, если он сохранился, либо подтверждённое состояние после исправления. Каталог содержит снимки интерфейса и подписи к ним.

## Пополнение и отображение Stats

На локальном стенде включение через `12229` tag 36 открывает Recharge. Пустой `10792` запрашивает видимость, `10289` tag 1 её подтверждает. Клиент читает строки из `RechargeNew`. При штатной покупке `12151` несёт продукт и количество, а положительный `12175` обычного SKU запускает `PlatformHelper.MakePay → doSdk`. Для проверки покупки нужен подтверждённый локальный маршрут до зачисления.

В Windows Global 17990 / ASTC 3715 профиль с `--game-recharge-catalog` открыл правую вкладку Recharge рядом с Mall. В ней видны восемь пакетов от 60 до 6 000 Gold Ingots с ценами из APK. Список просмотрен в локальном мире на SwiftShader. Пакеты оставлены без выбора, а проверка оплаты и зачисления ведётся в #19. [Каталог](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/mall/windows-recharge-catalog.png) · [Результат входа](screenshots/mall/recharge-and-mall-reentry.json)

| Наблюдение | Причина и открытая проверка |
| --- | --- |
| Кнопка пополнения показала `The feature is not available yet.` | `RechargeWindow.OpenRechargeWindow` проверяет `PlayerData.IsOpenRecharge` на `0x3A7F998` и при выключенном флаге выводит ключ 6660. Флаг устанавливает `GC_SYNC_RECHARGE_DATA` (12229) из поля 36 `openrecharge`. В обработчике ARM64 чтение видно по `0x597F0AC`, в сериализаторе ключ `A0 02` записывается по `0x459E5C4–0x459E5D0`. Локальный сервер пока не посылает этот пакет. Необходимо проверить остальные кнопки отдельно, по их веткам доступности. [Сообщение в APK](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/recharge-unavailable.png), [сценарий `PW-RECHARGE`](apk-content-coverage.md#реестр-проверок). |
| Подсказка Share перекрывает модель, маленькая кнопка Share пересекает Spouse | Большая подсказка видна на том же месте в сохранённой штатной сессии Global. Маленькая кнопка — `Btn_ContractShare` внутри `OtherAttrItem04`. Пакет `assets/ResData/ui/prefab/roleview/shuxing.data` совпадает побайтно в штатном и лабораторном APK, SHA-256 `a2a92ebdebde8428087b84ab8d2eedf88b791f45468956d5e5a9ae57ec92ed88`. Размещение относится к клиентской разметке. Условие видимости маленькой кнопки при `Spouse = N/A` требует отдельной проверки серверного состояния. [Окно на локальном APK](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/bugs/stats-other-share.png). |

### Кнопка договора в строке Spouse

В Global 17990 `Btn_ContractShare` активна в исходной разметке, а её
`UIButton` вызывает `RoleInfoLogic.OnClickContract` (`0x3403AD8`). Метод
открывает `MarriageContractWindow` с типом 1, если `PlayerData.HasMarraige`
(`0x3C48058`) видит GUID партнёра, отличный от `ulong.MaxValue`.
Фактическое меню Share вызывается отдельной кнопкой уже внутри договора.

Для модели партнёра окно читает профессию и внешность. При выбранном
`--game-partnership-snapshots` сервер передаёт их в полях 9 и 8 снимка
`12003`. TCP-тест проверяет обе роли с разными профессиями и значениями
внешности после рестарта, постороннюю роль и пустой снимок после разрыва.
Приёмка в APK должна отдельно проверить вид кнопки при `N/A`, отрисовку
обоих персонажей и открытие меню Share. [Сценарий отношений](https://github.com/CPiracy/PWMobile/issues/9) · [TCP-тест](../prototype/tests/game/test_global_game.py)

#### Видимость кнопок Spouse и Share

10 декабря Global AppGallery 17990 / ASTC 3715 открыл **Stats → Other** на
изолированном стенде RTX. Использовался текущий авторский профиль
`--game-partnership-snapshots`.

| Состояние | Результат в APK |
| --- | --- |
| `Spouse = N/A` | Малая кнопка в строке Spouse видна. Нажатие показывает `No marriage certificate to be shared. Get married first.` |
| Принятое партнёрство | В строке Spouse показано имя второй роли. Малая кнопка открывает Marriage License с именами и моделями обоих персонажей. |
| Внутренняя Share в Marriage License | Кнопка видна. После нажатия показано `This feature is not available yet.` |
| Повторный вход LabSpouseA | Имя LabSpouseB, обе модели и реакция внутренней Share сохранились. |

Принятие партнёрства прошло через авторский HTTP двумя тестовыми аккаунтами.
После ответа внутренней Share клиент оставлял договор открытым. Договор
до исправления показывал дату `1/1/1970`. Ранг 0 и обмен фотографией
остаются отдельными сценариями.

Обработчик `OpenShareChoose` проверяет `IsOpenShareFunc` для типа 22,
`OpenShareMarriageContractBigPhoto`. Значение приходит как bool в поле 667
`GC_SYNC_GAMECONFIG`. Сериализатор Global 17990 пишет ключ `D8 29`, а
обработчик `0x595544C` передаёт поле в настройку клиента. Авторский профиль
этого поля не передавал.

Гость `emulator-5694`, OpenGL ES 3.0 SwiftShader 4.0.0.1.

[Строка N/A](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-share/unmarried.png) ·
[Отказ без договора](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-share/no-certificate.png) ·
[Договор двух ролей](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-share/contract.png) ·
[Ответ внутренней Share](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-share/share-unavailable.png) ·
[Договор после повторного входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-share/reentry.png) ·
[#9](https://github.com/CPiracy/PWMobile/issues/9)

#### Сохранение договора в альбом

11 декабря Global AppGallery 17990 / ASTC 3715 открыл **Stats → Other →
Spouse → Share** в изолированном Android. Сервер запущен с
`--game-partnership-share` и отправил `12035[667]=1`. Роли сохранили
принятое партнёрство между двумя запусками стенда. Сначала проверили
технический диагностический ответ, затем повторили с флагом сервера
и наблюдателем, который только читал исходящую конфигурацию.

В обоих запусках клиент показал предпросмотр с двумя именами и моделями.
**Save Album** создала новый файл в `/sdcard/Pictures`. В прогоне с
флагом это PNG RGB 1333×750 размером 857298 байт, хотя Android-клиент
назвал файл с расширением `.jpg`. SHA-256 образца
`7311970ecb60a6759bbdcff0ab5e2295d7e12f845d29138bf621bd8df21f4bcc`.
Доступ наружу на стенде был закрыт. Доставка по каналам Facebook, VK
и Instagram остаётся вне прогона.

TCP-тест проверяет наличие поля только при явном включении настроек Share
и отправку снимка партнёрства при входе.
[Предпросмотр и Save Album](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261211-album/preview.png) ·
[TCP-тест](../prototype/tests/game/test_global_game.py)

#### Дата Marriage License после принятия партнёрства

Сервер сохраняет Unix-время принятия в той же транзакции, что и смену
статуса связи, при согласии через TCP или HTTP. Для действующего договора
с известной датой он передаёт обоим партнёрам одно сохранённое значение
в полях 3 `MarryTime` и 14 `LastMarryTime` снимка `12003`. Ранее сохранённые
связи с неизвестной датой получают снимок без этих полей.

Проверка Global 17990 на RTX показала, что одного `MarryTime` достаточно
для счётчика дней, а подпись даты всё ещё показывает `1/1/1970`.
`MarriageContractWindow.Refresh` читает `LastMarryTime` в `0x31B520C`,
преобразует его в дату в `0x31B5238` и задаёт текст в `0x31B5388`.
Сериализатор `GC_MARRIAGE_SYNC` пишет поле 14 как `UInt64`.

На той же SQLite финальный сервер отправил `1796903296` в обоих полях.
Клиент показал `Married on 12/10/2026` и `0 d` в `Europe/Moscow`
после перезапуска сервера и после **Settings → Characters → Enter**.
Дата в английском интерфейсе означает 10 декабря. TCP-тест проверяет
одинаковое время для обеих ролей после повторного входа и отсутствие
обоих полей у связи без сохранённого времени.

[До исправления](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-date/without-last-marry-time.png) ·
[Дата после перезапуска сервера](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-date/after-restart.png) ·
[Дата после повторного входа](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/partnership/rtx-20261210-date/after-reentry.png) ·
[#60](https://github.com/CPiracy/PWMobile/issues/60)

## Дефекты повторной приёмки

| Наблюдение | Проверка и состояние |
|---|---|
| Чёрная поверхность на нескольких классах | На 25 точках дефект виден рядом с персонажем после подтверждения сцены. У мест с измеренной ходьбой POLE подтверждает поверхность на принятой высоте. В контроле ASTC сбой воспроизведён на SwiftShader. На Mesa земля появилась в проблемных точках. [Сравнение в APK](terrain-rendering.md#сравнение-в-живом-apk) [Реестр и кадры](map-acceptance.md#расширенный-прогон-точек-назначения) |
| Ошибки словаря и `999` в HUD The Harshlands | Видны в классе 800 после закрытия обучения. Требуется воспроизвести начальное состояние матча и сопоставить поля состава, счёта и отчёта. [Кадр 800](screenshots/map-acceptance/800-cleared.png) |
| Исключение при открытии квеста 105 и две модели возле Guide | Исправлены длины `DoneFlag` и записи целей. APK показал цель, диалог и сдачу. У существующего клиентского `ClientNpc[3714]` требуется сверить назначение со спавном серверного объекта. [Источник и кадры](quest-runtime.md#локальный-цикл-global) |
| При открытии чата показано предупреждение о рамке | Текст отправляется и доставляется. Условие запроса и состояние владения рамкой ещё нужно установить. [Кадр](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/world-chat/frame-notice.png), [проверка доставки](world-chat.md) |
