# Локатор XOR-масок Global: варианты выбора

Два режима извлечения ключей обфускации игрового TCP-протокола. Маску применяет
**сервер** (`serve.py --mask-file`); клиент по умолчанию не патчится.

Inbound (сервер→клиент) = фиксированная 32-байтная ASCII-константа
`ReceiveXorCrypto.s_Key`. Outbound-bootstrap (клиент→сервер до хендшейка) =
начальная `NetworkLogic.Session`; живой outbound — сессионный ключ, выдаваемый
сервером при хендшейке (в APK не хранится).

## Режим A — content-based (быстрый, версионно-независимый)

`../locate_global_xor_masks.py --apk <APK> --out-dir <dir>`

Il2CppDumper → string literals → 32-символьные hex: UPPERCASE = XOR-ключи
(inbound + outbound-bootstrap), lowercase = MD5-дайджесты (игнор). Не зависит от
адресов слотов конкретной сборки. **Ограничение:** content-фильтр может дать
коллизию, если в других данных есть похожий 32-hex; роль inbound подтверждай
`../inspect_global_receive_mask.py` (известные сборки) или одним живым кадром.

## Режим B — именной (Ghidra, best-effort, тяжёлый)

`run-ghidra-locator.sh <APK> <out-dir>`

Импортирует `libil2cpp.so` в Ghidra headless со скриптом Il2CppDumper (`ghidra.py`,
имена+строки), декомпилирует `ReceiveXorCrypto..cctor` и `NetworkLogic..cctor`
(`ghidra_extract_masks.py`) и печатает их C-псевдокод для чтения констант по имени.
**Ограничение:** строковый литерал грузится через bss-слот, заполняемый рантаймом
(il2cpp metadataUsage); если Ghidra не резолвит его в константу, режим B даёт
подтверждение структуры/ролей, но значение бери из режима A + живая калибровка.
Полностью офлайн-именная привязка «cctor→литерал» требует разбора metadataUsage
(массив usage-слотов в покое ptr=0) — отдельная будущая работа.

## Патч (отдельная возможность, не в Morphe)

`../patch_global_xor_masks.py --apk <APK> --output-apk <out> --old <32hex> [--zero]`
Перезаписывает ключ в `global-metadata.dat` по значению (in-place, длина 32),
репак APK. `--zero` = identity (plaintext). Не подключён к сборке/Morphe.
