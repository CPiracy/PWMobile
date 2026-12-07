# Клиенты Perfect World Mobile

## Локальные Android-образцы

Источник — две папки версий в `C:\Users\admin\Documents\Perfect World Server\Perfect World Mobile`. Пакет, версия, code и SDK прочитаны из `AndroidManifest.xml`. Версия Unity находится со смещения `0x14` файлов `assets/bin/Data/globalgamemanagers` и `assets/bin/Data/level0`. Заголовок `assets/bin/Data/Managed/Metadata/global-metadata.dat` начинается с `AF 1B B1 FA`, затем идёт целочисленная версия little-endian. В обеих папках версий по одному APK. Отдельных OBB и каталогов кэша рядом нет.

| Сборка | Пакет и versionCode | SDK min/target | Unity и metadata | Файл и размер |
|---|---|---|---|---|
| RU 1.265.1 | `com.pwrd.pwmru`, 23 | 19/28 | `5.6.5p4`, 23 | `com.pwrd.pwmru.23.apk`, 82 548 286 байт |
| Global 1.581.0 | `com.pwrd.pwm`, 113 | 21/31 | `2017.4.34f1`, 24 | `com.pwrd.pwm.apk`, 110 292 411 байт |

| Сборка | ABI `libil2cpp.so` | SHA-256 APK |
|---|---|---|
| RU 1.265.1 | `armeabi-v7a`, `x86` | `BE1D8FCB8CD8B75A6D2A921289FF250EB7F8C9CA5B867C16A87FA86609DE6043` |
| Global 1.581.0 | `arm64-v8a`, `armeabi-v7a` | `84CAF25BA31B75A802E0052244B5A1652A57AD6B2BA32ABD15FB1039CC2152C6` |

- В обоих APK есть DEX, Java-классы запуска `com.wanmei.pwim.UnityPlayerApplication` и `UnityPlayerActivity`, нативные библиотеки и сериализованные данные Unity.
- RU дополнительно содержит `assets/bin/Data/Managed/SymbolMap-ARMv7`, `SymbolMap-x86` и `libxlua.so`. Четыре файла в `lib/x86/` имеют ARM ELF `e_machine=40`, включая `libnetworkbase.so` и `libuploadnetwork.so`. Для исследования RU взят ARMv7. Запуск x86 с этим набором пока не проверен.
- `libnetworkbase.so` и `libuploadnetwork.so` для ARMv7 побайтно совпадают между двумя старыми APK по SHA-256. У Global их нет в каталоге `arm64-v8a`. Роль этих библиотек в игровом сеансе пока неизвестна.
- `assets/domain.json` обнаружен у Global. Ключи `client`, `logx1`, `logx2` дают точку входа для поиска читателей конфигурации. Значение этих маршрутов для игрового протокола не установлено.

## Скачанные официальные Android-клиенты

Проверка каналов от 3 декабря 2026 года. Все три APK сохранены в `C:\Users\admin\Documents\Codex\2026-12-03\new-chat\work\mobile-sources`. Размеры и SHA-256 сверены после загрузки. У каждого пакета проверены подпись v2 и дайджест защищённых секций APK. Значения `versionName` и `versionCode` прочитаны из скачанных файлов.

