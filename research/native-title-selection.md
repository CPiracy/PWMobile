# Титулы в штатном каталоге Global

Проверка 8 декабря 2026 на собственных изолированных серверах, Global 17990, версия `1.799.0.3715`, два отдельных учебных персонажа. На RTX `TitleElm` получил титулы в сцене Etherblade (11). На Windows `WinTitleElm` проверил обычные кнопки каталога в свежей SQLite с этими двумя заранее выданными титулами. [Тикет #21](https://github.com/CPiracy/PWMobile/issues/21)

## Получение и описание

До первого входа `TitleElm` не владел титулами. Предыдущие задания и четыре цели текущего этапа 321 были подготовлены в его учебном снимке. Из мира игрок сдал 321 NPC Guide и увидел **Deforestation** (114) над ролью. Затем принял и сдал тому же Guide задание 945 и увидел **Base** (150). Для каждой сдачи сервер записал одну выдачу, отправил обновление списка и установил текущий титул. [Экран после 321](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/earn-deforestation.png) · [Экран после 945](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/earn-base.png) · [Сопоставление выдачи с сохранённой трассой оригинала](quest-runtime.md#титулы-за-задания-321-и-945)

В **Character → Title** обе карточки показывают срок **Permanent**. У Deforestation в **Storyline** указаны первое задание с победой над монстрами, PATK 2 и MATK 2. У Base в **Personal** интерфейс указывает начало игры и Vitality 1, а в проверенном локальном профиле титул поступил при сдаче 945. Проверка охватывает показ условий и характеристик. Применение эффектов к характеристикам и все способы получения остаются открытыми. [Карточка Deforestation](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/equip-deforestation.png) · [Карточка Base](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/equip-base.png)

## Выбор, снятие и восстановление

| Штатное действие | Наблюдаемый результат |
| --- | --- |
| **Equip Title** у Deforestation | Текущим вместо Base стал 114. [Экран](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/equip-deforestation.png) |
| **Unequip Title** | В каталоге `No title`, оба полученных титула остались. [Экран](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/unequip.png) |
| **Equip Title** у Base, затем у Deforestation | Применился 150, затем снова 114. [Экран Base](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/equip-base.png) |
| **Equip Title** у закрытого Life Saver | Клиент запросил 111, текущим остался 114, состав владения прежний. [Экран](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/unowned.png) |
| Полный перезапуск клиента и сервера, вход той же ролью | Сервер вернул оба титула, текущим остался 114, хотя последним был получен 150. [Экран](https://github.com/CPiracy/PWMobile/blob/603e13425b44007ac24158307ff30d8b928960c7/research/screenshots/native-title-21/reentry.png) |

По обычному TCP выбор передал `11173` с ID титула в поле 1, снятие передало пустой `11849`. После сохранения сервер отправил `10574`, где поле 2 равно текущему ID или 0 при снятии. После перезапуска сервер сформировал `11489` с двумя ID в поле 1 и текущим 114 в поле 7. Независимый HTTP GET проверил состояние до и после нового входа. TCP-регрессия также проверяет запрет до подтверждения входа, неверные поля и независимый выбор другой роли. [Сокращённый журнал](screenshots/native-title-21/events.json) · [TCP-регрессия](../prototype/tests/game/test_global_game.py)

В реестре `reward-title-hide` переведено из «Уточнить» в «Учтено» после проверки отдельной штатной кнопки и её результата. Это добавляет одно действие в основной знаменатель. Повышение уровней «Стенд» → «Global» для четырёх строк показано в [реестре](feature-coverage.md).
