# PWMobile

**[Архив скриншотов до очистки](https://github.com/CPiracy/PWMobile/tree/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots)** · [Как найти и восстановить кадры](research/screenshots/README.md)

Экспериментальный локальный сервер для исследования Global AppGallery 1.799.0 (17990).

[Практикум Morphe](research/morphe-course.md) · [Условия проверки Android](research/morphe-learning-plan.md)

## Сервер

[Установка, запуск и проверка сервера](prototype/README.md) · [Сценарии стенда](experiments/README.md#локальный-сервер-global)

| Файл | Назначение |
|---|---|
| [pwm](prototype/src/pwm/cli.py) | Запуск API, игрового TCP и раздачи ресурсов в одном процессе |
| [local_world.py](prototype/src/pwm/api/local_world.py) | Локальные аккаунты и сессии, HTTPS, SQLite |
| [global_game.py](prototype/src/pwm/game/global_game.py) | Игровой TCP, персонажи, состояния, карты, движение и протокол Global |
| [prepare_global_scenes.py](experiments/prepare_global_scenes.py) | Генерация профилей сцен из проверенных ресурсов |
| [run_global_map_lab.py](experiments/run_global_map_lab.py) | Запуск для испытаний карт с операторским переносом роли |
| [server.py](prototype/src/pwm/cdn/server.py) | Локальная HTTPS-раздача кэша и списка миров |

[Запуск из клона и проверка карт](experiments/README.md#локальный-сервер-global).

## Региональные издания Android

| Издание | Имя пакета | Google Play | Официальный сайт | APKCube |
|---|---|---|---|---|
| Global · Perfect World Mobile | `com.pwrd.pwm` | [Google Play](https://play.google.com/store/apps/details?id=com.pwrd.pwm) | [Perfect World Mobile](https://www.playperfectworld.com/) | [APKCube](https://apkcube.com/apk-downloader?url=com.pwrd.pwm) |
| Россия · Perfect World Mobile: Gods War | `com.pwrd.pwmru` | [Google Play](https://play.google.com/store/apps/details?id=com.pwrd.pwmru) | [INFIPLAY](https://pwm.infiplay.com/) | [APKCube](https://apkcube.com/apk-downloader?url=com.pwrd.pwmru) |
| Тайвань · 完美世界M | `tw.com.iwplay.pwm` | [Google Play](https://play.google.com/store/apps/details?id=tw.com.iwplay.pwm) | [IWPLAY WORLD](https://pwmcdn.iwplay.com.tw/pc/index.html) | [APKCube](https://apkcube.com/apk-downloader?url=tw.com.iwplay.pwm) |
| Япония · パーフェクトワールド M | `com.zlongame.jp.wmsj` | [Google Play](https://play.google.com/store/apps/details?id=com.zlongame.jp.wmsj) | [ZlongGames](https://perfectworld.zlongame.co.jp/newhome/) | [APKCube](https://apkcube.com/apk-downloader?url=com.zlongame.jp.wmsj) |
| Издание VNG · Perfect World VNG: Fly with me | `com.gs5.pw` | [Google Play](https://play.google.com/store/apps/details?id=com.gs5.pw) | [VNGGames](https://pwsea.vnggames.net/) | [APKCube](https://apkcube.com/apk-downloader?url=com.gs5.pw) |
| Материковый Китай · 完美世界 | `com.tencent.wmsj` | — | [Tencent MyApp](https://sj.qq.com/appdetail/com.tencent.wmsj) | [APKCube](https://apkcube.com/apk-downloader?url=com.tencent.wmsj) |

В проверенном Global 1.799.0 доступны упрощённый китайский (`简体中文`, набор `CN`) и корейский (`한국어`, набор `KR`). Для проверки упрощённого китайского перевода подходят ресурсы Global. [Языки Global](research/global-locales.md)

Материковое издание распространяется через Tencent MyApp. По ручной проверке 7 декабря 2026 года пакет `com.tencent.wmsj` недоступен для загрузки через APKCube.

## Исследования

- [Нативный Windows Global, разбор Mono и запуск на RTX](research/windows-global/README.md) · [Условия показа Nirvana](research/windows-global/nirvana.md)
- [Архитектурный контекст будущего выпуска](research/server-architecture.md)
- [Прогресс игровой логики по тикетам и критериям](research/gameplay-progress.md)
- [Журнал проекта и шкала паритета](research/progress.md)
- [Карты, точки прибытия и критерии проверки](research/map-acceptance.md)
- [Скриншоты карт до и после исправлений](research/map-gallery.md)
- [Маршруты APK, параметры и шаблоны CDN](research/apk-endpoints.md)
- [Матрица игровых сценариев](research/apk-content-coverage.md)
