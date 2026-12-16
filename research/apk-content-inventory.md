# Инвентаризация игровых данных Global APK

Проверен оригинальный `Global-AppGallery-C102114333.apk`, Global 1.799.0 (17990), SHA-256 `409f17d5aa2b43285eb32d8d66dfb24ff4d125d8b8e640b597f84258a99fbaf9`. Встроенный каталог прочитан в JD и HJ. Опубликованные строки отдельно проверены по кэшу Global ASTC 3715 JD для EN, ES, FR, GER, KR, PT и CN. Доступность функций в выбранном мире, значения серверных параметров и успешность сценариев измеряются в игровом прогоне. [Матрица проверок](apk-content-coverage.md).

## Что перечислено целиком

| Источник | Наблюдение |
| --- | --- |
| `assets/ResData/common/table.data`, Unity container | 1 283 семейства, 2 566 объектов JD и HJ. В 2 558 объектах сверены длина массива ID и дублирующий счётчик. Всего прочитано 1 960 365 ID. У восьми объектов после имени сразу заканчиваются байты. Это по два варианта четырёх таблиц `ArmyInfiniteDreamlandAffixGroup`, `ArmyInfiniteDreamlandLayerAffix`, `InfiniteDreamlandAffixGroup` и `InfiniteDreamlandLayerAffix`, помеченные `name_only`. |
| `assets/ResData/ResData` и содержимое ZIP | 33 366 имён в `AssetBundleManifest`, у 32 094 есть совпадающий путь под `assets/ResData/`. В APK 2 509 путей `.data` с сегментом `/ui/prefab/`. Во втором столбце выгрузки манифеста указан физически присутствующий путь. |
| ARM64 IL2CPP, `MessageID` | 1 454 `CG` и 1 628 `GC`. Для всех сообщений найдены классы тел, у всех `CG` есть свой `_PAK`, у всех `GC` — `_Handler.ReceivePacket` с RVA. Номера уникальны в границах этой сборки. |
| `UIInfo..cctor` `0x3A14E7C` | 1 043 нативных регистрации `UIPathData`, у 1 030 прямое совпадение `bundle[/child].data` в APK. В расширенном списке сохранены 13 регистраций без такого прямого пути. |
| Наш игровой TCP, снимок `48ad850` | Принимал 7 игровых `CG` и посылал 9 `GC`. Heartbeat имеет отдельные кадры. Это подсчёт веток исходника. [Диспетчер](../prototype/src/pwm/game/global_game.py), [приёмка интерфейса](ui-acceptance.md) |

| Семейство | Встроенная таблица | Идентификаторы JD | Идентификаторы HJ |
| --- | --- | ---: | ---: |
| Предметы и описания | `CommonItem`, `CommonItemTips` | 107 887, 66 442 | 106 302, 65 065 |
| Экипировка | `EquipAttr` | 76 069 | 76 069 |
| Умения и эффекты | `SkillXmlBase`, `BuffXmlData` | 4 628, 12 002 | 4 628, 12 002 |
| Задания и диалоги | `MisBase`, `MisDialog` | 3 667, 15 825 | 3 354, 15 825 |
| NPC и сцены | `NpcAttr`, `SceneClass`, `CopyScene` | 15 365, 2 461, 693 | 15 365, 2 460, 693 |
| Прогрессия | `LevelUp` | 799 | 119 |

`MisBase` в проверенном JD-кэше содержит 17 разных значений `MisType` и 48 значений `LogicType`, `CommonItem` — 1 788 комбинаций `ClassID/SubClassID/ThirdClassID`, `SkillXmlBase` — 25 значений `TargetType`. Список ID позволяет строить проверки для всех применимых типов и веток. [Ветки квестов](quest-runtime.md), [покрытие подземелий](dungeon-coverage.md).

## Связи с действиями клиента

