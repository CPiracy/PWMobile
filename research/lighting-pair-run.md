# Локальная пара точек съёмки для #41

Профиль подготавливает три роли профессии 4 с моделью 2, уровень 179
(`A1 Lv59`). Первые две восстанавливаются сразу у ориентиров. Третья
проверяет вход через локальный Explore без ручного перемещения роли.

| Роль | Назначение | XYZ | Состояние |
| --- | --- | --- | --- |
| `LightRoof` | Ancient Forbidden Land `698/1` | `172.19 / 300.74 / 217.77` | Архивный небоевой вариант у крытого перехода |
| `LightCourt` | Abyssal Realm `3505/1` | `72.36 / 300.01 / 87.99` | Двор из архивного локального прохода с HUD `Floor 0` |
| `LightExplore` | Archosaur City `6/1` | `156.49 / 300.01 / 205.00` | Один Abyssal Key `2111`. Bag → Use → Floor 1 → Explore назначает `3505/1` у `72.01 / 300.01 / 64.98` |

[Точки и архивные кадры](map-structure-checks.md#подход-к-переходу-698-с-джойстиком-16-декабря) ·
[Параметры запроса Explore](map-destinations.md#первый-вход-через-explore)

## Запуск на стенде

В корне репозитория укажите абсолютные пути к установленным ресурсам
Global AppGallery `1.799.0 (17990)`, ASTC `3715`, и к маске приёма для
этого клиента. В `SubResPackage/Map` нужны `fb_huanggujindi.poles`,
`fb_hongmengjing.poles` и `Zc_Zulongcheng.poles`. Для отрисовки клиенту
нужны уже смонтированные `fb_huanggujindi_single.data` (`SceneResource 108`,
`CopyScene 634`) и `fb_hongmengjing_single.data` (`106`, `628`) из
`SubResPackage/ResData/sub_ResData/scene/single` и связанные ресурсы.
Скрипт читает только POLE и маску, а профиль и SQLite выводит в новый каталог
вне CDN. Пароль одноразовой учётной записи вводится в скрытом приглашении.

```bash
MAP_DIR=/absolute/path/to/SubResPackage/Map
MASK=/absolute/path/to/client-receive-mask.bin
RUN=/absolute/path/to/private-runs/lighting-pair
CLIENT_API_LAYER=/absolute/path/to/private-client-api.toml
export PYTHONPATH="$PWD/prototype/src:$PWD/experiments"

uv run --directory prototype --locked python -B tests/game/acceptance_lighting_pair.py \
  --output "$RUN" --terrain "$MAP_DIR" --mask-file "$MASK" --account lighting-pair-lab
uv run --directory prototype --locked pwm --config "$RUN/world.toml" \
  --config "$CLIENT_API_LAYER" --api-port 8061 --game-port 29001
```

На основном стенде запустите эти команды из проверяемой сборки на свободных
loopback-портах. Для лабораторного APK используйте действующий совместимый
HTTPS-слой стенда, содержащий настройки `[server.client]` и ссылки на TLS.
В запуск передаются профиль пары и HTTPS-слой. В конфигурации 2815 настроен
квестовый Abyssal `3501`. Лабораторный Explore в `3505` доступен 24 часа
после генерации, затем для нового входа нужен свежий каталог запуска.
[Конфигурация локального HTTPS](../prototype/config/client.md)

Выберите `LightRoof` и `LightCourt` по очереди. Смена персонажа или
перезапуск сохраняют координаты, поэтому для снимка из точного ракурса
не перемещайте роль после входа. Для повторного подхода используйте
`LightExplore` и идите прямо к воротам. Для основного прогона приёмки
запишите настройки и сделайте снимки по [чек-листу парных кадров](map-preflight-v01-2026-12-27.md#парные-кадры-для-освещения-41).

## Контроль без APK

```bash
PWM_LIGHTING_TERRAIN="$MAP_DIR" uv run --directory prototype --locked python -B -m pytest -q \
  --basetemp "${RUN}-tcp-check" tests/game/acceptance_lighting_pair.py
```

Проверка получает билет, читает назначение `10954`, подтверждает вход,
делает по одному шагу рядом с обеими точками и после рестарта сверяет класс,
экземпляр и все координаты. На роли `LightExplore` проверяются отказ для Floor 2,
расход ключа только при Explore Floor 1 и восстановление прибытия в `3505/1`.
Профиль сохраняет архивную геометрию обеих сцен. Для паритета освещения
по-прежнему нужны сопоставимые кадры исходной и локальной штатной фазы с одним
режимом, погодой и временем. Для локального профиля здесь проверено отсутствие
активного события `10606` и статуса фазы `10627`.
