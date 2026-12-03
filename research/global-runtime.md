# Штатное восстановление кэша Global 1.799.0

Проверен исходный AppGallery `com.pwrd.pwm` 1.799.0 с профилем ASTC и основной ревизией 3715. Android 14 x86_64 с ARM64-трансляцией запущен в отдельном записываемом AVD. Переносились только сверенные файлы ресурсов из опубликованных каталогов. Клиенту предоставлялся обычный доступ к CDN и игровому сервису. Идентификаторы и данные гостевой учётной записи остаются в тестовом профиле. [Источники APK и кэша](clients.md), [официальный вход в первом опыте](local-lab.md).

## Контроль загрузки

После `START` гостевой профиль открыл предварительный экран персонажей и запросил `3769700 KB`. Нажатие `Confirm` привело к получению `SubResPackage/SubUpdate.info` и передаче `animation_npc.data`. Затем передача была штатно остановлена в тестовом профиле, а недостающие файлы скопированы из проверенного зеркала. Служебные файлы версии и установочные индексы клиент заполнял в ходе запуска.

| Наблюдение | Update EN | Sub ASTC | Puffer ASTC |
|---|---:|---:|---:|
| Сверенные тела файлов в Android | 65 | 1 124 | 286 |
| Сверенные байты | 77 826 811 | 3 860 172 324 | 2 893 910 483 |
| Записи установленного индекса после проверки обоих слоёв | 65 | 1 124 | 286 |

Сверены точные относительные пути, размеры и MD5. Update содержит все 65 записей локального индекса для EN. Полный каталог CDN Update содержит 2 292 записи, включая другие языки. Размеры Sub и Puffer относятся ко всем записям опубликованных индексов выбранного профиля. [Global Update](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/UpdateResPackage/Update.info), [Global Sub](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/SubResPackage/SubUpdate.info), [Global Puf](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/PufResPackage/PufUpdate.info).

- У Sub перед повторным запуском не было `VersionData/SubUpdate.info` и `SubResVersion.txt`. После `START` клиент получил с CDN индекс во временный `SubPackResdownload/VersionData`, проверил файлы на экране `Check List`, создал `VersionData/SubUpdate.info` и записал `SubResVersion.txt` со значением `-1`. Все 1 124 сохранённые записи совпали с индексом издателя по пути, размеру и MD5. SHA-256 исходного индекса из сети `af569d80e7ae1a1368eefc208835be2a14566977e75e7df4339968bf2e99c6fb`, локального `4b94e26ea3a32c098c24d26886ab30715a8b0de386f7b5c8d0113fac2ea8e2d8`.
- После проверки Sub появился `Play` и клиент получил `PufResPackage/PufUpdate.info` размером 35 822 байта. SHA-256 временного индекса в Android `283b6d61b1c60c75fe49c3c6c21116bef66f8c316c9d7d42c99ca917ad9e1bb0` совпал с зеркалом. Следующим наблюдаемым запросом стал `ResData/sub_ResData/common/puf_depstexture.data`. Клиент остановлен на время пополнения файлов. При следующем штатном входе он снова запросил официальный индекс, сверил готовые файлы и записал `VersionData/PufUpdate.info` и `PufResVersion.txt` со значением `-1`. Все 286 записей итогового индекса совпали по пути, размеру и MD5. SHA-256 локального индекса `3bacec45babd85668330fb960f6752f8cd2e6610be44d342579c5b82bdee7e4d`.

## Контроль игрового соединения

