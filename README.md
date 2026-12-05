# PWMobile

Экспериментальный локальный сервер для исследования Global AppGallery 1.799.0 (17990).

## Сервер

| Файл | Назначение |
|---|---|
| [local_world.py](experiments/local_world.py) | Точка запуска, локальные аккаунты и сессии, HTTPS, SQLite |
| [global_game.py](experiments/global_game.py) | Игровой TCP, персонажи, состояния, карты, движение и протокол Global |
| [prepare_global_scenes.py](experiments/prepare_global_scenes.py) | Генерация профилей сцен из проверенных ресурсов |
| [run_global_map_lab.py](experiments/run_global_map_lab.py) | Запуск для испытаний карт с операторским переносом роли |
| [serve_resources.py](experiments/serve_resources.py) | Локальная HTTPS-раздача кэша и списка миров |

[Запуск из клона и проверка карт](experiments/README.md#локальный-сервер-global).

## Исследования

- [Архитектурный контекст будущего выпуска](research/server-architecture.md)
- [Журнал проекта и шкала паритета](research/progress.md)
- [Карты, точки прибытия и критерии проверки](research/map-acceptance.md)
- [Скриншоты карт до и после исправлений](research/map-gallery.md)
- [Маршруты APK, параметры и шаблоны CDN](research/apk-endpoints.md)
- [Матрица игровых сценариев](research/apk-content-coverage.md)
