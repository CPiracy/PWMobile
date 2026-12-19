# Вход в мир: расследование launchscene и программа разбора APK

Статус: **активное исследование**. Приоритет — вход в мир. Упаковка в один APK
выделена в отдельную задачу и делается после успешного входа.

Текущая база (решение пользователя, 19.12): **AppGallery** —
`work/morphe-r12/global-listener5.apk` (AG, EMBED=0, все ассеты встроены
издателем, без `unity_obb_guid`). Это снимает переменную «правильно ли мы
встроили OBB»: на AG лаба тоже не входит в мир, значит дело не в встраивании.
GP-embedded (listener9) снят с диагностики; возвращаться к нему только для
финальной упаковки после успешного входа на AG.

Связанные документы: [morphe-auth-integration.md](morphe-auth-integration.md)
(история патча и прошлые гипотезы), [clients.md](clients.md) (состав пакетов),
[cdn-resources.md](cdn-resources.md) (Sub/Puf и индексы),
[client-entry.md](client-entry.md) и [network.md](network.md) (адреса методов).

## Разделение задач

1. **Вход в мир (приоритет).** Пока не получится войти — работаем на
   **AppGallery-базе** (`Global-AppGallery-C102114333.apk`), потому что она тоже
   не входит в мир в лабе, и это «чистый» single-APK без внешних OBB. GP-база
   с OBB — отдельная ветка, не смешивать.
2. **Объединение в один APK (после входа).** Финальный layout как у AppGallery:
   встроенный patch-набор, без `scene/`, без внешних OBB, < 4 ГБ.

Решение пользователя: декомпиляция логики из обоих APK предпочтительнее любых
прогонов эмулятора. Для живых прогонов звать пользователя — он быстрее нажимает
кнопки. Эмулятор использовать только для того, что нельзя получить офлайн.

## Подтверждённые находки (19.12, эта сессия)

1. **AppGallery-APK == patch OBB один-в-один.** В AG 32095 файлов
   `assets/ResData/`, 7 каталогов: `effect` (16422), `model` (12734),
   `ui` (2488), `cutscene` (412), `local` (25), `common` (13) + индекс
   `assets/ResData/ResData`. [clients.md](clients.md): 32881 из 32882 записей
   `patch.obb` совпадают с AG по пути/размеру/CRC. **Каталога `scene/` в AG нет
   вообще**, файлов с `single` в имени — 0. Единственный `launch`-файл —
   `ui/prefab/loadgameatlas/launchloadingwindow.data`.
2. **Индекс `assets/ResData/ResData` — UnityFS-бандл (magic `UnityFS\0`,
   1 128 691 байт), байт-в-байт одинаков в AG и в lab-APK listener9.** Не он
   причина расхождения. Внутри — сжатая таблица имён (фрагменты
   `single/fb_zhonghundengta_`, `scene/fb_bangpail`, `pyscenecommon`); литерал
   `scene/single` встречается 0 раз (имена хранятся сжатыми/фрагментами).
3. **`launchscene.data` отсутствует везде:**
   - AG и patch OBB — нет;
   - main OBB `scene/single` — 34 файла, все `fb_*/jy_*/empty_*/kf_*/zc_*`,
     `launchscene` среди них **нет**;
   - скачанный кэш оригинала `work/stock-state/` — `PufResPackage` ~200 файлов
     `scene/single`, `launchscene` нет; `find … -iname '*launchscene*'` пуст;
   - индексы CDN, литералы il2cpp, 2566 таблиц `table.data` — нет (прошлые
     сессии, см. morphe-auth-integration.md).
4. **EMBED=3 был обречён по построению.** Встраивали `scene/single` из main OBB,
   но запрашиваемого `launchscene.data` в этом наборе нет. listener9 (run 1 и
   run 2) упал на той же ошибке — закономерно. Ветка EMBED=3 закрыта.
5. **Оригинал этот бандл не запрашивает.** В `work/stock-capture.log` нет
   `Load Scene Bundle Error`, в кэше нет файла. При этом оригинал переживает
   **нефатальные** отказы `common/deps_scene_block.data` и
   `common/deps_scene_single.data` (их тоже нет ни в одном пакете) — падает
   обратно на скачанные Sub/Puf и входит в мир. Фатален только `launchscene`
   (`Load Scene Bundle Error` → SIGABRT в `GC_ENTER_SCENE_Handler`).
