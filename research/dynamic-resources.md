# Динамически используемые ресурсы Android

Проверены Global 1.799.0, RU 1.781.3 и CN 1.818.0. Сопоставлены имена файлов и зависимости из `assets/ResData/ResData`, таблицы из `assets/ResData/common/table.data`, пути в установочных APK и три индекса обновления каждого издания. Вызываемые методы RU и Global проверены в ARM64 IL2CPP коде. У CN исследованы DEX, нативный SDK и встроенные таблицы, а его индексы получены при штатном запуске на физическом Android. [Загруженные пакеты](cdn-resources.md).

| Проверка | RU | Global | CN |
|---|---:|---:|---:|
| Имена Unity, покрытые APK и доступными индексами | 32 996 / 32 996 | 33 366 / 33 366 | 33 314 / 33 314 |
| Ссылки Unity на зависимости | 87 129 | 90 851 | 66 715 |
| Уникальные цели зависимостей без источника в APK или индексах | 0 | 0 | 0 |
| Файлы из JD и HJ `PufferFilesSetting`, включая `.poles` | 366 из 366 | 376 из 376 | 382 из 382 |
| Именованные ролики `Cutscene` в базовом APK, JD / HJ | 397 / 397 | 407 / 403 | 414 / 414 |

Пути Puffer сверены после удаления служебного префикса `ResData/sub_ResData/`. У RU 281 бандл относится к `PufUpdate.info` и 85 файлов `.poles` к `SubUpdate.info`. У Global разбивка 286 и 90. Служебная строка `PufUpdate.info` есть в обеих табличных разновидностях всех трёх клиентов и учитывается отдельно от файлов ресурсов.

## RU и Global

| Что запускает обращение | Проверенный маршрут | Где находится файл |
|---|---|---|
| Переход на карту | `GameManager.<LoadGameScene>.MoveNext` → `GetSceneResourceByID` → `SceneABLoader.LoadSceneBundleSync` или `AssetManagerEx.LoadSceneAsyncEx` | `SceneABLoader.LoadBundleSync` перебирает локальные Sub/Puf и основной путь. Зависимости берутся из Unity-манифеста |
| Движение по большой карте | `SceneBlockManager.InitSceneBlockInfo` читает `SceneBlockArea`, `SceneBlockInfo` и `SceneResource`. `UpdateLoadSceneBlock` по позиции игрока и профилю производительности выбирает строку `GetScenebyIndex` и вызывает `LoadBlockSceneAsync` | `SubUpdate.info` и `PufUpdate.info` содержат пакеты блоков, включая варианты качества |
| Навигация в новой сцене | `GameManager.LoadPolesDataForNewScene` читает `SceneResource.ScenePolesInfo` и `SceneBlockInfo.GetScenePolesInfobyIndex`. `BlockPolesAsyncInfo.LoadPolesSingle` вызывает `PolesDataHelper.ReadPolesFromFile` | Для явных ссылок двух JD-таблиц найдены все 128 файлов RU и 130 Global в `SubUpdate.info` |
| Ролик или сценка по событию | `MisEvent.ProcessClientMisEvent` → `MisEventTrigger` → `MisBehavior` → `CutsceneManager` или `StoryPlayerController`. Серверные `GC_CUTSCENE_PLAY` и `GC_QTE_PLAY` передают ID, которым клиент выбирает таблицу и ресурс | Все именованные `Cutscene` из базовых JD и HJ имеют `cutscene/<имя>.data` в APK |
| Загрузка бандла, который ранее докачали | `AssetLoader.LoadBundleSync` вызывает `RemoteBundleManager.IsRemoteBundle` и `BundleTaskUnit.LoadFromDownload` | `IsRemoteBundle` проверяет `File.Exists` под `ResDownloadPath`, затем `RemoteBundleManager.LoadAsset` читает файл `AssetBundle.LoadFromFile` |

Основные RVA, в порядке Global / RU. `LoadGameScene.MoveNext` — `0x5895484` / `0x564FEE8`, `SceneABLoader.LoadBundleSync` — `0x5897EB0` / `0x565220C`, `UpdateLoadSceneBlock` — `0x3E098F8` / `0x3C6A328`, `LoadPolesDataForNewScene` — `0x5891BB0` / `0x564C350`, `RemoteBundleManager.LoadAsset` — `0x5880C20` / `0x563610C`. `SlateManager.PlayCutscene` (`0x5899F4C` / `0x56542A8`) передаёт поле `Tab_Cutscene.m_Name` (`+0x48`) в `AssetManager.LoadCutScene`.

### Проверенные сцены и подземелья

