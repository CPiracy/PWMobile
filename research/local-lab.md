# Локальный сетевой стенд для RU и Global

Проверка от 3 декабря 2026 года выполнена на неизменённых APK RU 1.781.3 и Global 1.799.0 с кэшами ASTC 3561 и 3715. Android Emulator 37.3.10, Android 14 x86_64 с KVM, существующий профиль под `-read-only`. Для эмулятора использовано отдельное пространство имён сети WSL. В нём были loopback и dummy-интерфейс с адресами из диапазонов примеров. Маршрут наружу отсутствовал. [Сеть Android Emulator](https://developer.android.com/studio/run/emulator-networking-address).

| Прогон | Что подменили | Что показал клиент или журнал |
|---|---|---|
| Положительный контроль стенда | `pwm-lab.test` → `10.0.2.2`, локальный HTTP и `adb reverse tcp:3341 tcp:3341` | Проба из Android получила HTTP 200 и открыла TCP. После испытаний повторная проба передала один синтетический байт |
| Global и RU с недоступным DNS | На внешние имена возвращался `NXDOMAIN` | При наличии ревизий 3715 и 3561 обе сборки запросили `UpdateResPackage/ResVersion.txt` и получили `Cannot connect to destination host`. [Повторный прогон](client-entry.md#проверка-с-отключённой-сетью-издателя) |
| Global и RU с локальным CDN | `patch.playperfectworld.com` и `cdn-pwm.infiplay.com` направлены на `10.0.2.2`. Стенд предъявлял собственный сертификат `pwm-lab.test` | По три TLS ClientHello на каждый ожидаемый SNI. Оба клиента отклонили TLS с `Curl error 60`, `UnityTls` 7, несовпадение имени сертификата. Проверки доверия в клиентах сохранены |
| Global через штатный CDN | Единственный внешний маршрут приложения проходил через фиксированный TCP-релей до `patch.playperfectworld.com:443`, с TLS от клиента до издателя | В журнале `gameResReqSuccess` и `gameGetServerListSuccess`. Фактически загружен `1799/conf/serverlist/Android_HW.txt`, открылся `ActivityLogin` |
| RU через штатный CDN | Аналогичный маршрут открыт только до `cdn-pwm.infiplay.com:443` | В журнале `gameResReqSuccess`, `gameGetServerListSuccess` и путь `1781/conf/serverlist/Android_XScolla.txt` |
| Global после закрытия релея | На внешние имена снова возвращался `NXDOMAIN`; игровой порт 3341 оставался доступен локально | `Guest` оставил открытым окно SDK. После касания зарегистрированы DNS-запросы к `mapi.perfectworldgames.net`. После закрытия окна SDK доступен `Select Server` с загруженными мирами |
| Предварительный персонаж | Нажатия `START`, `New Character`, `Confirm` при закрытой внешней сети | Отображались экран догрузки и предварительный выбор расы, класса и пола. Стоковый клиент запрашивал `SubResPackage/SubUpdate.info`. Имя, созданный персонаж и вход в мир в этом прогоне не подтверждены |
| Контроль гостевого входа Global | Оригинальный APK запущен с обычным доступом к сервисам издателя в отдельном AVD с `-read-only` | `Sign in with Guest` открыл центр аккаунта с типом Guest и предложением привязки. Почта и пароль не запрашивались. После `START` появился предварительный экран персонажей и запрос докачки `3769700 KB` |

Игровой listener на 3341 зафиксировал только два контрольных подключения. Второе перенесло один байт после проверки Guest и выбора сервера. В фазе предварительного персонажа приложение также не подключилось к этому порту. PCAP, выгруженный `-tcpdump`, не содержит даже подтверждённых слушателем соединений на 443, поэтому отрицательный вывод ограничен наблюдением конкретного listener. [Параметры Android Emulator](https://developer.android.com/studio/run/emulator-commandline).

## Штатный список миров

Встроенный `assets/ServerList.txt` побайтно одинаков в обеих сборках. SHA-256 `763BBE1AEAE135D5930DDB9961D504DFD3811D083DF9512B25CE9DCA28CE64D6`. В нём есть мир `9999` с обоими адресами `127.0.0.1:3341`. Проверенная ветка `LoadServerList` читает этот файл из `Application.streamingAssetsPath`, когда `GetServerListPath` возвращает `1781/0` или `1799/0`. У обеих продакшен-сборок задан путь `conf/serverlist/...`, который ведёт в CDN-ветку. Отдельная встроенная ветка `ServerListReview.txt` относится к другому режиму.

| Публичный список | Числовых TAB-строк | Строк с loopback/9999 | SHA-256 |
|---|---:|---:|---|
| [Global `Android_HW.txt`](https://patch.playperfectworld.com/1799/conf/serverlist/Android_HW.txt) | 158 | 0 | `D4F7E8AE70C1132F1BC899F5DAB4859FBE6253DA0F5EC217A78AF176D37A12A0` |
| [RU `Android_XScolla.txt`](https://cdn-pwm.infiplay.com/1781/conf/serverlist/Android_XScolla.txt) | 14 | 0 | `EA836C9BC351C80D9F7A8178A488DC3B0EE5895BE4FEC6C02CE2FF7FE589498B` |

Публичные списки получены отдельно обычным HTTPS GET. Наблюдаемый в Global порядок содержит независимые шаги загрузки манифеста, показа сервера и доступа к игре. Наличие экрана выбора мира и предварительного выбора класса само по себе не подтверждает игровой TCP. Нативные точки маршрута и доказанные обработчики описаны в [сетевой карте](network.md).

```mermaid
flowchart LR
    A["APK + кэш 3715"] --> B["Проверка ResVersion.txt"]
    B --> C["Загрузка Android_HW.txt"]
    C --> D["Просмотр миров"]
    C --> E["Окно входа SDK"]
    D --> F["Предварительный выбор класса"]
    F --> G["Запрос SubUpdate.info"]
    E -.-> H["Игровой TCP пока не наблюдался"]
```

## Воспроизведение

Используется `experiments/local_endpoints.py`. Сначала выделить пространство имён через `unshare -n`. Запускать в нём лабораторный DNS/HTTP/TLS, Android Emulator и отдельный сервер ADB. На WSL в испытанном варианте loopback был дополнен dummy-интерфейсом `pwm0` с `192.0.2.1/32` и `2001:db8::1/128`, чтобы локальные службы эмулятора разрешали `::1`. Перед запуском проверить, что нет IPv4 или IPv6 маршрута по умолчанию.

1. Для положительного контроля создать сертификат только для `pwm-lab.test`. Запустить `python3 experiments/local_endpoints.py --mapping mapping.txt --certificate certificate.pem --key key.pem` в пустой сети. Пустой `mapping.txt` даёт `NXDOMAIN` внешним именам. `pwm-lab.test` всегда разрешается в лабораторный адрес.
2. Запустить существующий AVD с нужными APK и кэшами, `-read-only -no-snapshot -dns-server 127.0.0.1 -port 5580`. Проверить HTTP `/healthz` с заголовком `Host: pwm-lab.test` и `adb -P 5049 reverse tcp:3341 tcp:3341` с гостевым `nc`. После контрольного байта открыть клиент из штатной Activity запуска. При первом запуске дождаться вступительного ролика или события `gameResReqBegin`.
3. Для опыта локальной подмены добавить в `mapping.txt` отдельными строками точные имена двух CDN. Сохранить метки фаз, SNI и результат TLS. Файл разрешения имён и сертификат находятся только в стенде.
4. Для сравнения со штатным CDN запустить локальный probe с `--without-tls`. Между слушателем `127.0.0.1:443` внутри сети и внешним TCP к `patch.playperfectworld.com:443` использовать выделенный Unix socket с правами `0600`. Релей пропускает TLS без расшифровки. В `mapping.txt` оставить только этот CDN.
5. После открытия `ActivityLogin` закрыть релей, вернуть пустой `mapping.txt` и локальный listener. Проверить Guest и доступные кнопки интерфейса. Повторить контроль TCP и остановить выделенный Android.

Сырые журналы, изображения клиента и HTTP-ответы хранятся в `work/pwm-local-lab/run` вне Git. Основные доказательства: `global-nxdomain.log`, `global-local-cdn.log`, `ru-local-cdn.log`, `global-public-cdn.log`, `global-advance-character.log`, `endpoints.jsonl`, `endpoints-post-cdn.jsonl` и `phases.txt`.
