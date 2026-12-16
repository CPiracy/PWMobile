# Источники выдачи при разборе в Global 17990

У 74 284 из 107 931 предметов в `CommonItem_JD.txt` положительный
`DecomposeId`. Это 2 986 различных значений от 100 до 9999. Для них
не удалось восстановить соответствие между входным предметом, выдачей
и количеством. [#272](https://github.com/CPiracy/PWMobile/issues/272)

## Разбор из сумки

Встроенный `CommonItem` из `assets/ResData/common/table.data` содержит
107 887 предметов, из них 74 281 с положительным `m_DecomposeId`.
У всех общих записей поле совпадает с кэшем. Из 2 986 значений 2 440
совпадают с ID существующих предметов и 546 отсутствуют в каталоге.
Например, число 600 встречается у 442 входных предметов и совпадает
с ID записи «200 Gold Coins». Такое пересечение не устанавливает
ни тип награды, ни её количество.

`StrDictionary_JD.txt` (8062–8064, 17815 и 17817) описывает серебро
и шанс получить материалы для перековки при разборе экипировки.
В `dump.cs` запрос `CG_ITEM_DECOMPOSE` (11256) несёт GUID экземпляра,
количество входных предметов и признак автоматического разбора.
Справочник и схема запроса не определяют суммы, вероятности
или состав выдачи для конкретного `DecomposeId`.

Проверены имена таблиц и поля схемы, включая 60 текстовых таблиц
кэша и индекс 1 283 JD-таблиц в APK. В декодированных
`CommonItemAwardTips`, `ItemSource` и `ItemSourceLogic` нет
поля связи с общим `DecomposeId`. В `StopLevelResolveItem`
записаны очки сезона, в `EidolonCoreAttr` опыт, в `TianshuBase`
поле `DecomposeDebris`, в `WPOItemInfos` поле `Decomposition`.
Ни одна из этих специализированных таблиц не подтверждает
сопоставление общих ID. `FaZeBase` содержит поля для собственного
разбора, но строки не прошли проверки существующего декодера.

## Разбор знаний XinFa

`GetXinFaXinDeResolveTab(mijiId, level)` и
`GetXinDeResolveItem(mijiId, level, quality)` в схеме дают ключи
для отдельного действия. В `XinFaBase` поле
`m_ResolveGroupId` связывает запись с `m_GroupId` в
`XinFaXinDeResolve`. Строка результата определяется уровнем
`m_Level`. Качество `HuLun`, `XiaoCheng`, `DaCheng` или
`WanMei` задаёт вход через одноимённое поле `XinDeItemId`
и выход через соответствующие массивы `ItemId` и `ItemCount`.

Из 77 записей базы и 20 строк результата получено 2 170 ссылок
на предметы для 1 470 сочетаний входа с уровнем. Предметы и
положительные количества проверены по каталогу. Пары `(-1, -1)`
и `(-1, 0)` обозначают пустые позиции. У 294 из 308 входных
предметов оказались заполненные выходы хотя бы на одном уровне.
У всех 308 входов `CommonItem.DecomposeId = -1`.

| Выходной предмет | Ссылок |
|---|---:|
| 9520 Tranquility Mirror | 700 |
| 9523 Blue Material Pack | 770 |
| 9524 Purple Material Pack | 700 |

Например, для входа 9552, качества `HuLun` и группы 1 каждая
строка уровня 1–5 задаёт 9523 ×1. Это ссылка из данных клиента.
Фактические условия доступности и изменение инвентаря не проверялись.
Связи можно получить через `xinfa_resolve_references(items, bases, recipes)`
из [модуля](../experiments/catalog_decomposition_references.py).
Он группирует записи по ID выходного предмета и сохраняет входной
ID, качество, уровень, группу, ID строк и количество.

## Повторение

Используйте `probe_resources.cache_table` для `CommonItem_JD.txt`
из `work/mobile-caches/Global_*/ResData/EN/Table`. Из
`work/mobile-sources/Global-AppGallery-C102114333.apk` передайте
`assets/ResData/common/table.data` в `UnityPy.load`, затем
вызовите `inspect_dungeon_catalog.read_table` с режимом `JD`
для `CommonItem`, `XinFaBase` и `XinFaXinDeResolve`. Используйте
схему `work/pwm-release-audit/global-17990/out/dump.cs`.
Сравните кэш и APK по `Id` предметов, а для ссылок XinFa передайте
две декодированные таблицы в функцию выше.

| Вход | SHA-256 |
|---|---|
| `CommonItem_JD.txt` | `8cbeeb31ce2595729a787e719f83e5755f639c67ca3c62fb978f5d938cf23e97` |
| `table.data` | `4d12c20d6b4e756674bac47fd61ec74c1bd617a1f857adb51cf5cdee80774c7b` |
| `dump.cs` | `c35a28d18befa68ca572054e2c1472784a0e6681d9f9f172ebf8be14ce3e4032` |

Из каталога `prototype` запустите
`uv run --locked pytest tests/tools/test_catalog_decomposition_references.py`.
