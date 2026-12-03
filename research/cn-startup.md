# Проверка ресурсов при запуске CN 1.818.0

В исходном APK включён `isEnableUpdate=1`. На физическом ARM64 Android штатный клиент применил обновление Dolphin до `1.818.0.75` и инициализировал Puffer до входа через QQ или WeChat. [Официальный APK Tencent](https://sj.qq.com/appdetail/com.tencent.wmsj), [прогоны клиента](clients.md#проверка-штатной-докачки-от-3-декабря-2026-года).

## Порядок запуска

Исходный `com.tencent.wmsj` 1.818.0 (18180) содержит ARM64 `libil2cpp.so`. SHA-256 APK `7add980ac14f882bad481977649976cf144423eb453ef4fdca277d0a216dc489`.

| Этап | Место проверки |
|---|---|
| Android показывает согласие перед запуском Unity | `AndroidManifest.xml` назначает `PrivacyActivity` точкой входа. `PrivacyActivity$2.onClick` сохраняет boolean и запускает `MyUnityPlayerActivity` в `classes2.dex` по `0x2d73ac`–`0x2d73ea`. |
| Unity загружает начальную сцену | В `globalgamemanagers` первая сцена `LaunchScene`, вторая `LoginScene_do`. В `level0` включены `LaunchSceneLogic` с PathID 435 и `DolphinUpdateController` с PathID 603. |
| Начальная сцена запускает проверку | `LaunchSceneLogic.Update` вызывает `BeginCheckRes` по `0x422d638`. Ветка `IsEnableUpdate` приводит к `DoStartAppUpdateWithFirstExtract` по `0x422d020`. `AppExitUpdate` вызывает `DoStartSourceUpdateWithFirstExtract` по `0x4306a28`. |
| Успешная проверка приводит к предзагрузке | Вызов `GenMD5CompareResult` по `0x422d850` получает `OnCheckResultOk`. Он вызывает `FinishCheckRes(true)` по `0x422d8c8`. Затем идут `LoadServerList` по `0x422d0d4` и `LoadCommonAssets` по `0x422ea70`. |
| Завершение предзагрузки открывает сцену входа | `OnLoadAsset` вызывает `PreloadAssets` по `0x422d2b8`. `OnPreloadFinish` вызывает `GameManager.EnterLoginScene` по `0x422dc48`. Следом `LoginSceneLogic.Start` вызывает `OpenLoginUI` по `0x42315d4`. |
| Клиент обращается к SDK входа | `LoginController.Awake` имеет ветку `AutoLogin` по `0x3b0d4bc`. Кнопки вызывают `LoginForQQ` по `0x3b1079c` и `LoginForWX` по `0x3b10860`. |

Адреса после этапа Android относятся к виртуальным адресам в исходном ARM64 ELF. Три отложенных вызова в цепочке предзагрузки проверены по `.rela.dyn`. Ячейки `0x8136020`, `0x8136090`, `0x8136010` разрешились в `OnCheckResultOk`, `OnLoadAsset`, `OnPreloadFinish` с RID 83473, 83467 и 83476. В `classes.dex` Java-обёртки `UpdateInterface.initUpdateHandle` по `0x76cc40` и `checkAppUpdate` по `0x76cb3c` делегируют проверку Dolphin. [Tencent Dolphin](https://gcloud.tencent.com/pages/products/dolphin.html).

## Когда запускается Puffer

`PufferUpdateController.Awake` вызывает `Init` по `0x430b554`. При успешной инициализации `OnInitReturn` вызывает `InitFileList` по `0x430c2a0`, где клиент сверяет список с `Tab_PufferFilesSetting`. Вызовы `TryStartDownLoad` найдены в `ServerChooseWindow.LoginResult` по `0x3bd547c`, в `RoleChooseWindow.OnEnable` по `0x3bbe07c` и после некоторых результатов `DolphinSubResUpdateController` по `0x43038a4` и `0x4304da4`. При проверке шести встроенных сцен, их `sharedassets*.assets` и 16 префабов входа прямой экземпляр этого `PufferUpdateController` не найден. [Tencent Puffer](https://intl.gcloud.tencent.com/pages/products/puffer.html).

## Запуск на физическом телефоне

3 декабря 2026 года оригинальный `com.tencent.wmsj` 1.818.0 (18180) установлен через ADB на Samsung SM-S908B с Android 16 и ARM64. После экранов согласия Android и Unity клиент выбрал ASTC, канал Dolphin `1432`, и подключился по доступному Wi‑Fi без отдельного китайского прокси. Снимок сделан на экране входа QQ или WeChat без входа в аккаунт.

| Наблюдение | Проверка |
|---|---|
| Dolphin обновил ресурсы до `1.818.0.75` | `ResVersion.txt`, версия на экране входа, размеры и MD5 двух CDN-объектов из `filelist.json` |
| Все 239 записей `Update.info` есть в `ResData` | Размер и MD5 совпали для 70 727 246 байт. Дополнительно выгружен `ResData/model/pbrmodel/model` размером 918 байт, отсутствующий в `Update.info`. |
| Puffer инициализировался до входа | `LoginController.Awake`, `DoInitActionSuccess` с сообщением `Puffer init success` и создание `puffer_res.eifs` размером 7 826 609 байт |
| Загрузку тел Puffer на экране входа не наблюдали | `puffer_temp` пуст, `PufUpdate.info` отсутствует, расчётная карта загрузки в EIFS нулевая. |

В `puffer_res.eifs` первые 504 байта подтверждаются MD5 в 40-байтовом футере. По смещению 504 начинается `nifs`. Оба заголовка согласуются с виртуальным размером 3 752 269 999 байт, блоком 16 384 байта и длиной карты 228 783 байта. Диапазон `[7597786, 7826569)` перед футером целиком нулевой. Это служебное состояние контейнера. В снимке и в списке Dolphin адрес загрузки тела Puffer не подтверждён. [Схема EIFS Tencent, слайд 21](https://mc.qcloudimg.com/static/pdf/ec3708549385da26dc4af6acb3306a14/docfile.pdf#page=21).

### После входа через WeChat

Штатный вход дошёл до `LoginController.OnSDKLogin`. С выбранным сервером 672 нажатие `登录游戏` открыло экран создания персонажа. На нём запустилась загрузка базовых ресурсов через `DolphinSubResUpdateController`. Клиент получил архив канала 1701, записал `SubResVersion.txt` со значением `1.818.0.1` и сообщил `OnNoticeUpdateSuccess`.

После распаковки появились `SubUpdate.info` и `PufUpdate.info`, а Puffer начал докачку в `puffer_temp`. Файлы обеих стадий появились в `ResData/sub_ResData` ещё на экране создания персонажа. Три итоговых индекса CN содержат 2 034 записи. Для каждой сохранённой копии проверены размер и MD5. Встроенный Unity-манифест вместе с выгрузкой покрывает 33 314 имён пакетов и все цели из 66 715 ссылок на зависимости. [Состав и проверка копии](cdn-resources.md#cn-18180).

Ветвь `DolphinGrayUpdateController` передаёт выбранный мир в `UpdateInitInfo.worldId` и выставляет `grayUpdate` по `0x4300860` и `0x4300870` для приложения, а также по `0x42ffbdc` и `0x42ffbec` для ресурсов. Хост и канал `1432` общие с обычным обновлением. Прогон проверял штатные каталоги клиента для одного выбранного мира.

## Контроль нативного ARM64-окружения

На хосте x86_64 проверены образы AOSP ARM64 в Android Emulator 37.3.10 с программной эмуляцией TCG. Android 12 r03 с добавленной SD-картой переставал загружаться на поиске `/dev/block/by-name/super`. После удаления SD-карты системные разделы монтировались. Дальше служба `keystore2` завершалась с `SIGSEGV` как на Cortex-A57, так и на `max`. В последнем прогоне верхний кадр `PureSoftRemoteProvisioningContext::GenerateBcc`, `libpuresoftkeymasterdevice.so+0xc438`. Это сбой Android до установки APK. [Как эмулятор определяет загрузочный диск](https://android.googlesource.com/platform/external/qemu/+/refs/heads/emu-master-dev/android/emu/avd/src/android/avd/info.c).

Android 11 r02 без SD-карты дошёл до подготовки `/data` и запуска системных служб. При повторном холодном старте с этим диском `zygote` дважды завершился с `SIGSEGV`. ADB оставался `offline`, контроль `sys.boot_completed=1` не получен. Пакет CN в этом профиле не запускался. [Подключение Android по ADB](https://developer.android.com/studio/run/device/).

## Воспроизведение

`inspect_cn_entry.py` читает исходный APK средствами стандартной библиотеки Python. Он восстанавливает 238 514 последовательных method RID `Assembly-CSharp.dll`, находит единственный соответствующий модуль в ELF и проверяет восстановленные указатели по исполняемым сегментам. Режим `--incoming` печатает адреса прямых переходов AArch64 и сопоставляет место вызова с ближайшим предшествующим адресом метода. Косвенные вызовы и исполняемые IFix-замены требуют отдельной проверки. [Формат записей IL2CPP](https://github.com/Perfare/Il2CppDumper/blob/master/Il2CppDumper/Il2Cpp/Il2CppClass.cs).

```sh
python experiments/inspect_cn_entry.py /path/to/CN.apk '^(LaunchSceneLogic|LoginSceneLogic|PufferUpdateController)\.(BeginCheckRes|FinishCheckRes|OnPreloadFinish|Start|Init|OnInitReturn)$'
python experiments/inspect_cn_entry.py /path/to/CN.apk '^(GameManager\.EnterLoginScene|DolphinUpdateController\.DoStartAppUpdateWithFirstExtract|PufferUpdateController\.TryStartDownLoad|MSDKManager\.(AutoLogin|LoginForQQ|LoginForWX))$' --incoming
```