| Регион | Источник и дата файла | Пакет, версия, code | Unity / metadata | ABI IL2CPP |
|---|---|---|---|---|
| RU | Прямой APK INFIPLAY от 22.09.2026 UTC. [Сайт издателя](https://pwm.infiplay.com/) | `com.pwrd.pwmru`, 1.781.3 (1010) | 2022.3.62f3 / 31 | ARM64 и ARMv7 |
| Global | Huawei AppGallery от 09.11.2026 UTC. [AppGallery](https://appgallery.huawei.com/app/C102114333), [APK](https://appgallery.cloud.huawei.com/appdl/C102114333) | `com.pwrd.pwm`, 1.799.0 (17990) | 2022.3.62f3 / 31 | ARM64 и ARMv7 |
| Global | Официальная установка Google Play с телефона, от 04.12.2026. Сохранены APK и два OBB. [Google Play](https://play.google.com/store/apps/details?id=com.pwrd.pwm) | `com.pwrd.pwm`, 1.799.0 (252) | Метаданные совпадают с AppGallery | Проверен ELF ARM64 |
| CN | Tencent MyApp, 22.10.2026. MD5 пакета совпал со значением Tencent `4076A6275AEFB3F235D9D160F4AF71B6`. [Карточка Tencent](https://sj.qq.com/appdetail/com.tencent.wmsj), [дистрибутив](https://a.app.qq.com/o/simple.jsp?pkgname=com.tencent.wmsj) | `com.tencent.wmsj`, 1.818.0 (18180) | 2022.3.24f1 / нестандартный заголовок | ARM64 |

| Файл | Размер, байт | SHA-256 |
|---|---:|---|
| `RU-INFIPLAY-pwm-v1.781.3-C1010-20260915114436.apk` | 1 621 468 953 | `6EB979620BF155C263253E93EA578AD1A5349554F04CF0A6953848540D6388CA` |
| `Global-AppGallery-C102114333.apk` | 1 974 479 306 | `409F17D5AA2B43285EB32D8D66DFB24FF4D125D8B8E640B597F84258A99FBAF9` |
| Google Play `base.apk` | 84 318 932 | `AFF0D52A2B4185064058C14DA4D330FF7FE9034E1FA919B012F186444B95283A` |
| `main.252.com.pwrd.pwm.obb` | 2 109 216 804 | `F2EE8B2F9990E60B735DAFBF1E417D5CF5D40FB43A155977CD051758502B504B` |
| `patch.252.com.pwrd.pwm.obb` | 1 839 489 813 | `00397495A68E94A9391C24DCABA49B3043D8EE743DA8819595A93CC8725AA26F` |
| `CN-Tencent-com.tencent.wmsj_1.818.0.apk` | 1 958 436 007 | `7ADD980AC14F882BAD481977649976CF144423EB453EF4FDCA277D0A216DC489` |

Сертификат свежего RU имеет тот же SHA-256, что и у локального RU 1.265.1 (`DECC395F2AE7DB64F381C965E4791E2DD930077B0BDF30AAC4A2B630BC502E67`). У AppGallery Global отпечаток `01F57F29E60D1AC64DEA279D89C8C16967DD7F88D7147A67633B6B4C10E3C679`. У Google Play и старого локального Global совпадает отпечаток `7B7C1FB5BB656D10792EECECFDD4AA28E348E5F246B261E83B9D2595FCD8CD5D`. У CN отпечаток `5F2B146F64CAFE3CC3D428EF197D992708FC63108A782253DCFB5BB7EAA4DBB6`. [APK Signature Scheme v2](https://source.android.com/docs/security/features/apksigning/v2).

### Кэш и контейнеры

| Встроенные данные | RU 1.781.3 | Global 1.799.0 | CN 1.818.0 |
|---|---:|---:|---:|
| `assets/`, суммарный размер в APK | 1 494 922 694 | 1 846 485 593 | 1 838 029 894 |
| `assets/ResData/common/deps.data`, байт | 788 166 369 | 823 085 398 | 834 557 604 |
| `assets/ResData/common/logindepstexture.data`, байт | 303 865 245 | 309 602 146 | 484 901 734 |

Оба файла `ResData/common` в APK из таблицы начинаются с `UnityFS` и имеют версию заголовка 8. Google Play устанавливает ресурсы отдельно в виде двух OBB. INFIPLAY и Perfect World Games описывают докачку в Android-клиенте перед входом. Для CN опубликованы инструкции по загрузке ресурсов после запуска. [Инструкция INFIPLAY](https://infiplay.com/forum/thread/view?id=4606), [ответ разработчика в Google Play](https://play.google.com/store/apps/details/Perfect_World_Mobile?hl=tr&id=com.pwrd.pwm), [инструкция CN](https://game.xiaomi.com/viewpoint/1138058291_1635340042282_11).

Google Play `patch.obb` содержит 32 882 файла. У 32 881 совпадают путь, размер и CRC с APK AppGallery. `common/table.data` совпадает дополнительно по SHA-256. `main.obb` содержит 976 файлов `ResData`, каждый совпал по размеру и MD5 с записью Sub в ASTC и PVRETC. APK Google Play и AppGallery содержат одинаковый `global-metadata.dat`, а ELF ARM64 различаются по SHA-256. [Проверка CDN и запуска Google Play](cdn-resources.md#сверка-отдельного-канала-google-play).

### Проверка штатной докачки от 3 декабря 2026 года

RU и Global запускались на отдельном Android 14 Google APIs в WSL с KVM. Архитектура гостя x86_64, код ARM64 выполнялся через `libndk_translation`. Для RU и Global штатный загрузчик выбрал ASTC и завершил обязательную докачку до окна входа. CN прошёл этот этап на физическом ARM64 Android 16.

| Сборка | Ревизия в APK → ревизия после докачки | Экспортировано из `ResData` | Источник |
|---|---|---|---|
| RU 1.781.3 / INFIPLAY | 3500 → 3561 | 113 файлов, 106 552 167 байт | [Манифест RU](https://cdn-pwm.infiplay.com/1781/res_zs/res/Android/ASTC/UpdateResPackage/Update.info) |
| Global 1.799.0 / AppGallery | 3700 → 3715 | 65 файлов, 77 826 811 байт | [Манифест Global](https://patch.playperfectworld.com/1799/res_zs/res/Android/ASTC/UpdateResPackage/Update.info) |
| CN 1.818.0 / Tencent | 0 → 1.818.0.75 (Dolphin, ASTC) | 240 файлов, 70 728 164 байта. Из них 239 сверены с `Update.info`. | [Прогон на Samsung](cn-startup.md#запуск-на-физическом-телефоне) |

После принятия условий Tencent в тестовом профиле CN 1.818.0 вышел на `com.tencent.wmsj/.MyUnityPlayerActivity`. На двух образах Google APIs x86_64 (Android 14 и 16) `adb logcat -b crash` фиксирует `SIGABRT` с сообщением `Guest call didn't restore sp` в `libndk_translation.so`.

Android 8.1 ARM64 на том же x86_64-хосте загрузился при прямом запуске штатного `qemu-system-aarch64-headless` из Google Emulator 37.3.10 с `-accel off -qemu -machine type=virt,accel=tcg`. В госте `uname -m` вернул `aarch64`, а `ro.dalvik.vm.native.bridge` — `0`. При потоковой установке через ADB за несколько минут считалось около 43 МБ из 1 958 436 007 байт. Для локальной установки тот же APK записали на виртуальную SD-карту и сверили SHA-256. Образ Android 14 ARM64 r14 в этом же режиме аварийно перезапускается после `Run /init as init process`, код `0x0000000b`.

Пакет 1.818.0 (18180) установился на Android 8.1 ARM64 через `pm install -S` с SD-карты, смонтированной только для чтения. После касания кнопки согласия `logcat` зафиксировал переход от `com.tencent.wmsj/.PrivacyActivity` к `com.tencent.wmsj/.MyUnityPlayerActivity`, затем `SIGSEGV` (`SEGV_MAPERR`) в `libunity.so`, кадр `#00 pc 0x97bdc0`. Каталог внешних файлов клиента оставался пустым.

В шапке темы о CN-клиенте указаны QQ и WeChat для входа в игру. В строках `AndroidManifest.xml` версии 1.818.0 обнаружены `com.tencent.wmsj.wxapi.WXEntryActivity`, `com.tencent.mobileqq` и `com.tencent.tauth.AuthActivity`. [Тема 4PDA](https://4pda.to/forum/index.php?showtopic=913476&st=420).

Для `download.1.919937361.cs.gcloud.qq.com` и `puffer.5.919937361.cs.gcloud.qq.com` из `resources.arsc` системный DNS и Google Public DNS вернули одни и те же два IP. В ручной проверке на Windows истекло ожидание TCP на порту 443. На порту 80 TCP-соединение установилось, HTTP-заголовки в ответ на `HEAD /` для первого хоста не пришли. Штатные запросы Dolphin и инициализация Puffer с телефона по Wi‑Fi прошли без отдельного китайского прокси.

На Android 16 в каталоге `files/il2cpp/Metadata` появился `global-metadata.dat` размером 37 152 224 байта. Его SHA-256 `AA31E3C079BF916CB4B800E0D95E4DBC3BB7053AF074A713319465F753831C46` совпал с `assets/bin/Data/Managed/Metadata/global-metadata.dat` из APK. Для анализа IL2CPP этот файл уже доступен в исходном APK.

Каждый экспортированный файл из ResData совпал по размеру и MD5 с записью CDN. В публичном манифесте Global 2 292 записи, в том числе несколько локалей. В локальном `VersionData/Update.info` сохранены выбранные приложением 65 записей, а ресурсы лежат в `ResData/EN` и `ResData/IFix`. У двух выгрузок один общий путь, `ResData/IFix/Assembly-CSharp.patch.bytes`, с разными MD5.

Первичные выгрузки RU и Global лежат в `work/mobile-caches`. Каждый набор включает снятые через `adb pull` каталоги `ResData` и `VersionData` из `/sdcard/Android/data/<package>/files`, а также копии публичных манифестов. Снимок CN сохранён рядом с соответствующим APK вместе с файлами Dolphin CDN и служебным EIFS. При повторении сверять пакет, версию APK и профиль текстур. [Состав клиентских CDN-снимков](cdn-resources.md).

### Другие издания в Google Play

У Global (`com.pwrd.pwm`) и INFIPLAY RU (`com.pwrd.pwmru`) в Google Play указана доступность на Windows. Обе загрузки найдены в обычном клиенте Google Play Games. Локальный порт ADB на Windows появился со статусом устройства `offline`. Выгрузка и совпадение версии, подписи, ABI и состава комплекта с Android пока не подтверждены. Google документирует ADB для отдельного Developer Emulator. [Global](https://play.google.com/store/apps/details?id=com.pwrd.pwm) · [INFIPLAY RU](https://play.google.com/store/apps/details?id=com.pwrd.pwmru) · [Developer Emulator](https://developer.android.com/games/playgames/pg-emulator)

Официальная HTTPS-ссылка Huawei AppGallery вернула 206 и тип APK при проверке первых 48 байт. Это отдельный Global-пакет по каналу AppGallery. [APK Huawei](https://appgallery.cloud.huawei.com/appdl/C102114333)

Китайская локаль Global доступна в меню и опубликована на CDN Global. Tencent `com.tencent.wmsj` имеет собственный канал ресурсов и вход QQ/WeChat. Тайваньский `完美世界M` выпускает IWPLAY WORLD под пакетом `tw.com.iwplay.pwm`. Поддержка этих изданий нужна для совместимости с соответствующим клиентом, а китайский интерфейс можно проверять на Global. [Языки Global](global-locales.md) · [Tencent](cn-startup.md) · [完美世界M](https://play.google.com/store/apps/details?id=tw.com.iwplay.pwm)

`Perfect World: Ascend` выпускает PILI STARSHIP под пакетом `com.ps.perfectworlda.global`. Карточка позиционирует игру как переосмысление классической Perfect World. Сравнение протокола и совместимость с сервером этого проекта остаются за пределами сверки карточек. [Perfect World: Ascend](https://play.google.com/pc-store/games/details?id=com.ps.perfectworlda.global)

## Windows / Steam

| Атрибут | Значение |
|---|---|
| Название в магазине и издатель | Perfect World M, PERFECT WORLD GAMES |
| App / Depot | `2715240` / `2715241` |
| Последний public Build / Manifest | `14324838` / `8903412628987996222` |
| Размер файлов депо | 18,02 GiB по SteamDB |
| Исторический пакет | `971927`, `Free on Demand`, статус `Unavailable` |

Steam пометил игру как снятую с продажи. Штатный `app_info_print 2715240` подтвердил `app_retired_publisher_request=1` и ID public-манифеста. Официальный SteamCMD с проверенной Authenticode-подписью Valve вошёл анонимно, вернул `Depot download failed : missing license for depot (No subscription)` с кодом 7. Прямой анонимный GET манифеста на CDN Valve вернул HTTP 401. Получение с действующей исторической лицензией в этой проверке не выполнялось. [Карточка Steam](https://store.steampowered.com/app/2715240/), [пакет в SteamDB](https://steamdb.info/sub/971927/), [справка Valve](https://partner.steamgames.com/doc/store/retire_app#faq).

Манифест перечисляет 114 DLL в `Build/PerfectWorld_Data/Managed/`. В их числе `Assembly-CSharp.dll` (33,69 MiB), `Assembly-CSharp-firstpass.dll`, `IFix.Core.dll`, `mscorlib.dll` и `UnityEngine.CoreModule.dll`. Вместе с `Build/MonoBleedingEdge/EmbedRuntime/mono-2.0-bdwgc.dll` это подтверждает компоновку Unity Mono. Доступность тел интересующих методов и эквивалентность сетевой логики Android пока не проверены. [Список файлов манифеста](https://steamdb.info/depot/2715241/).

**Кому написать.** Поддержка PERFECT WORLD GAMES, `pwmglobalservice@pwrd.com`. Просьба — передать команде выпуска Steam-версии запрос на доступ к Build `14324838` для локального статического исследования совместимости. Если команда может поделиться частью сборки, запросить архив `Build/PerfectWorld_Data/Managed/` с SHA-256 и разрешением на изучение. Владельцу прежней лицензии доступна проверка пакета `971927` через Steam Support. [Контакт издателя в Steam Store API](https://store.steampowered.com/api/appdetails?appids=2715240&l=english&cc=us), [Steam Support по App 2715240](https://help.steampowered.com/en/wizard/HelpWithGame/?appid=2715240).