| Сцена | Путь геометрии | Файл навигации |
|---|---|---|
| `38`, квест `7515` | `SceneResource=23`, 28 бандлов в замыкании Global | `SceneBlockInfo` → `Map/Zc_Jiyucheng.poles` |
| `93`, квест `470` | Тот же `SceneResource=23` | `SceneBlockInfo` → `Map/yw_xinshoucun.poles` |
| `5`, `CopyScene=2`, `SceneRuleID=93` | `scene/single/fb_qingyizhong_single.data`, Sub | `Map/Fb_qingyizhong.poles`, Sub |
| `36`, `CopyScene=9`, `SceneRuleID=96` | `scene/single/fb_fushuangcheng_single.data`, Puf | `Map/Fb_fushuangcheng.poles`, Sub |

Тела файлов обеих проверенных копий подземелий и двух сюжетных `.poles` сверены по размеру и MD5 в обеих локализациях. Геометрические пакеты одного имени различаются между RU и Global. Сюжетные `.poles` совпадают, у них заголовок `POLE`, версия 2 и сетка 800 × 800 с шагом 0,5. Global `PolesDataHelper.ReadPolesFromFile` по `0x3D70940` читает этот формат. Его используют `CalculatePath` (`0x3D6C678`) и `CheckPosCollide` (`0x3D6E610`).

Таблицы `SceneMonster` и `SceneEvent` в обеих базовых сборках пусты. Обработчик `GC_CREATE_NPC` по `0x58BB680` / `0x568AF30` создаёт объект из данных сообщения. `COPYSCENE_NAVIGATION` обновляет маршрут, `COPYSCENE_PROGRESS` передаёт состояние подземелья. Для воспроизведения прохождения понадобятся правила активации, состав спавнов и последовательность этих событий.

### Три имени блоков без файла

В `SceneBlockArea_JD` всех трёх APK совпадают три значения вне Unity-манифеста. В Global и RU прослежена базовая ветка `GetBlockFullPath` (`0x3E09810` / `0x3C6A240`) и дальнейшее построение пути в `SceneABLoader`. При `loadLowScene` перед `.data` добавляется `_low`.

| Значение в таблице | `SceneResource` | Вхождений в одном APK | Итоговое имя под `scene/block/` |
|---|---:|---:|---|
| `_Block_0` | 63 | 14 | `_block_0.data` |
| `_Block_0_B` | 63 | 44 | `_block_0_b.data` |
| `_Block__B` | 23 | 12 | `_block__b.data` |

Шесть путей с учётом `_low` отсутствуют в APK, Unity-манифестах и индексах обеих редакций. 36 запросов `HEAD` по точным путям Update/Sub/Puf ASTC вернули HTTP 404. `_Block__B` относится к классам сцен 592 и 653. Его слоты 22–23 могут отфильтровываться профилем устройства. Для `_Block_0` и части `_Block_0_B` такого условия в базовой ветке нет. Влияние на отображение или прохождение при движении по этим сценам требует игрового прогона.

### Ссылки квестов

У `7515` и `7516` есть ссылки на триггеры в `MisBase`, а одноимённых строк `MisEventTrigger` в текущих RU и Global нет. В базовом `MisEvent.ProcessClientMisEvent` (`0x5495AA4` / `0x52563E0`) проверка пустого результата останавливает обработку события. У `2535`, `2595` и `2610` действие `PLAY_TV` ссылается на отсутствующую строку `Cutscene[226]`. У `4704` отсутствует `MisBehavior[740]`. Опубликованные Update-каталоги содержат `MisBase_JD.txt` с теми же ссылками и не содержат замен `MisEventTrigger`, `MisBehavior` и `Cutscene`. Это проверенные пробелы в табличных ссылках. Фактическое влияние этих веток на прохождение игры ещё предстоит измерить.

В TSV у квеста `2` указан `ScriptID=1075`. В скомпилированном `Tab_MisBase` обеих сборок поля `ScriptID` нет. Подтверждённый вызов клиентских событий использует `EventTriggerID`. Загрузка отдельного файла для `1075` в этой ветке не обнаружена.

В `FirstLoginAirBattleCopyScene.OnCutSceneStartHideLoadingUI` есть вызов `Utils.PlayCG` с `CG_XINSHOU.mp4`. В Global (`0x2B51F18`) и RU (`0x2AA6108`) `PlayCG` завершает обработку до запуска плеера, если имя не содержит ни одного `LoginCGList.VideoPath`. В JD, HJ и всех шести опубликованных языковых таблицах Global разрешён только `CG_FIRST`, и он есть в обоих APK. CN содержит оба файла и обе строки в JD/HJ. Этот путь использует локальный MP4 через `Handheld.PlayFullScreenMovie` в проверенной ARM64 ветке.

### Другие каналы