| Действие | Точный якорь в APK | Наблюдаемое сообщение |
| --- | --- | --- |
| Сортировка | `assets/ResData/ui/prefab/knapsack/knapsack.data`, объект `Neaten`, `KnapsackWindow.OnClickNeatenOK` `0x32BF8EC` | `CG_NEATEN_ITEMPACK` 10562. Запрос также зафиксирован в APK. |
| Предмет, подбор, экипировка | `item/itemtips.data`, `ItemTipsController.OnClickUseItem`, `Obj_DropItem.SendDropItem`, `ItemPromptController.OnClickSendEquipItemPacket`, `EquipTipsButton.OnClickUnEquip` | `CG_USE_ITEM` 10894, `CG_ASK_PICKUP_ITEM` 10483, `CG_EQUIP_ITEM` 11816, `CG_UNEQUIP_ITEM` 10657. |
| Умения | `mainbaseui/skillbarroot.data`, `SkillBarControllerNew.UseSkill1` `0x313DFF4`, `Obj_MainPlayer.StartSkillWithManager` `0x557B704`, `SkillViewTipInfo.OnClickLevelUp` | `CG_SKILL_USE` 12890, `CG_SKILL_LEVEL_UP` 11967. |
| Задание | `mission/missioninfo.data`, `MisMainInfo.BottonAbandon` вызывает `DoAbandon` и `MissionManager.MisAbandon`. Кнопка с внутренним именем `Acept` привязана к `BottonGoahead`, который открывает отслеживание. Принятие и сдача идут через `DialogController.ShowMissionUI` и `MissionManager`. | `CG_MISSION_ACCEPT` 11257, `CG_MISSION_COMMIT` 12895, `CG_MISSION_ABANDON` 12918. |
| Товары и группа | `FirmBuy.OnPaySuccess`, `FirmSell.DoSellClick`, `StallData.SystemTradeBuy/Sell`, `TeamPlatformItem.OnApplicationTeam` `0x35DC484` | `CG_SYSTEMTRADE_BUY` 11219, `CG_SYSTEMTRADE_SELL` 11363, `CG_REQ_TEAM_JOIN` 10058. |
| Чат | `assets/ResData/ui/prefab/chat/chatroot.data`, `ChatFrameController`, `CG_CHAT_PAK`, `GC_CHAT_Handler` | Общий `CG_CHAT` 10879 и `GC_CHAT` 12560. Доставка именно в мировой канал требует живого прогона. |
| Прокачка | `ManualLevelUp.OnClickLevelUp` `0x33D9ED0` сверяет `Tab_LevelUp.ExpNeed`. `Obj_Char.UpdateBroadcastAttr` применяет уровень по `0x5505460`. | `CG_PLAYER_LEVELUP_MANUAL` 10381, `GC_BROADCAST_ATTR` 10716 поле 20 `Level`, `GC_SYN_ATTR` 12432 поле 9 `CurExp`. `GC_GET_EXP` 11468 показывает уведомление. Ответ 11262 управляет подтверждением и уведомлением. |

Разбор зарегистрированных обработчиков и привязок кнопок подтверждает перечисленные статические ветки. Значения и визуальный исход работы своего сервера фиксируются в [приёмке APK](ui-acceptance.md).

## Локализация

Проверены 13 таблиц в каждой из семи локалей, 91 файл с совпадающими размером и MD5 из сохранённого `UpdateResPackage/Update.info`. Проверка читает указанные игровые текстовые поля, игнорируя служебные `Desc` и `Des`. Результаты для английского кэша ниже.

| Поле опубликованной таблицы | Результат |
| --- | --- |
| `CommonItem.Name` | 211 строк с символами Han из 107 931. Пример ID `260955`. |
| `CommonItemTips.Tips` | 6 строк с символами Han из 66 486. |
| `SkillXmlBase.Name` | Из 4 628 строк пусты 22, символов Han нет. |
| `MisDictionary.Name`, `MainUIDec`, `TraceText*`, `ProgressText*`, `MisDialog.Content` | Символов Han в выбранных полях нет. Некоторые поля отслеживания пусты. |
| `TitleData.TitleName` и `TitleDesc` | По 52 поля с символами Han из 995. |
| `RechargeNew.ProductName` | 77 полей с символами Han из 190. |
| `UsableItem.Name` | 21 691 поле с символами Han из 21 907. Роль этого поля в видимом интерфейсе требует проверки отдельно от `CommonItem.Name`. |

Маркеры `缺字典` и `ClientDictionary ERROR` в выбранных полях ни одной из семи локалей не обнаружены. В локальном отчёте сохраняются ID и поля кандидатов. Чтобы считать строку дефектом отображения, нужно подтвердить, что её выбирает активный потребитель в APK. [Словарь характеристик и диагностический маркер Puffer](client-properties.md).

## Воспроизведение

Инвентаризация использует Python 3.11+, UnityPy и `dump.cs` из того же APK. Для аудита текстов нужен сохранённый каталог `UpdateResPackage` с его `Update.info`. [Получение дампа](../experiments/README.md#опыт-01-карта-типов-и-методов-из-android-apk), [каталог CDN](cdn-resources.md).

```sh
python3 experiments/inspect_apk_content.py --apk "$PWM_APK" --types "$PWM_TYPES" \
  --coverage research/apk-content-coverage.md --output-dir "$PWM_AUDIT"
python3 experiments/audit_content_labels.py --update-package "$PWM_UPDATE_PACKAGE" \
  --locale EN --locale ES --locale FR --locale GER --locale KR --locale PT --locale CN \
  --findings "$PWM_AUDIT/locale-findings.tsv" > "$PWM_AUDIT/localization-summary.json"
```

`tables.tsv` содержит имена, пути, ID объектов, размеры индексов и привязки к приёмке, `row-identifiers.tsv.gz` — все прочитанные ID, `messages.tsv` — исходные CG/GC и строки приёмки. `resources-in-apk.tsv`, `unity-manifest.tsv` и `sources.json` фиксируют пути и контрольные суммы. Пустое `coverage_checks` сохраняет элемент в очереди разбора. Единица приёмки — воспроизводимое действие игрока. Число найденных сообщений и таблиц показывает размер инвентаризации, а готовность определяется результатами сценариев.