6. **GP и AG: одинаковый `global-metadata.dat`** (тот же C#-код и литералы),
   **разные ARM64 ELF**. Но разница мала: `libil2cpp.so` GP=124 166 072 vs
   AG=124 166 104 (**32 байта**), `libunity.so` (19 380 600) и `libmain.so`
   (6744) одинакового размера. Значит поведение задаётся **состоянием/конфигом**,
   а не принципиально разной компиляцией. Строки `launchscene` в метаданных нет
   (45 case-insensitive попаданий — все класс `LaunchSceneLogic`).
7. **Unity-сцены движка** (`assets/bin/Data/globalgamemanagers`):
   `LaunchScene.unity`, `LoginScene_do.unity`, `GameScene.unity`,
   `TransitionScene.unity`, `ARSceneGyro.unity`. В `sharedassets0` есть
   `LaunchSceneSettings`. Мир рендерится в `GameScene`, геометрия — из
   AssetBundle `scene/single/*.data` / `scene/block/*.data`.
8. **guid-файлы:** GP-база имеет `assets/bin/Data/unity_app_guid` (36 Б) **и**
   `assets/unity_obb_guid` (36 Б); AG — **только** `unity_app_guid`. Morphe при
   патче вырезает `unity_obb_guid` → любой Morphe-APK в embedded-режиме.
9. **Наш `GC_ENTER_SCENE` шлёт только class_id/instance/координаты**
   (`scene_message` в `prototype/src/pwm/game/global_game.py`, f1..f8), имени
   сцены/ресурса нет. Сцены 11, 12, 600 дают одинаковый запрос `launchscene` →
   это клиентский базовый/fallback-бандл, не зависит от scene id и не от сервера.
10. **IFix-хотфиксы.** Игра грузит `ResData/IFix/Assembly-CSharp.patch.bytes`
    с CDN (в кэше оригинала есть, в AG-APK не встроен).
    `experiments/inspect_ifix_metadata.py` уже проверяет `GC_ENTER_SCENE_Handler`,
    `SceneABLoader`, `SceneData`, `LaunchSceneLogic`, `ActiveSceneLogic`,
    `GameSceneLogic`. **Логика загрузки сцен может патчиться на лету** — при
    разборе учитывать и базовый il2cpp-код, и IFix-патч.

## Опровергнутые гипотезы / поправки к старым документам

- **«Недостающие бандлы — дельта AppGallery-пакета, где они встроены»**
  (morphe-auth-integration.md, «Вход в мир: корневая причина» и «Следующие
  шаги», п.2) — **не подтверждается**. AG == patch OBB, и `launchscene` там нет.
  Извлечение «дельты launchscene из AG» ничего не даст. Поправлено в старом файле.
- **EMBED=3 (встроить `scene/single` из main OBB)** — не лечит: запрашиваемого
  файла в наборе нет. Закрыто.
- Подбор «валидной сцены» (11/12/600) не помогает — запрос одинаков.

## ПРОРЫВ (19.12, декомпиляция): имя бандла — из таблицы SceneResource

Разбор `libil2cpp.so` (Il2CppDumper v6.7.46, metadata v31; дампы
`work/il2cpp/{gp,ag}-out/`, инструмент `work/il2cpp/disasm.py`) установил точный
механизм разрешения имени бандла сцены:

- `GC_ENTER_SCENE_Handler.ReceivePacket` (RVA 0x58CF224) →
  `TableManager.GetSceneClassByID(sceneclass)` → `GameManager.EnterGameScene(id)`
  → корутина `GameManager.<LoadGameScene>d__128.MoveNext` (0x5895424).
- В `MoveNext`: `sceneClass.m_SceneResource` (смещение 0x1C) →
  `TableManager.GetSceneResourceByID(resId)` → `x20 = row.m_ResName` (0x28).
  Если строка ресурса не найдена — `x20` остаётся **default-строкой** (статическое
  поле). Далее опциональный суффикс по настройкам графики и
  `SceneABLoader.LoadSceneBundleSync(x20, bIsBlockScene=false)` (0x58978C0).
- `SceneABLoader.GetAssetBundleRelativePath` (0x5897D9C) =
  `String.Format(fmt, m_SingleSceneLoadDir|m_BlockSceneLoadDir, bundleName)` →
  `scene/single/{ResName}.data`. Метод патчится через IFix (`IsPatched(0x6bd8)`).

**Данные таблицы** (`common/table.data`, декодер JD,
`work/il2cpp/read_scene_tables.py`):
- сцена **600 (и 11, 12) → SceneResource=23 → ResName=`cj_3jie_yy_Single`** →
  бандл `scene/single/cj_3jie_yy_single.data`. Этот файл **ЕСТЬ** в main OBB
  (96 449 Б) и в Sub-контенте CDN!
- **SceneResource=0 → ResName=`LaunchScene`** → `scene/single/launchscene.data`.
- сцена 1 → LoginScene, 2 → GameScene, 3 → fb_xinshoukongzhan_Single.

**Вывод:** `launchscene` — это НЕ отсутствующий бандл, а **default/fallback
(SceneResource 0)**. Лаба грузит LaunchScene вместо `cj_3jie_yy_Single`, т.е.
клиент резолвит сцену **неправильно**: либо читает `sceneclass=0`, либо
`m_SceneResource=0`, либо `GetSceneResourceByID(23)` возвращает null (таблица
SceneResource не загружена). Бандл `cj_3jie_yy_single.data` существует — EMBED=3
встраивал его, но клиент его never запрашивал (просил launchscene).

**Это меняет задачу:** не нужно искать/встраивать launchscene. Нужно понять,
почему клиент резолвит сцену в LaunchScene (res 0) вместо назначенной. Кандидаты:
- (A) клиент читает `sceneclass=0` из пакета (декодирование поля / наш encoder);
- (B) `GetSceneResourceByID(23)` → null: таблица SceneResource не загружена в лабе;
- (C) загруженный вариант таблицы (JD/HJ) даёт `m_SceneResource=0` для сцены 600;
- (D) IFix-патч перезаписывает разрешение пути/сцены.

Поля протокола `GC_ENTER_SCENE` (dump.cs 491929): f1=sceneclass, f2=sceneinst,
f3=sceneinstcount, f4=sceneactivation, f5=mainplayerserverid, f6/7/8=posX/Y/Z,
f9=createroletime, f10=isServerSeamless, f11=opendynamiclevel. Наш
`scene_message` шлёт f1=600 — маппинг совпадает. Значит (A) маловероятен, но
требует проверки живым логом. Приоритет — (B)/(C): загружена ли таблица
SceneResource в лабе и какой вариант.

### Проверка wire и дескриптора (офлайн, точно)

- Наш `scene_message` офлайн собран и декодирован
  (`work/il2cpp/check_enter_scene_wire.py`): payload
  `08d8041001180120012801359a39a1433d7bb49a43453d8a8f42`, **поле 1
  (varint) = 600**, поле 2=1, 3=1, 4=1 (activation), 5=1 (role), 6/7/8 — float
  координаты. Кодирование корректно.
- Дескриптор клиента `GC_10954` (`catalog.pb`, `COMMANDS[10954]`): поле 1 int32
  (sceneclass), 2 int32, 3 int32, 4 repeated int32, 5 int32, 6/7/8 float,
  9 int64, 10/11 int32, 12 repeated, 13 int32 — **точно совпадает** с полями
  `GC_ENTER_SCENE` в dump.cs. Маппинг верный.
- `ReceivePacket` читает `packet.m_sceneclass` (offset 0x14) →
  `GetSceneClassByID`; если null — просто `ret` (epilogue 0x58CFF4C), **без
  fallback на LaunchScene**. `EnterGameScene(packet.sceneclass)`.
- `LoadGameScene.MoveNext`: `sceneClass = GetSceneClassByID(gameSceneID)`
  (запись поля 0x28 на 0x5895E68), затем `m_SceneResource` (0x1C) →
  `GetSceneResourceByID` → `ResName`. `LoadSceneBundleSync` делает
  `String.ToLower` ('LaunchScene'→'launchscene', 'cj_3jie_yy_Single'→'cj_3jie_yy_single').
- Таблица (JD и HJ идентичны): **только сцена 0 → SceneResource=0 → LaunchScene**;
  600/11/12 → 23 → cj_3jie_yy_Single. `LaunchScene`/`GameScene`/`LoginScene`
  **не являются строковыми литералами** il2cpp (только данные таблицы res 0/1/2).

### Противоречие и уточнённые кандидаты

Офлайн вся цепочка для sceneclass=600 даёт `cj_3jie_yy_Single` (бандл существует).
Но лаба падает на `launchscene.data`. Чтобы получить `launchscene`, нужно
`GetSceneResourceByID(0)` → res 0, т.е. `m_SceneResource=0` → sceneClass=строка 0
→ **sceneclass=0 в рантайме**. Либо `GetSceneResourceByID(23)` возвращает null,
а default-строка (статическое поле 0x70DFED8) инициализирована в 'LaunchScene'
(не литерал — возможно, из таблицы res 0 при InitTable). Кандидаты:
- (A) клиент в рантайме читает **sceneclass=0** (диспетчеризация/фрейминг пакета,
  либо сервер шлёт сцену 0 раньше/вместо 600);
- (B) `GetSceneResourceByID(23)` → null: таблица SceneResource не загружена в
  лабе (или загружен вариант/обновление без строки 23), default = 'LaunchScene';
- (C) отдельная загрузка бандла LaunchScene (res 0) на этапе boot/перехода,
  не связанная с GC_ENTER_SCENE(600);
- (D) IFix-патч перезаписывает разрешение.

**Разрешить офлайн нельзя — нужны рантайм-значения.** Клиент логирует
`ClientLog.StartChangeScene(sceneclass)` (0x58CFA28) и `LogModule.Log` — живой
logcat покажет реальный sceneclass (0 или 600) и имя загружаемого бандла.
Плюс логгеры обменов Unity ↔ WPSDK (гипотеза пользователя).

## КОРНЕВАЯ ПРИЧИНА (подтверждена 19.12): неверная XOR-маска сервера

Игровой TCP-протокол обфусцирует payload большинства команд повторяющимся XOR
(`body[i] ^= mask[i % len]`). Входящий обработчик клиента
`ReceiveXorCrypto.XorDecrypt` снимает маску **фиксированной 32-байтной ASCII
константой из метаданных APK** (строковый слот `0x74DE288`). Исключения
(plaintext): `SESSION, LOGIN_RESULT, HEARTBEAT, HEARTBEAT_RESULT` — поэтому
логин работал, а masked-команды нет.

Лаб-`serve.py` хардкодил `send_mask=b"local-lesson-only"` (17 Б) вместо
клиентской константы → клиент XOR-ил своей константой поверх нашей → мусор →
protobuf не декодировал `sceneclass` → 0 → `GetSceneClassByID(0)` → res 0 →
`LaunchScene` → `scene/single/launchscene.data` (нет нигде) → SIGABRT.
Это объясняет ВСЁ: одинаковый launchscene при сценах 600/3/99999 (клиент читал
0 из-за маски, а не из-за сцены/таблиц/встраивания).

Подтверждено цепочкой: парсер клиента корректен (тег 8 → m_sceneclass 0x14);
wire корректен (поле 1=600); дескриптор совпадает; scene-swap не влиял;
`research/network.md:71` уже описывал эффект («исходящая маска клиента → класс
0; маска входящего обработчика → класс 11 и вход в сцену»).

**Фикс:** извлечена правильная маска скриптом
[`experiments/inspect_global_receive_mask.py`](../experiments/inspect_global_receive_mask.py)
(`--apk <AG APK> --output work/pwm-receive-mask.bin`, 32 Б, вне репозитория);
`serve.py` принимает её **параметром `--mask-file`** (`load_send_mask`), а не
хардкодом. Контрольный прогон — ожидается sceneclass=600 →
`cj_3jie_yy_single.data` (есть в EMBED=3) → вход в мир.
**Подтверждено (14:09):** `GC_ENTER_SCENE` → `ActiveSceneLogic:Start()` →
`game_scene_acknowledged scene 600`, процесс жив, кадра мира Tellus City
(`work/il2cpp/diag-maskfix-world.png`). Вход в мир достигнут.

Вывод: блокер входа в мир — **серверная маска**, не встраивание OBB, не таблицы,
не отсутствующий бандл и не значение сцены. Встраивание/AG-база ни при чём.

### Инструментарий масок (версионность и патч)

- [`experiments/inspect_global_receive_mask.py`](../experiments/inspect_global_receive_mask.py)
  — быстрый извлекатель inbound-маски, **версионно-зависим** (хардкод слота
  `0x74DE288` AG-сборки; на GP слот иной — `0x74DE268`).
- [`experiments/locate_global_xor_masks.py`](../experiments/locate_global_xor_masks.py)
  — версионно-независимое извлечение ключей по содержимому дампа Il2CppDumper:
  32-символьные hex-литералы; UPPERCASE = XOR-ключи (inbound `989EDC…` +
  outbound-bootstrap `C9EF44…`), lowercase = MD5-подобные дайджесты (не ключи).
  **Ограничение:** content-фильтр — fallback; точная привязка «cctor→литерал»
  по имени офлайн требует разбора il2cpp metadataUsage (массив usage-слотов
  заполняется рантаймом, в покое ptr=0) либо Ghidra-декомпиляции cctor.
- [`experiments/patch_global_xor_masks.py`](../experiments/patch_global_xor_masks.py)
  — отдельная утилита патча ключей в `global-metadata.dat` **по значению**
  (content-match, in-place, длина 32 сохраняется) с репаком APK; `--zero` даёт
  identity (plaintext). **Не подключена к Morphe/сборке** — только возможность.
- Inbound = фиксированная константа APK (`ReceiveXorCrypto.s_Key`, все сеансы).
  Outbound живой = `NetworkLogic.Session` (сессионный ключ, выдаётся сервером при
  хендшейке); в APK лежит лишь его bootstrap/default из `.cctor`. Поэтому
  «патч обеих масок» для полного plaintext потребует ещё контроля хендшейка
  (сервер может выдать нулевой сессионный ключ) — это серверная правка.
- Решение пользователя: делать **локатор** (извлечение), патч клиента пока не
  применять; маску применяет сервер (`--mask-file`).

### Проверенный протокол сессионной маски (19.12, дизассемблер + живой прогон)

Вопрос «сервер не выдаёт/не поддерживает сессионную маску и не принимает
bootstrap» проверен по коду клиента и сервера — **не подтверждается**:

- **Выдача.** Сервер шлёт `GC_SESSION` с `f1=nonce`
  (`global_game.py`: `self.nonce = secrets.randbelow(...)`, `reply(SESSION, …)`).
- **Приём клиентом.** `GC_SESSION_Handler.ReceivePacket` (RVA `0x5926BF4`):
  `Encoding.ASCII.GetBytes(packet.session.ToString())` →
  `NetworkLogic.ExecConnectCB(bytes)` → `Session = ASCII(nonce)`.
- **Отправка клиента.** `SendPacket` → `SendXorCrypto.XorEncrypt(body, len, Session)`
  (повторяющийся XOR с индекса 0 на пакет, `_Xor` RVA `0x5A4ADCC`); CRC считается
  по уже зашифрованному телу.
- **Приём сервером.** `dispatch` → `transform(body, nonce)` = XOR с
  `str(nonce).encode('ascii')`. Совпадает 1-в-1.
- **Живое доказательство:** `game_scene_acknowledged scene 600` — `ENTER_SCENE_OK
  (10276)` это crypto-пакет; без рабочей сессионной маски сервер бы его не
  декодировал и входа в мир не было бы.

**Bootstrap для первого запроса не нужен.** Клиент не может отправить ничего до
`GC_SESSION` (`SendPacket` гейт `m_CanSendPacket`, RVA `0x4DC9BC0`; флаг ставится
в `ExecConnectCB`). Первый реальный пакет `CG_LOGIN (10002)` — plaintext.
`NetworkLogic..cctor` (RVA `0x4DCB5E4`) инициализирует `Session = new byte[0x400]`
(нули), **константа `C9EF…` в Session не загружается** — прежняя метка
«outbound-bootstrap» была content-эвристикой, для игрового TCP-хендшейка она не
используется.

**Классификация опкодов (`NetworkLogic.IsCryptoPacket`, RVA `0x4DC9E3C`).**
Plaintext в обе стороны: `{1, 2, 1000..1005, 1007, 1008, 10001, 10002, 10003}`;
все прочие — masked. **Поправка к прежнему выводу:** `CREATE_ROLE (10004)` и
`CREATE_ROLE_RESULT (10005)` > 1005, поэтому клиент их **шифрует** (nonce на
отправку, фиксированная receive-маска на приём). Прежнее утверждение о
«plaintext-баге CREATE_ROLE» было ошибкой (спутаны `1004` и `10004`); сервер был
консистентен с клиентом.

**Синхронизация в коде.** Разрозненные списки исключений заменены одной
функцией `global_wire.is_crypto_packet` (сервер send/receive, loopback-двойник,
наблюдатель layout). Регрессия сверяет её с независимой эмуляцией ARM-логики
клиента для всех 65536 опкодов (0 расхождений) и проверяет wire-контракт
создания роли на сырых кадрах. Коммит `6ef4a652` (ветка `xor`); полный прогон
`tests/protocol tests/game`: 1760 passed, 0 failures.

**«Персонаж не реагирует на команды» — не маски.** `MOVE (13032)` crypto с обеих
сторон, обработчик `move()` есть. Вероятнее пробел данных сцены/ground (сцена
600, пустые poles, нет ground/navmesh) либо гейт `scene_acknowledged`. Проверка:
создать персонажа клиентом на пустом аккаунте (реальная внешность вместо пустого
сида `seed_roles`) и войти в мир.

## Суть блокера (исходная формулировка, до прорыва)

Запрос `scene/single/launchscene.data` — ветка разрешения путей, срабатывающая
**когда OBB не примонтирован**. Оригинал GP монтирует OBB → OBB-ветка → реальные
бандлы сцен → `launchscene` не просит. Morphe-APK (без `unity_obb_guid`) →
embedded-ветка → просит несуществующий базовый `launchscene` → SIGABRT.

**Ключевой вопрос: почему чистый AG single-APK (тоже embedded, без OBB и без
guid) входит в мир, а наш Morphe-APK на AG-базе — нет?** Кандидаты:
- (а) Windows-пилоты входили не на «чистом» AG, а с подготовленным кэшем/состоянием;
- (б) нативный ELF AG обрабатывает embedded-ветку иначе (маловероятно: разница
  `libil2cpp.so` всего 32 байта);
- (в) наш Morphe-патч / кэш / состояние / IFix триггерит fallback, которого у
  чистого AG нет;
- (г) Unity ещё как-то общается с WPSDK, и этот обмен влияет на ветку загрузки
  (гипотеза пользователя — проверить логгерами, см. ниже).

Точный триггер пока не локализован. Это главная цель разбора.

## Наблюдения живых прогонов (19.12, после прорыва)

- **GP-base listener9 (EMBED=3):** надёжно доходит до окна ролей → Enter →
  `GC_ENTER_SCENE` → `Load Scene Bundle Error: scene/single/launchscene.data` →
  SIGABRT. Используется для снятия рантайм-`sceneclass` (`StartChangeScene`).
  Стек краша (diag-gp9.log): `SceneABLoader.LoadBundleSync` ←
  `LoadSceneBundleSync` ← `<LoadGameScene>d__128.MoveNext`; затем
  `SceneManager.LoadSceneAsync('LaunchScene_low')` не загружается («not added
  to build settings / AssetBundle not loaded»). Суффикс `_low` — из настроек
  графики; базовое имя `LaunchScene` = res 0. Сервер при этом шлёт сцену 600.
  `StartChangeScene` в logcat не пишется → рантайм sceneclass напрямую не виден.
- **Эксперимент scene-swap:** `serve.py` теперь берёт сцену из env
  `PWM_LAB_SCENE` (default 600). Тест с `PWM_LAB_SCENE=3` (бандл
  `fb_xinshoukongzhan_single.data` есть в EMBED=3): если имя краша сменится или
  мир загрузится — клиент использует наш sceneclass; если останется launchscene —
  клиент игнорирует его (таблицы/состояние клиента, кандидат B).
  **Результат (13:59): сервер scene=3, клиент ВСЁ РАВНО крашится на
  `launchscene.data`/`LaunchScene_low`.** Клиент не использует присланный
  sceneclass (600 и 3 дают одинаковый res 0).
- **Разделяющий тест 99999:** шлём несуществующую сцену 99999. Если клиент парсит
  наш sceneclass → `GetSceneClassByID(99999)=null` → `ReceivePacket` просто
  вернётся (краша НЕТ) → значит таблицы SceneClass грузятся, а проблема в
  SceneResource/default (кандидат B). Если снова краш launchscene → клиент всегда
  читает sceneclass=0 (кандидат A: парсинг/диспетчеризация пакета).
- **AG-base listener5 (старая сборка 02:23, EMBED=0):** окно ролей открывается,
  но «Checking resources…» долго висит и сбрасывает в главное меню; поверх окна
  ролей модальное окно анонсов блокирует тап Enter (стрелка назад уводит на HOME).
  Это **отдельный obstacle** (ресурс-чек/CDN-сталл Puf-докачки и/или старая
  сборка), не вход в мир. AG-базу для проверки фикса пересобрать текущим DEX.
- Модальные анонсы: при 200 notice окно блокирует тапы; проверенный приём —
  notice 404 (окно мелькает и скрывается). На GP-base listener9 анонс не блокировал.
- **После входа в мир (маска исправлена):** персонаж не двигается, голова
  отделена от тела. **Засчитано как проблема инициализации стенда** (не дефект
  клиента): лаб-сид `serve.py seed_roles` создаёт роли с пустой внешностью `()`.
  Известный класс — [bug-evidence.md:10-11](bug-evidence.md): поля
  модели/внешности; фикс `d40064cf` нормализует их при выдаче списка ролей и
  входе в мир ([поля внешности](network.md#поля-внешности)). Для полного вида
  сид должен передавать нормализованную внешность; «не двигается» — отдельная
  проверка animation-бандлов/синхронизации движения. Принято как ограничение
  инициализации стенда, клиентский дефект не засчитывается.
- Цель диагностики: прочитать рантайм `ClientLog.StartChangeScene(sceneclass)` —
  0 (парсинг/диспетчеризация пакета) против 600 (таблица/состояние клиента).

### БАГ: повторный вход на AG-ветке — истраченный билет, без перевыпуска

Наблюдение пользователя (19.12, AG-base): после стрелки «назад» (из окна
анонсов/ролей на HOME) повторный START даёт «failed connect to server».
Причина: билет одноразовый (pop из store при redeem). На AG-ветке START шлёт
`CG_LOGIN` напрямую из токена, закэшированного при `onLogin`, **без `doLogin`**,
поэтому `Bridge.reissue()` (вызывается из `triggerLogin` по `doLogin`) не
срабатывает — новый билет не запрашивается, повторный redeem истраченного
билета отвергается сервером. На GP-ветке (`doLogin`) перевыпуск работает.
Фикс (клиентский): триггерить `Bridge.reissue()` на AG-пути входа (хук отправки
`CG_LOGIN` / START на AG), либо запрашивать свежий билет при каждой попытке
входа. Серверная политика (одноразовость + сессия) остаётся как есть.
GitHub-тикет (метка `client`): создать при появлении доступа — `gh`/токен
приложения сейчас отсутствуют, запись ведётся локально в этом файле.

## Программа разбора (шаг 0, офлайн)

Цель: из C#-логики обоих APK точно установить, откуда берётся имя `launchscene`
и какое условие переключает OBB/embedded-ветку.

Инструменты и состояние:
- Существующий дамп `work/pwm-release-audit/global-17990/out/dump.cs`
  **удалён** (на него ссылается decomposition-sources.md) — нужен новый.
- Il2CppDumper / Ghidra локально нет; сеть есть (pypi 200) — скачать.
- В `prototype` через `uv`: `UnityPy==1.25.2`, `lz4` (для UnityFS-бандлов).
  `capstone` пока нет — добавить для дизассемблера, либо использовать
  `objdump`/`llvm-objdump` (aarch64 есть на хосте).
- Готовые скрипты: `experiments/inspect_ifix_metadata.py` (IFix),
  `experiments/compare_il2cpp_message_ids.py` (MessageID из dump.cs),
  `experiments/probe_resources.py`, `experiments/inspect_apk_content.py`,
  `experiments/inspect_bundle_coverage.py`.

Порядок:
1. Извлечь `libil2cpp.so` + `global-metadata.dat` из **обоих** APK (GP и AG).
2. Il2CppDumper → `dump.cs` (типы/методы + RVA), `stringliteral.json`,
   `script.json` для обоих. Сравнить (метаданные идентичны — проверить RVA).
3. Найти в `dump.cs` методы: `LocalBundleLoadBase.DirectLoadABFromFile /
   LoadAssetBundleByPath / LoadBundle / PrepareResPool`,
   `LocalBundleManager.PrepareBundles / LoadAsset`,
   `GC_ENTER_SCENE_Handler.ReceivePacket`, `SceneABLoader`, `SceneData`,
   `LaunchSceneLogic`, `ActiveSceneLogic`, `GameSceneLogic`.
4. Дизассемблировать/декомпилировать эти методы (Ghidra + il2cpp-скрипт, либо
   capstone/objdump по RVA). Найти:
   - где собирается путь `scene/single/{…}.data` и источник имени `launchscene`
     (fallback? default? `LaunchSceneSettings`? имя Unity-сцены?);
   - условие переключения OBB/embedded (`unity_obb_guid`? факт монтирования?
     `getResFolderPath`? канал/конфиг?).
5. Разобрать IFix-патч (`Assembly-CSharp.patch.bytes`) на предмет перезаписи
   этих же методов — не меняет ли он разрешение путей.
6. Сравнить GP vs AG по найденным методам (32-байтная дельта `libil2cpp.so`).

Результат шага 0 — точный рычаг вместо гадания; далее живая проверка рычага
(шаг 1) и исправление под single-APK (шаг 2).

## Идеи пользователя (зафиксировать, не забыть)

- **Логгеры на все обмены Unity ↔ WPSDK.** Возможно Unity ещё как-то общается с
  WPSDK, и этот обмен влияет на падение. Добавить логирование всех сообщений
  (jniCall/onFuncCall/колбэки) в наш патч, чтобы видеть полный обмен перед
  `GC_ENTER_SCENE`. Сейчас часть обменов не видна (`Log.d` из game-процесса не
  попадает в logcat — использовать `Log.i`+).
- **versionCode не хардкодить.** Имя OBB `main.{versionCode}.{package}.obb` и
  любые версионные пути брать **из самого APK при сборке** (читать
  versionCode из манифеста/identity), а не зашивать `17990`/`252`. Иначе при
  смене версии патч перестанет работать. Относится к сборочным скриптам
  (`work/build-*.sh`, Morphe identity) и к OBB-ветке.
- **Декомпиляция > эмулятор.** Полная логика из обоих APK офлайн предпочтительнее
  прогонов. Для эмулятора звать пользователя (быстрее нажимает кнопки).

## Следующие действия

1. [ ] Скачать Il2CppDumper, извлечь `.so`+метаданные из обоих APK, сделать дампы.
2. [ ] Найти и декомпилировать методы разрешения путей сцен (шаг 0.3–0.4).
3. [ ] Разобрать IFix-патч на перезапись этих методов.
4. [ ] Добавить логгеры обменов Unity ↔ WPSDK в патч (для живого прогона).
5. [ ] Вынести versionCode в чтение из APK при сборке (без хардкода).
6. [ ] По рычагу из шага 0 — живая проверка (позвать пользователя) и исправление.
7. [ ] После входа в мир — финальный single-APK layout (AG-эквивалент, < 4 ГБ).