После перезапуска гостевой профиль сохранился. При выборе `US-098 Conquest` (строка 98, ID 53198) открылся экран выбора расы и класса. У процесса выделенного эмулятора появился установленный TCP-сокет к `34.102.176.211:5222`. Адрес совпадает с обеими сетевыми колонками выбранной строки в списке издателя. Предварительный экран с запросом докачки и установленное игровое соединение наблюдались отдельно. [Официальный список миров](https://patch.playperfectworld.com/1799/conf/serverlist/Android_HW.txt).

После выбора Human / Blademaster и подтверждения имени, предложенного клиентом, в `logcat` появились `GC_CREATE_ROLE_RET` и `GC_ENTER_SCENE`. В `Etherblade` отобразились персонаж, NPC `Guide` и основное задание `Report In` с целью `Talk to the Guide` (0/1). На первом входе сетевое соединение кратковременно прервалось, клиент восстановил TCP к тому же адресу и вернул экран мира. Сразу после первого входа перечень размеров и путей в `Map`, `ResData`, `SubResPackage`, `PufResPackage`, `VersionData` совпал со снимком до загрузки сцены. Это наблюдение относится к первым секундам одного маршрута.

После диалога с `Guide` персонаж получил второй уровень и следующее основное задание `Trying your Hand I`. Цель `Man-Eater Leaf` изменилась с 0/4 на 2/4 после начала боя с `Lil Man-eater`. После боя перечень контрольных каталогов составлял те же 1 484 файла суммарным размером 6 832 120 053 байта, включая метаданные и служебные файлы. В тестовом эмуляторе часть поверхности отображалась чёрным. Причина артефакта в этом опыте не установлена.

## Холодный запуск с полным кэшем без внешней сети

Тот же AVD запущен с `-read-only -no-snapshot` в отдельном сетевом пространстве Linux без маршрутов по умолчанию для IPv4 и IPv6. Контрольный запрос из Android по ADB reverse к локальному `/healthz` вернул HTTP 200. До запуска приложения в госте прочитаны `ResVersion.txt=3715`, `SubResVersion.txt=-1` и `PufResVersion.txt=-1`.

После вступления Global показал проверку версии ресурсов на 0%. В журнале есть `gameResReqBegin`, запрос `UpdateResPackage/ResVersion.txt`, `Cannot connect to destination host` и `gameResReqError`. Запрос списка миров и вход гостя в этом запуске не наблюдались. Значит, проверенные тела и локальные индексы покрывают этот игровой маршрут при штатном сетевом входе. Для запуска с локальной службой остаётся найти поддерживаемый способ пройти проверку начальной ревизии и выбрать локальный игровой адрес. [Стенд и предыдущие контрольные запуски](client-entry.md#проверка-с-отключённой-сетью-издателя).

## Сверка воспроизводимого снимка

Сохранить размеры и MD5 из каталога приложения, затем выгрузить только перечисленные контрольные файлы. Снимки следует снимать с остановленного клиента либо после завершения скачивания. Служебные файлы разных остановок могут описывать разные события и не образуют один снимок.

```sh
adb shell 'cd /sdcard/Android/data/com.pwrd.pwm/files && for folder in ResData Map SubResPackage PufResPackage VersionData; do if [ -d "$folder" ]; then find "$folder" -type f -exec stat -c "%s %n" {} +; fi; done' > sizes.txt
adb shell 'cd /sdcard/Android/data/com.pwrd.pwm/files && for folder in ResData Map SubResPackage PufResPackage; do if [ -d "$folder" ]; then find "$folder" -type f -exec md5sum {} +; fi; done' > md5.txt
mkdir -p VersionData
for name in ResVersion.txt SubResVersion.txt PufResVersion.txt Update.info SubUpdate.info PufUpdate.info; do
    source="/sdcard/Android/data/com.pwrd.pwm/files/VersionData/$name"
    if adb shell test -f "$source"; then adb exec-out cat "$source" > "VersionData/$name"; fi
done
python experiments/verify_android_cache.py /path/to/astc --stat sizes.txt --md5 md5.txt --indexes VersionData
```

Путь к зеркалу содержит `UpdateResPackage`, `SubResPackage` и `PufResPackage`. Индексы и версии следует хранить вместе с конкретным снимком. В отчёте количество файлов CDN, количество локальных записей и количество сверенных тел выводятся независимо. Файлы `.record` и `.finalTemp` не считаются подтверждёнными телами.