Прямые вызовы двух `DownloadHelper.StartDownload` пришли из `UpdateHelper`, `SubPackUpdateHelper` и `PufferUpdateController`. В тестовом журнале запуска Global каталоги и файлы Sub запрашивались с того же игрового CDN. В `GameManager.InitInjectFix` есть загрузка `Assembly-CSharp.patch.bytes` через `PatchManager.Load`. Этот файл входит в `Update.info` и сохранён для обеих редакций. Содержимое актуальных патчей и их влияние на перечисленные ветки отдельно не установлены. [О формате InjectFix](https://github.com/Tencent/InjectFix/blob/master/Doc/quick_start.md).

`LoginData.InitServerList` умеет переопределять `PlayerPreferenceData.CDNIP` из списка миров. В сохранённых публичных списках обеих редакций соответствующего маркера нет. Проверенные `GC_MISSION_*` и `GC_ENTER_SCENE` передают ID, состояния или параметры. В этих обработчиках не найден путь загрузки отдельного файла карты или квеста.

Отдельный путь HTTP используется `UIPreview` для интерфейсного видео. Global `GetUrl` (`0x3347694`) сочетает имя `Preview_YYJL` из `Tab_Preview[20001]` с одним из 15 `PreviewSuffix` из `Tab_ProfessionConfigMix`. Шесть обновлённых языковых таблиц Global сохраняют то же имя и тип. В CN те же 15 суффиксов и имя подтверждаются таблицами, а хост и формат `.mp4` видны в метаданных. В RU таблицы Preview JD/HJ пусты и замены в Update-каталоге нет. Все 30 точных файлов Global и CN получены с HTTP 200 и проверены по структуре MP4 и SHA-256. Шесть пар совпадают по SHA-256 между изданиями. [Пример Global](https://patch.playperfectworld.com/1799/res_zs/skilleffectpreview/Preview_YYJL_wuxia.mp4), [пример CN](https://image.wmsj.qq.com/preview/Preview_YYJL_wuxia.mp4).

## CN

У CN 1 275 Unity-пакетов отсутствуют в APK. В их числе 1 262 бандла карт и 13 общих бандлов. `SubUpdate.info` даёт 986 отсутствующих путей, `PufUpdate.info` даёт 289. Обе таблицы Puffer перечисляют 195 блоков, 91 одиночную сцену, 93 файла `.poles` и три общих бандла. Все 382 указаны в штатном индексе Puffer. Среди 66 715 ссылок Unity на зависимости нет неизвестных ID или непокрытых целей. [Выгрузка и контрольные суммы CN](cdn-resources.md#cn-18180).

Для `SceneResource[12]` имя `Fb_fushuangcheng_Single` связано с записью Puffer 21, а навигация с записью 99. Для `SceneResource[109]` бандл Puffer 360 и навигация 361 соответствуют `fb_3vs3_Single`. В CN APK есть базовые таблицы `MisBase` (3 707 строк JD), `MisDialog` (15 975) и `CopyScene` (703). В строке CN `MisBase` перед массивами находится дополнительное поле `int32 m_TravellerId`. Проверены все ID и точный конец объектов в JD и HJ. Те же отсутствующие `MisEventTrigger[7515]`, `MisEventTrigger[7516]`, `Cutscene[226]` и `MisBehavior[740]` воспроизводятся в CN. [Проверка поля и разбор квестовых веток](quest-runtime.md).

В `classes2.dex` цепочка `GetDolphinUpdateUrl` (`0x2D925C`) и `GetPufferUpdateUrl` (`0x2D9368`) связывает загрузчики с рабочими Tencent GCloud хостами и каналами. В `libgcloud.so` есть `PufferManagerDownloadFile` (`0x41E940`), `DownloadBatchDir` (`0x41EB50`) и `DownloadBatchList` (`0x41EBDC`). После штатного входа клиент загрузил архив Dolphin 1701 и пакет Puffer. [Загрузка после входа](cn-startup.md#после-входа-через-wechat), [Dolphin](https://intl.gcloud.tencent.com/pages/products/dolphin.html), [Puffer](https://intl.gcloud.tencent.com/pages/products/puffer.html).

## Как повторить сверку

В окружении с UnityPy 1.25.2 передать исходный APK и каталог с его индексами. Для CN использовать временный каталог, в котором `Update.info` из корня снимка лежит в `UpdateResPackage`, а `SubUpdate.info` и `PufUpdate.info` лежат в `SubResPackage` и `PufResPackage`. Скрипт проверяет ID и полное потребление обеих таблиц Puffer. В отчёте отдельно видны ссылки Unity и имена из Puffer, которые не нашли источник.

```sh
python experiments/inspect_bundle_coverage.py /path/to/Global.apk --cdn '/path/to/Ресурсы CDN ASTC'
python experiments/inspect_bundle_coverage.py /path/to/CN.apk --cdn /path/to/cn-index-layout
```

Сопоставление индексов проверяет доступность пакетов и их зависимостей. Использование ресурсов при прохождении проверяется в чистой игровой сессии с переходами между блоками, сюжетными роликами и входом в подземелья из Puffer.
