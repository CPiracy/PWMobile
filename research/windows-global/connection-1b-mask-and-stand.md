# Подключение нативного Windows-клиента: Фаза 1 — извлечение XOR-маски и стенд

1 января 2027 года · [Снимок доступа (Фаза 0)](connection-0-snapshot.md) · [Источник serverlist (Фаза 1)](connection-1-serverlist.md)

Извлечена XOR-маска Windows-клиента и поднят стенд прототипа в WSL на
удалённой машине. Протокол шифрования Windows- и Android-клиентов **совпадает**.

## Извлечение XOR-маски из `Assembly-CSharp.dll`

Windows — Mono (IL), не IL2CPP: маски не в `global-metadata.dat`, а в managed
`Assembly-CSharp.dll` как строковые литералы (CLR metadata `#US`).

Классы шифрования (декомпиляция ILSpyCmd, `windows-global\decompiled\`):

```csharp
public class SendXorCrypto {
    private static void _Xor(byte[] buf, uint size, byte[] key) {
        int num = key.Length;
        for (int i = 0; i < size; i++) buf[i] ^= key[i % num];
    }
    public static void XorEncrypt(byte[] buf, uint size, byte[] key) => _Xor(buf, size, key);
    public static void XorDecrypt(byte[] buf, uint size, byte[] key) => _Xor(buf, size, key);
}
public class ReceiveXorCrypto {
    private static byte[] s_Key = Encoding.ASCII.GetBytes("989EDC24483C4C7B8601B2EA1C349B23");
    private static int s_KeySize = s_Key.Length;
    private static void _Xor(byte[] Buf, uint nSize) {
        for (int i = 0; i < nSize; i++) Buf[i] ^= s_Key[i % s_KeySize];
    }
    public static void XorEncrypt(byte[] Buf, uint nSize) => _Xor(Buf, nSize);
    public static void XorDecrypt(byte[] Buf, uint nSize) => _Xor(Buf, nSize);
}
```

- **`ReceiveXorCrypto`** — декодирование **входящих от сервера**: фиксированная
  32-байтная строка `989EDC24483C4C7B8601B2EA1C349B23`.
- **`SendXorCrypto.XorEncrypt(buf, size, key)`** — маскирование **исходящих от
  клиента** с `key = Session` (nonce из `GC_SESSION`, `ExecConnectCB(session)`).

### Соответствие с Android

| | Android (IL2CPP) | Windows (Mono) |
|---|---|---|
| Inbound-маска (от сервера) | `989EDC24483C4C7B8601B2EA1C349B23` | `989EDC24483C4C7B8601B2EA1C349B23` |
| Outbound (от клиента) | nonce из `GC_SESSION` | `Session` из `ExecConnectCB` (nonce) |
| `IsCryptoPacket` | 1, 2, 10001, 10002, 10003, 1000–1005, 1007, 1008 → false | то же самое |

**Вывод:** `send_mask` для prototype = `989EDC24483C4C7B8601B2EA1C349B23` —
**та же маска, что и для Android**. Протокол шифрования идентичен; не нужен
отдельный экстрактор для Windows, маска переиспользуется.

> Примечание: `C9EF44D1DF0376E22168B191D348598D` (outbound-маска Android)
> встречается в DLL один раз — как **ID приложения QQ** в
> `MSDKManager.OnShareBackEndQQ`, а не как маска. Совпадение случайно.

## Стенд прототипа (WSL на удалённой)

- Дистрибутив WSL: **Pengwin Linux**, пользователь `victor`, Python 3.14.11
  (uv 0.14.0, установлен как пользователь).
- Клон репо: `/mnt/g/CODEX/WORKDIR/Perfect World Mobile/PWMobile`, ветка `windows`.
- `uv sync` в `prototype/` — успешен (`pwm 0.1.0` + зависимости).
- Команда запуска (из `prototype/`):

  ```sh
  .venv/bin/pwm \
    --database winlab/world.sqlite3 --allow-registration \
    --api-port 8061 --game-port 3341 \
    -- \
    --game-scene winlab/scene-11.json \
    --game-send-mask-file winlab/mask.bin \
    --game-world-id 9999
  ```

  (`--game-port` — main option до `--`; `--game-scene`/`--game-send-mask-file`/
  `--game-world-id` — world options после `--`.)
- Результат: `tcp://127.0.0.1:3341` (игровой TCP, совпадает с записью
  `worldid 9999` в `ServerList.txt`) и `http://localhost:8061/bootstrap` → 200.
- `mask.bin` = 32 байта `989EDC24483C4C7B8601B2EA1C349B23`.
- `scene-11.json` = `{"class_id": 11, "spawn": [0.0, 0.0, 0.0]}` (минимальная
  сцена для проверки handshake; реальная Windows-сцена потребуется для входа в
  мир — из Windows-ресурсов 3734).

## Открытые вопросы

- Реальная Windows-сцена (class_id/spawn) для `GC_SESSION`/входа в мир — из
  `resources.assets`/`SceneClass_JD` (Windows 3734). Минимальной сцены
  достаточно для проверки serverlist → `GC_SESSION`.
- Запуск клиента, выбор мира `worldid 9999`, снятие
  serverlist → `GC_SESSION` → `CG_LOGIN` → вход в мир.
- TLS для CDN (если клиент будет запрашивать ресурсы по HTTPS) — в `native-cdn`
  уже есть одноразовый ЦА + CRL из прошлой интеграции.

## Следующее

- Запустить `PerfectWorld.exe`, выбрать мир `worldid 9999` (127.0.0.1:3341),
  снять handshake и вход в мир; сравнить с Android.
- При необходимости подготовить реальную Windows-сцену.
