# Сетевые маршруты Android APK Perfect World Mobile

Срез исходных APK, опубликованных каталогов и сохранённых прогонов на 4 декабря 2026 года. `Наблюдение` означает записанный HTTP-запрос либо результат сохранённой загрузки. `Код` означает вызов или формирование маршрута в клиенте. `Ресурс` означает значение из ресурсов APK. `Строка` означает URI, найденный в APK без подтверждённого вызова. Символ `—` в колонке метода означает, что метод не установлен. Имена в `{…}` обозначают переменные. [Происхождение APK](clients.md) · [Сетевой транспорт](network.md)

| Обозначение | APK | `versionName` / `versionCode` |
|---|---|---|
| AG | Global AppGallery `com.pwrd.pwm`, `Global-AppGallery-C102114333.apk` | `1.799.0` / `17990` |
| GP | Global Google Play `com.pwrd.pwm`, `base.apk` и два OBB | `1.799.0` / `252` |
| RU | INFIPLAY `com.pwrd.pwmru`, `RU-INFIPLAY-pwm-v1.781.3-C1010-20260915114436.apk` | `1.781.3` / `17813` |
| CN | Tencent MyApp `com.tencent.wmsj`, `CN-Tencent-com.tencent.wmsj_1.818.0.apk` | `1.818.0` / `18180` |
| G113 | Сохранённый Global `com.pwrd.pwm.apk` | `1.581.0` / `113` |
| RU23 | Сохранённый RU `com.pwrd.pwmru.23.apk` | `1.265.1` / `23` |

CN Xiaomi имеет совпадающие имена, размеры и CRC32 членов ZIP с Tencent и совпадающий SHA-256 `AndroidManifest.xml`. Метки CN в таблицах относятся к прочитанному APK Tencent. Для GP отдельно прочитаны `resources.arsc` и журналы докачки. У GP и AG совпал SHA-256 `global-metadata.dat`, а ARM64 `libil2cpp.so` различаются. [Сверка CN](cdn-resources.md#cn-18180) · [Сверка Google Play](cdn-resources.md#сверка-отдельного-канала-google-play)


## Реестр маршрутов


`{cdn}` равен `https://patch.playperfectworld.com/1799` для AG и GP и `https://cdn-pwm.infiplay.com/1781` для RU. `{res}` равен `{cdn}/res_zs/res/Android/{texture}`, где в сохранённых каталогах `{texture}` принимает `ASTC` и `PVRETC`. `1799` и `1781` — сегменты URL. Ревизия, возвращаемая `ResVersion.txt`, равна `3715` и `3561` соответственно. `GET` отмечен по журналу клиента или сохранённой загрузке. Проверочный `HEAD` относится к отдельным замерам. [Каталоги CDN](cdn-resources.md) · [Чистый запуск AG](global-local-bootstrap.md)

В таблице 575 строк, включая параметры CDN, пути из APK, SDK и игровой TCP. Для того же пути отдельные строки могут показывать разные query или заголовки и их привязку к APK.

У CDN `{cdn}` и `{res}` обозначают полные префиксы из первого абзаца реестра. Аннотации Retrofit задают метод и путь. Переменные с окончанием `_origin` означают базовый адрес соответствующего SDK. Для AG повтор конфигурации связывает ветку `POST /c/api/config/getV2` с разрешением `mapi.pilistarship.com`, а полный HTTP-запрос к издателю в этом опыте отсутствует. `store.xsolla.com` присутствует в RU и G113. Наличие аннотации показывает реализованный метод SDK. Его вызов игровым интерфейсом требует отдельного свидетельства.

В колонке параметров `поля формы map` соответствует Retrofit `@FieldMap` с `Content-Type: application/x-www-form-urlencoded`, когда указан `@FormUrlEncoded`. `@Body` указывает аргумент тела без подтверждённой здесь схемы. Метки `query` у строк из APK показывают имена ключей после `?`, включая ключи с фиксированными значениями. Значения учётных, платёжных и идентифицирующих параметров опущены. Сведения об относительных строках относятся к тому ZIP-члену, который указан в последней колонке.

| Группа | Метод | Маршрут | Параметры | Клиент и основание |
|---|---|---|---|---|
| CDN | `GET` | `{res}/{layer}/{asset_path}` | `{layer}` — `UpdateResPackage`, `SubResPackage` или `PufResPackage`. `{asset_path}` — относительный путь из индекса выбранного слоя с каталогами и расширением. Для части загрузок сохранены ответы `206` на `Range: bytes={start}-{end}`. | AG, GP, RU. Индексы трёх слоёв, сохранённые тела, код `UpdateHelper`, `SubPackUpdateHelper`, `PufferUpdateController`. [CDN](cdn-resources.md) · [Вызовы загрузки](dynamic-resources.md#другие-каналы) |
| CDN | `GET` | `{res}/UpdateResPackage/ResVersion.txt` | `{cdn}`, `{texture}` | AG, GP, RU. Код проверки версии, записи клиентских запусков, сохранённые файлы ревизий. [Вызов](client-entry.md) · [Контроль запуска](local-lab.md) |
| CDN | `GET` | `{res}/UpdateResPackage/Update.info` | `{cdn}`, `{texture}` | AG, GP, RU. Сохранённые индексы обоих профилей. Для AG также записан запрос APK. [Снимки](cdn-resources.md) · [HTTP-прогон](global-local-bootstrap.md#наблюдения-http-прогона) |
| CDN | `GET` | `{res}/SubResPackage/SubResVersion.txt` | `{cdn}`, `{texture}` | AG, GP, RU. Сохранённые файлы версий обоих профилей. [CDN](cdn-resources.md) |
| CDN | `GET` | `{res}/SubResPackage/SubUpdate.info` | `{cdn}`, `{texture}`. В AG наблюдался `Range: bytes={start}-{end}` и `206`. | AG, GP, RU. Сохранённые индексы, запросы AG и GP, профиль RU по снимку. [CDN](cdn-resources.md) · [Запуск AG](global-runtime.md) |
| CDN | `GET` | `{res}/PufResPackage/PufResVersion.txt` | `{cdn}`, `{texture}` | AG, GP, RU. Сохранённые файлы версий обоих профилей. [CDN](cdn-resources.md) |
| CDN | `GET` | `{res}/PufResPackage/PufUpdate.info` | `{cdn}`, `{texture}`. В AG наблюдался `Range: bytes={start}-{end}` и `206`. | AG, GP, RU. Сохранённые индексы и запрос AG на локальное зеркало. [CDN](cdn-resources.md#локальная-раздача) |
| CDN | `GET` | `{res}/Review.txt` | В журнале AG `ASTC` | AG. Локальное зеркало записало `404`. [HTTP-прогон](global-local-bootstrap.md#наблюдения-http-прогона) |
| CDN | `GET` | `{res}/ReviewDownload.txt` | В журнале AG `ASTC` | AG. Локальное зеркало записало `404`. [HTTP-прогон](global-local-bootstrap.md#наблюдения-http-прогона) |
| CDN | `GET` | `{res}/ForceUpdate.txt` | В журнале AG `ASTC` | AG. Локальное зеркало записало `404`. [HTTP-прогон](global-local-bootstrap.md#наблюдения-http-прогона) |
| CDN | `GET` | `{res}/UpdateResPackage/config.txt` | `{cdn}`, `{texture}` | AG запросил ASTC на локальном зеркале и получил `404`. Для GP с официального CDN сохранены совпадающие ответы `200` для ASTC и PVRETC. [Запуск AG](global-local-bootstrap.md#наблюдения-http-прогона) · [Сверка GP](cdn-resources.md#сверка-отдельного-канала-google-play) |
| CDN, миры | `GET` | `{cdn}/conf/serverlist/{list_file}` | Для AG `Android_HW.txt`, для GP `Android_ZS.txt`, для RU `Android_XScolla.txt`. | AG, GP, RU. `getServerListPath` в ресурсах и запросы соответствующих клиентов. [Список миров](client-entry.md#откуда-берутся-адреса) · [Сверка GP](cdn-resources.md#сверка-отдельного-канала-google-play) |
| CDN, миры | `GET` | `https://patch.playperfectworld.com/1799/conf/serverlist/NewServerList_ZS.txt` | Путь фиксирован для обеих текущих сборок Global. | AG, GP. `getNewServerListPath`, запрос AG, сохранённый ответ для GP. [Список миров](client-entry.md#откуда-берутся-адреса) · [Сверка GP](cdn-resources.md#сверка-отдельного-канала-google-play) |
| CDN, объявления | `GET` | `https://patch.playperfectworld.com/1799/res_zs/notice_{locale}/Android_Notice/Android_Notice.txt` | Сохранены `{locale}` `EN`, `ES`, `FR`, `PT`, `KR`, `GER`, `CN`. | AG запросил EN на локальном зеркале и получил `404`. В снимке GP семь официальных ответов `200`. [Сверка GP](cdn-resources.md#сверка-отдельного-канала-google-play) · [Зеркало AG](cdn-resources.md#локальная-раздача) |
| CDN, видео | `GET`, проверочный `HEAD` | `https://patch.playperfectworld.com/1799/res_zs/skilleffectpreview/Preview_YYJL_{suffix}.mp4` | `{suffix}` из `Tab_ProfessionConfigMix.PreviewSuffix`, 15 значений. | AG · `UIPreview.GetUrl`, `Tab_Preview[20001]` и сохранённые MP4. GP · `getSkillEffectPreviewPath` в ресурсах и 15 MP4 из снимка. У RU таблицы Preview JD/HJ пусты. [Ветка предпросмотра](dynamic-resources.md#другие-каналы) · [Снимок GP](cdn-resources.md#сверка-отдельного-канала-google-play) |
| CDN, CN | `GET` | `http://wmydsy-ws.wmupd.com/wmydserverlist/serverlist/ServerCloseTip.txt` | Фиксированный путь | CN. Сохранён ответ 56 байт. Первый хост также находится в `getCDNUrlList` и `getCDNIP`. [CN CDN](cdn-resources.md#cn-18180) |
| CDN, CN | `GET` | `https://down.qq.com/wmsj/{project}/{channel}/cures/{revision}/{archive}.ifs` | `{project}` `919937361`. Сохранены пары `{channel}/{revision}` `1432/1.818.0.75` и `1701/1.818.0.1`. `{archive}` берётся из `filelist.json`. `Range` подтверждён при архивной выгрузке. | CN. `bkurl` из двух сохранённых `filelist.json`, загруженные архивы, сверка размеров и MD5. `url` в тех же файлах содержит HTTP-вариант. [Dolphin](cdn-resources.md#cn-18180) · [После входа](cn-startup.md#после-входа-через-wechat) |
| CDN, CN | `GET` | `https://down.qq.com/wmsj/{project}/{channel}/cures/{revision}/{archive}.ifs.cures` | Те же переменные, суффикс оболочки `.ifs.cures`. | CN. `bkcurl` из двух `filelist.json`, сохранённые оболочки. `curl` содержит HTTP-вариант. [Dolphin](cdn-resources.md#cn-18180) |
| CDN, видео | `GET`, проверочный `HEAD` | `https://image.wmsj.qq.com/preview/Preview_YYJL_{suffix}.mp4` | `{suffix}` из таблицы профессий CN, 15 значений. | CN. Хост и формат в метаданных, имена в ресурсных таблицах, сохранены 15 MP4. Строка базового URL также есть в RU, где таблицы Preview пусты. [Предпросмотр](dynamic-resources.md#другие-каналы) |
| Путь из APK, CN | — | `wmydgonggao/Android_{value}/Android_{value}.txt` | Одинаковая подстановка `{0}` в имени каталога и файла. Значение для штатного CN в сохранённом HTTP-журнале не установлено. | CN. `resources.arsc`, `getNoticePath` `0x7f0e0048`. |
| Путь из APK, CN | — | `wmydserverlist/redirect/Android` | Настроенный относительный префикс, полный путь и параметры не установлены. | CN. `resources.arsc`, `getAppUpdatePath` `0x7f0e003b`. |
| Путь из APK, CN | — | `wmydtiyan/res/Android/Test` | Настроенный относительный каталог | CN. `resources.arsc`, `getResFolderPath` `0x7f0e004e`. |
| Путь из APK | — | `res_zs/res/Android/res/Android_HW.txt` | Относительный путь | AG. `resources.arsc`, `getAppUpdatePath` `0x7f1100f8`. |
| Путь из APK | — | `res_zs/res/Android/res/Android.txt` | Относительный путь | GP, G113. `resources.arsc`, `getAppUpdatePath` `0x7f1100e1` и `0x7f1000b8`. |
| Путь из APK | — | `res_zs/res/Android_XScolla.txt` | Относительный путь | RU. `resources.arsc`, `getAppUpdatePath` `0x7f1100e0`. |
| Путь из APK | — | `res_zs/res/Android.txt` | Относительный путь | RU23. `resources.arsc`, `getAppUpdatePath` `0x7f1000b9`. |
| Путь из APK | — | `conf/serverlist/Android_ZS.txt` | Относительный путь | G113, RU23. `resources.arsc`, `getServerListPath`. В G113 базовый CDN `patch.playperfectworld.com`, в RU23 — `cdn-pwm.infiplay.com`. |
| Путь из APK | — | `conf/serverlist/NewServerList_ZS.txt` | Относительный путь | G113. `resources.arsc`, `getNewServerListPath`. |
| Путь из APK | — | `res_zs/res/Android`, `res_zs/notice` | Относительный путь | G113, RU23. `resources.arsc`, `getResFolderPath` и `getNoticePath`. |
| Игровой мир | `TCP` | `{world_address}:{world_port}` | `{world_address}` и `{world_port}` из выбранной строки списка. `IsFreeFlow` выбирает второй адресный слот. У соединения отсутствуют HTTP path, query и заголовки. | AG, RU · `SocketAPI.Connect` ARM64. У AG штатное соединение с опубликованным миром наблюдалось на `5222`. В RU `3341` указан у 22 из 28 адресных полей. GP · получен список миров, соединение в мир пока не измерено. [Код подключения](client-entry.md) · [Прогон AG](global-runtime.md#контроль-игрового-соединения) · [Сверка GP](cdn-resources.md#сверка-отдельного-канала-google-play) |
| SDK WPSDK | `POST` | `https://translation.googleapis.com/language/translate/v2` | Тело с полями формы по `@FieldMap`. `key` — имя параметра в построителе запроса. | AG, GP, RU, G113 · код WPSDK, вызов `POST @Url`. RU23 · строка `classes2.dex`. |
| SDK голос, журнал | — | `https://harmony-global.voice.gcloudsdk.com:443/report_record` | Фиксированный путь из журнала инициализации | AG, RU · URL в `pwm-full-audit/cold-start/{global,ru}.log`. GP · исходный хост в конфигурации SDK, полный маршрут в прогоне GP не подтверждён. |
| SDK голос, журнал | — | `https://harmony-global.voice.gcloudsdk.com:443/report_query` | Фиксированный путь из журнала инициализации | AG, RU · URL в `pwm-full-audit/cold-start/{global,ru}.log`. GP · исходный хост в конфигурации SDK, полный маршрут в прогоне GP не подтверждён. |
| SDK Adjust | `POST` | `https://app.adjust.{tld}/ad_revenue` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildAdRevenuePackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://app.adjust.{tld}/sdk_click` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildClickPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://app.adjust.{tld}/event` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildEventPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://gdpr.adjust.{tld}/gdpr_forget_device` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildGdprPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://app.adjust.{tld}/sdk_info` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildInfoPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://app.adjust.{tld}/measurement_consent` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildMeasurementConsentPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://app.adjust.{tld}/session` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildSessionPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://subscription.adjust.{tld}/v2/purchase` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildSubscriptionPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://app.adjust.{tld}/third_party_sharing` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildThirdPartySharingPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Adjust | `POST` | `https://ssrv.adjust.{tld}/verify` | `{tld}` `com` или `io`, тело формирует SDK. | AG, GP, RU · `classes.dex`, `PackageBuilder.buildVerificationPackage`, `ActivityPackageSender.tryToGetResponse`, `UrlStrategy`. |
| SDK Xsolla | `WebSocket` | `wss://store-ws.xsolla.com/sub/order/status` | Фиксированный путь, содержимое сообщений здесь не установлено. | RU · `XStore.getOrderStatus` `classes4.dex`, `OkHttpClient.newWebSocket`. G113 · та же строка в `classes2.dex`. |
| SDK NAVER | `GET` | `{naver_origin}/batch` | тело `@Body` | G113 · `classes2.dex/BatchService.getBanners` |
| SDK NAVER | `POST` | `{naver_origin}/g/v1/nng` | тело `@Body` | AG, GP, RU · `classes4.dex/NNGAnalyticsService$ApiService.postLog` |
| SDK NAVER | `GET` | `{naver_origin}/glink/glink_open/v2/articles/{articleId}` | путь `articleId` · query `cafeId`, `puuid` | G113 · `classes2.dex/CafeArticleService.getArticleUrl` |
| SDK NAVER | `GET` | `{naver_origin}/glink/glink_open/v2/banners` | query `cafeId`, `puuid` | G113 · `classes2.dex/CafeBannerService.getBanners` |
| SDK NAVER | `GET` | `{naver_origin}/inapp_lounge/{loungeId}/now/{feedId}` | путь `feedId`, `loungeId` | AG, GP, RU · `classes4.dex/NNGCommunityWebService$ApiService.getArticleUrl` · G113 · `classes2.dex/NNGCommunityWebService.getArticleUrl` |
| SDK NAVER | `POST` | `{naver_origin}/jackpotlog{apiMode}/v1/logs` | путь `apiMode` · тело `@Body` | AG, GP, RU · `classes4.dex/JackpotService$ApiService.sendLog` · G113 · `classes2.dex/JackpotService.sendLog` |
| SDK NAVER | `POST` | `{naver_origin}/jackpotlog{apiMode}/v1/logs` | путь `apiMode` · query `client`, `events` | G113 · `classes2.dex/JackpotService.sendLog` |
| SDK NAVER | `POST` | `{naver_origin}/login/api/log.report` | query map map | AG, GP, RU · `classes4.dex/NidSchemeService.requestSchemeLog` |
| SDK NAVER | `GET` | `{naver_origin}/nid/me` | заголовок `Authorization` | AG, GP, RU · `classes4.dex/NidProfileService.getProfileMap, requestApi` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main/nng_main/sdk/web/auth` | query `redirectUrl` | AG, GP, RU · `classes4.dex/NNGCommunityWebOAuthService$ApiService.getAuthorizedUrl` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/nng_main/v1/community/lounge/{loungeId}/tempFeed/{tempFeedId}/feedId` | путь `loungeId`, `tempFeedId` | AG, GP, RU · `classes4.dex/NNGCommunityService$ApiService.getFeedId` · G113 · `classes2.dex/NNGCommunityService.getFeedId` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/quickMenu/{quickMenuId}/now` | путь `quickMenuId` · query `loungeId`, `offset` | G113 · `classes2.dex/NNGCommunityService.getArticles` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/v1/banners` | query `loungeId` | G113 · `classes2.dex/NNGBannerService.getBanners` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/v1/downtime` | query `loungeId` | G113 · `classes2.dex/NNGBannerService.getSorryBanners` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/v1/lounges/{loungeId}/boards` | путь `loungeId` | AG, GP, RU · `classes4.dex/NNGCommunityService$ApiService.getWritableCategory` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/v1/lounges/{loungeId}/feeds` | путь `loungeId` · query `boardId`, `orderType` · query map map | AG, GP, RU · `classes4.dex/NNGCommunityService$ApiService.getArticles` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/v1/lounges/{loungeId}/feeds/{feedId}/board-authority` | путь `feedId`, `loungeId` | AG, GP, RU · `classes4.dex/NNGCommunityService$ApiService.getBoardAuthority` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/v2/lounges/{loungeId}/banners` | путь `loungeId` | AG, GP, RU · `classes4.dex/NNGBannerService$ApiService.getBanners` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_main_sdk/sdk/v2/lounges/{loungeId}/downtime` | путь `loungeId` | AG, GP, RU · `classes4.dex/NNGBannerService$ApiService.getSorryBanners` |
| SDK NAVER | `POST` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/nng_main/v1/community/lounge/{loungeId}` | путь `loungeId` · тело `@Body` | G113 · `classes2.dex/NNGCommunityService.writeFeed` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/nng_main/v1/community/lounge/{loungeId}/now` | query `loungeId` | G113 · `classes2.dex/NNGCommunityService.getWritableCategory` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/nng_main/v1/profile/getMyUserId` | Фиксированный путь | G113 · `classes2.dex/NNGProfileService.getUserId` |
| SDK NAVER | `POST` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/nng_main/v1/remote/photo/upload` | часть multipart map · тело `multipart/form-data` | AG, GP, RU · `classes4.dex/NNGPhotoInfraService$ApiService.uploadFile` · G113 · `classes2.dex/NNGPhotoInfraService.uploadFile` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/nng_main/v1/remote/photo/uploadToken` | Фиксированный путь | AG, GP, RU · `classes4.dex/NNGPhotoInfraService$ApiService.uploadToken` · G113 · `classes2.dex/NNGPhotoInfraService.uploadToken` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/sdk/v1/lounges/{loungeId}/boards` | путь `loungeId` | AG, GP, RU · `classes4.dex/NNGCommunityService$ApiService.getWritableCategoryWithLogin` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/sdk/v1/lounges/{loungeId}/feeds` | путь `loungeId` · query `boardId`, `orderType` · query map map | AG, GP, RU · `classes4.dex/NNGCommunityService$ApiService.getArticlesWithLogin` |
| SDK NAVER | `POST` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/sdk/v1/lounges/{loungeId}/feeds` | путь `loungeId` · тело `@Body` | AG, GP, RU · `classes4.dex/NNGCommunityService$ApiService.writeFeed` |
| SDK NAVER | `POST` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/sdk/v1/lounges/{loungeId}/gameUsers` | путь `loungeId` · тело `@Body` | AG, GP, RU · `classes4.dex/NNGProfileService$ApiService.postGameUser` |
| SDK NAVER | `GET` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/sdk/v1/member/lounges/{loungeId}/me` | путь `loungeId` | AG, GP, RU · `classes4.dex/NNGProfileService$ApiService.getLoungeUser` |
| SDK NAVER | `POST` | `{naver_origin}/nng_main_sdk/nng_naver_sdk/sdk/v1/member/lounges/{loungeId}/me` | путь `loungeId` | AG, GP, RU · `classes4.dex/NNGProfileService$ApiService.postLoungeUser` |
| SDK NAVER | `GET` | `{naver_origin}/plugHomes/{loungeNo}/banners` | путь `loungeNo` · query `communityNo` | G113 · `classes2.dex/MootBannerService.getBanners` |
| SDK NAVER | `GET` | `{naver_origin}/posts/{articleId}` | путь `articleId` · query `communityNo` | G113 · `classes2.dex/MootArticleService.getArticleUrl` |
| SDK NAVER | `GET` | `{naver_origin}/sdkDetail` | Фиксированный путь | AG, GP, RU · `classes4.dex/NNGCommunityWebService$ApiService.getRequestAuthUrl` |
| SDK NAVER | `GET` | `{naver_origin}/sdk_lounge/{loungeId}/board/detail/{feedId}` | путь `feedId`, `loungeId` | AG, GP, RU · `classes4.dex/NNGCommunityWebService$ApiService.getOauthUrl` |
| SDK NAVER | `GET` | `{naver_origin}/token` | query `access_token`, `client_id`, `client_secret`, `grant_type`, `locale`, `oauth_os`, `service_provider`, `version` | AG, GP, RU · `classes4.dex/NidOAuthLoginService.requestDeleteToken` |
| SDK NAVER | `GET` | `{naver_origin}/token` | query `client_id`, `client_secret`, `code`, `grant_type`, `locale`, `oauth_os`, `state`, `version` | AG, GP, RU · `classes4.dex/NidOAuthLoginService.requestAccessToken` |
| SDK NAVER | `GET` | `{naver_origin}/token` | query `client_id`, `client_secret`, `grant_type`, `locale`, `oauth_os`, `refresh_token`, `version` | AG, GP, RU · `classes4.dex/NidOAuthLoginService.requestRefreshToken` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/activity/list` | поля формы map | RU23 · `classes2.dex/LibApiService.getActivityList` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/config/get` | поля формы map | RU23 · `classes2.dex/LibApiService.getConfig` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/config/get/kg` | поля формы map | RU23 · `classes2.dex/LibApiService.getKg` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/device/advertisement/get` | поля формы map | RU23 · `classes2.dex/LibApiService.getAdvertisement` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/device/delete` | поля формы map | RU23 · `classes2.dex/LibApiService.deleteDevice` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/device/list` | поля формы map | RU23 · `classes2.dex/LibApiService.getDevices` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/device/privacy/read` | поля формы map | RU23 · `classes2.dex/LibApiService.notifyPrivacyRead` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/device/privacy/state` | поля формы map | RU23 · `classes2.dex/LibApiService.getPrivacyState` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/device/update/role` | поля формы map | RU23 · `classes2.dex/LibApiService.registerPwrdPush` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/ip/getData` | поля формы map | RU23 · `classes2.dex/LibApiService.getIpLocationData` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/order/android/create` | поля формы map | RU23 · `classes2.dex/LibApiService.createOrder` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/order/confirmV2/` | поля формы map | RU23 · `classes2.dex/LibApiService.confirmOrder` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/order/huawei/create` | поля формы map | RU23 · `classes2.dex/LibApiService.huaweiCreateOrder` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/order/huawei/submit/inAppPurchaseData` | поля формы map | RU23 · `classes2.dex/LibApiService.huaweiSubmitOrder` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/order/onestore/create` | поля формы map | RU23 · `classes2.dex/LibApiService.oneStoreCreateOrder` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/phone/bind/user` | поля формы map | RU23 · `classes2.dex/LibApiService.phoneBind` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/phone/countryCode/list` | поля формы map | RU23 · `classes2.dex/LibApiService.getPhoneCountryCode` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/phone/get/sms/captcha` | поля формы map | RU23 · `classes2.dex/LibApiService.getSmsCode` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/phone/login` | поля формы map | RU23 · `classes2.dex/LibApiService.phoneLogin` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/delete` | поля формы map | RU23 · `classes2.dex/LibApiService.deleteUser` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/deleteWithoutRecovery` | поля формы map | RU23 · `classes2.dex/LibApiService.deleteWithoutRecover` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/event/log/get` | поля формы map | RU23 · `classes2.dex/LibApiService.eventLogGet` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/event/log/roleLoginLogInterval` | поля формы map | RU23 · `classes2.dex/LibApiService.getRoleLoginLogInterval` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/guest/bind/third` | поля формы map | RU23 · `classes2.dex/LibApiService.bindThird` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/guest/login` | поля формы map | RU23 · `classes2.dex/LibApiService.guestLogin` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/guest/new` | поля формы map | RU23 · `classes2.dex/LibApiService.newGuest` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/inherit/code/create` | поля формы map | RU23 · `classes2.dex/LibApiService.inheritCodeCreate` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/inherit/code/login` | поля формы map | RU23 · `classes2.dex/LibApiService.inheritCodeLogin` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/recover` | поля формы map | RU23 · `classes2.dex/LibApiService.recoverUser` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/third/getUserInfo` | поля формы map | RU23 · `classes2.dex/LibApiService.thirdGetUserInfo` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/third/login` | поля формы map | RU23 · `classes2.dex/LibApiService.thirdLogin` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/token/delete` | поля формы map | RU23 · `classes2.dex/LibApiService.tokenDelete` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/token/list` | поля формы map | RU23 · `classes2.dex/LibApiService.getTokenList` |
| SDK PWRD | `POST` | `{pwrd_origin}/c/api/user/token/login` | поля формы map | RU23 · `classes2.dex/LibApiService.tokenLogin` |
| SDK PWRD | `GET` | `{url}` | URL `{url}` из аргумента · заголовок `RANGE` | RU23 · `classes2.dex/LibApiService.downloadAdVideo` |
| SDK PWRD | `GET` | `{url}` | URL `{url}` из аргумента | RU23 · `classes2.dex/LibApiService.downloadImageByLink` |
| SDK PWRD | `POST` | `{url}` | URL `{url}` из аргумента · поля формы map | RU23 · `classes2.dex/LibApiService.translateByGoogle` |
| SDK Twitter | `POST` | `https://upload.twitter.com/1.1/media/upload.json` | часть multipart `additional_owners`, `media`, `media_data` · тело `multipart/form-data` | G113, RU23 · `classes2.dex/MediaService.upload` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/account/verify_credentials.json` | query `include_email`, `include_entities`, `skip_status` | G113, RU23 · `classes2.dex/AccountService.verifyCredentials` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/collections/{value}` | query `count`, `id`, `max_position`, `min_position` | G113, RU23 · `classes2.dex/CollectionService.collection` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/favorites/{value}` | query `count`, `include_entities`, `max_id`, `screen_name`, `since_id`, `user_id` | G113, RU23 · `classes2.dex/FavoriteService.list` |
| SDK Twitter | `POST` | `{twitter_origin}/1.1/favorites/{value}` | поля формы `id`, `include_entities` · тело `application/x-www-form-urlencoded` | G113, RU23 · `classes2.dex/FavoriteService.create, destroy` |
| SDK Twitter | `POST` | `{twitter_origin}/1.1/guest/activate.json` | заголовок `Authorization` | G113, RU23 · `classes2.dex/OAuth2Service$OAuth2Api.getGuestToken` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/help/configuration.json` | Фиксированный путь | G113, RU23 · `classes2.dex/ConfigurationService.configuration` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/lists/{value}` | query `count`, `include_entities`, `include_rts`, `list_id`, `max_id`, `owner_id`, `owner_screen_name`, `since_id`, `slug` | G113, RU23 · `classes2.dex/ListService.statuses` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/search/{value}` | query `count`, `geocode`, `include_entities`, `lang`, `locale`, `max_id`, `q`, `result_type`, `since_id`, `until` | G113, RU23 · `classes2.dex/SearchService.tweets` |
| SDK Twitter | `POST` | `{twitter_origin}/1.1/statuses/destroy/{value}` | путь `id` · поля формы `trim_user` · тело `application/x-www-form-urlencoded` | G113, RU23 · `classes2.dex/StatusesService.destroy` |
| SDK Twitter | `POST` | `{twitter_origin}/1.1/statuses/retweet/{value}` | путь `id` · поля формы `trim_user` · тело `application/x-www-form-urlencoded` | G113, RU23 · `classes2.dex/StatusesService.retweet` |
| SDK Twitter | `POST` | `{twitter_origin}/1.1/statuses/unretweet/{value}` | путь `id` · поля формы `trim_user` · тело `application/x-www-form-urlencoded` | G113, RU23 · `classes2.dex/StatusesService.unretweet` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/statuses/{value}` | query `contributor_details`, `count`, `exclude_replies`, `include_entities`, `max_id`, `since_id`, `trim_user` | G113, RU23 · `classes2.dex/StatusesService.homeTimeline` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/statuses/{value}` | query `contributor_details`, `count`, `exclude_replies`, `include_rts`, `max_id`, `screen_name`, `since_id`, `trim_user`, `user_id` | G113, RU23 · `classes2.dex/StatusesService.userTimeline` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/statuses/{value}` | query `contributor_details`, `count`, `include_entities`, `max_id`, `since_id`, `trim_user` | G113, RU23 · `classes2.dex/StatusesService.mentionsTimeline` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/statuses/{value}` | query `count`, `include_entities`, `include_user_entities`, `max_id`, `since_id`, `trim_user` | G113, RU23 · `classes2.dex/StatusesService.retweetsOfMe` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/statuses/{value}` | query `id`, `include_entities`, `include_my_retweet`, `trim_user` | G113, RU23 · `classes2.dex/StatusesService.show` |
| SDK Twitter | `GET` | `{twitter_origin}/1.1/statuses/{value}` | query `id`, `include_entities`, `map`, `trim_user` | G113, RU23 · `classes2.dex/StatusesService.lookup` |
| SDK Twitter | `POST` | `{twitter_origin}/1.1/statuses/{value}` | поля формы `display_coordinates`, `in_reply_to_status_id`, `lat`, `long`, `media_ids`, `place_id`, `possibly_sensitive`, `status`, `trim_user` · тело `application/x-www-form-urlencoded` | G113, RU23 · `classes2.dex/StatusesService.update` |
| SDK Twitter | `POST` | `{twitter_origin}/oauth/access_token` | query `oauth_verifier` · заголовок `Authorization` | G113, RU23 · `classes2.dex/OAuth1aService$OAuthApi.getAccessToken` |
| SDK Twitter | `POST` | `{twitter_origin}/oauth/request_token` | заголовок `Authorization` | G113, RU23 · `classes2.dex/OAuth1aService$OAuthApi.getTempToken` |
| SDK Twitter | `POST` | `{twitter_origin}/oauth2/token` | заголовок `Authorization` · заголовок `Content-Type` · поля формы `grant_type` · тело `application/x-www-form-urlencoded` | G113, RU23 · `classes2.dex/OAuth2Service$OAuth2Api.getAppAuthToken` |
| SDK WPSDK | `GET` | `{url}` | URL `{url}` из аргумента · заголовок `RANGE` | AG · `classes3.dex/d.a` · GP, RU · `classes4.dex/d.a` · G113 · `classes2.dex/LibApiService.downloadAdVideo` |
| SDK WPSDK | `GET` | `{url}` | URL `{url}` из аргумента | AG · `classes3.dex/d.a, b` · GP, RU · `classes4.dex/d.a, b` · G113 · `classes2.dex/LibApiService.downloadImageByLink` |
| SDK WPSDK | `POST` | `{url}` | URL `{url}` из аргумента · поля формы map | AG · `classes3.dex/d.a` · GP, RU · `classes4.dex/d.a` · G113 · `classes2.dex/LibApiService.translateByGoogle` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/APlusJapan/accessToken` | поля формы map | AG · `classes3.dex/d.J` · GP, RU · `classes4.dex/d.J` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/APlusJapan/proxy` | поля формы map | AG · `classes3.dex/d.S0, b0` · GP, RU · `classes4.dex/d.S0, b0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/activateCode/activate` | поля формы map | AG · `classes3.dex/d.i0` · GP, RU · `classes4.dex/d.i0` · G113 · `classes2.dex/LibApiService.verifyActivateCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/activateCode/device/kg` | поля формы map | AG · `classes3.dex/d.E0` · GP, RU · `classes4.dex/d.E0` · G113 · `classes2.dex/LibApiService.getActivateCodeKg` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/activity/list` | поля формы map | AG · `classes3.dex/d.b1` · GP, RU · `classes4.dex/d.b1` · G113 · `classes2.dex/LibApiService.getActivityList` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/announcement/list` | поля формы map | AG · `classes3.dex/d.U` · GP, RU · `classes4.dex/d.U` · G113 · `classes2.dex/LibApiService.getAnnounceBefore` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/check/robot/google/captcha/v2` | поля формы map | AG · `classes3.dex/d.U0` · GP, RU · `classes4.dex/d.U0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/check/robot/google/captcha/v3` | поля формы map | AG · `classes3.dex/d.t` · GP, RU · `classes4.dex/d.t` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/config/get` | поля формы map | AG · `classes3.dex/d.g0` · GP, RU · `classes4.dex/d.g0` · G113 · `classes2.dex/LibApiService.getConfig` · В G113 это `LibApiService.getConfig`, вызываемый при получении `GetConfigBean`. |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/config/get/kg` | поля формы map | AG · `classes3.dex/d.c` · GP, RU · `classes4.dex/d.c` · G113 · `classes2.dex/LibApiService.getKg` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/config/get/thirdAccount` | поля формы map | AG · `classes3.dex/d.n` · GP, RU · `classes4.dex/d.n` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/config/getV2` | поля формы map | AG · `classes3.dex/d.e1, q0` · GP, RU · `classes4.dex/d.e1, q0` · Retry AG вызывает этот путь через `core.net.a.b` `0x4706D0` и `d.q0`. [Ветка Retry](client-entry.md#что-проверяет-retry) |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/config/unbind/kg` | поля формы map | AG · `classes3.dex/d.e0` · GP, RU · `classes4.dex/d.e0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/device/advertisement/get` | поля формы map | AG · `classes3.dex/d.G` · GP, RU · `classes4.dex/d.G` · G113 · `classes2.dex/LibApiService.getAdvertisement` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/device/delete` | поля формы map | AG · `classes3.dex/d.V` · GP, RU · `classes4.dex/d.V` · G113 · `classes2.dex/LibApiService.deleteDevice` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/device/list` | поля формы map | AG · `classes3.dex/d.v` · GP, RU · `classes4.dex/d.v` · G113 · `classes2.dex/LibApiService.getDevices` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/device/openPush/state` | поля формы map | AG · `classes3.dex/d.F` · GP, RU · `classes4.dex/d.F` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/device/privacy/read` | поля формы map | AG · `classes3.dex/d.I` · GP, RU · `classes4.dex/d.I` · G113 · `classes2.dex/LibApiService.notifyPrivacyRead` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/device/privacy/state` | поля формы map | AG · `classes3.dex/d.C0` · GP, RU · `classes4.dex/d.C0` · G113 · `classes2.dex/LibApiService.getPrivacyState` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/device/update/role` | поля формы map | AG · `classes3.dex/d.X` · GP, RU · `classes4.dex/d.X` · G113 · `classes2.dex/LibApiService.registerGlobalPush` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/email/bind/user` | поля формы map | AG · `classes3.dex/d.Z` · GP, RU · `classes4.dex/d.Z` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/email/captcha/getV2` | поля формы map | AG · `classes3.dex/d.a` · GP, RU · `classes4.dex/d.a` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/email/captcha/login` | поля формы map | AG · `classes3.dex/d.d0` · GP, RU · `classes4.dex/d.d0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/email/login/password` | поля формы map | AG · `classes3.dex/d.c1` · GP, RU · `classes4.dex/d.c1` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/email/password/exist` | поля формы map | AG · `classes3.dex/d.z` · GP, RU · `classes4.dex/d.z` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/email/password/set` | поля формы map | AG · `classes3.dex/d.Y` · GP, RU · `classes4.dex/d.Y` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/ip/getData` | поля формы map | AG · `classes3.dex/d.K` · GP, RU · `classes4.dex/d.K` · G113 · `classes2.dex/LibApiService.getIpLocationData` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/ip/platform` | поля формы map | AG · `classes3.dex/d.P0` · GP, RU · `classes4.dex/d.P0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginQrcode/exist` | поля формы map | AG · `classes3.dex/d.a0` · GP, RU · `classes4.dex/d.a0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginQrcode/scan` | поля формы map | AG · `classes3.dex/d.F0` · GP, RU · `classes4.dex/d.F0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/device/disable` | поля формы map | AG · `classes3.dex/d.Q` · GP, RU · `classes4.dex/d.Q` · G113 · `classes2.dex/LibApiService.disableShareCodeByDevice` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/device/list` | поля формы map | AG · `classes3.dex/d.h` · GP, RU · `classes4.dex/d.h` · G113 · `classes2.dex/LibApiService.getShareCodeDeviceList` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/disable` | поля формы map | AG · `classes3.dex/d.V0` · GP, RU · `classes4.dex/d.V0` · G113 · `classes2.dex/LibApiService.disableShareCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/exist` | поля формы map | AG · `classes3.dex/d.p0` · GP, RU · `classes4.dex/d.p0` · G113 · `classes2.dex/LibApiService.shareCodeExist` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/generate` | поля формы map | AG · `classes3.dex/d.r` · GP, RU · `classes4.dex/d.r` · G113 · `classes2.dex/LibApiService.generateShareCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/get/text` | поля формы map | AG · `classes3.dex/d.w` · GP, RU · `classes4.dex/d.w` · G113 · `classes2.dex/LibApiService.getShareCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/login` | поля формы map | AG · `classes3.dex/d.L` · GP, RU · `classes4.dex/d.L` · G113 · `classes2.dex/LibApiService.loginShareCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/loginShareCode/tokenLogin` | поля формы map | AG · `classes3.dex/d.b` · GP, RU · `classes4.dex/d.b` · G113 · `classes2.dex/LibApiService.tokenLoginByShareCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/android/create` | поля формы map | AG · `classes3.dex/d.T` · GP, RU · `classes4.dex/d.T` · G113 · `classes2.dex/LibApiService.createOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/android/reissueOrder` | поля формы map | AG · `classes3.dex/d.c0` · GP, RU · `classes4.dex/d.c0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/confirmV2/` | поля формы map | AG · `classes3.dex/d.k` · GP, RU · `classes4.dex/d.k` · G113 · `classes2.dex/LibApiService.confirmOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/flexion/create` | поля формы map | AG · `classes3.dex/d.M` · GP, RU · `classes4.dex/d.M` · G113 · `classes2.dex/LibApiService.flexionCreateOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/flexion/submit/inAppPurchaseData` | поля формы map | AG · `classes3.dex/d.R0` · GP, RU · `classes4.dex/d.R0` · G113 · `classes2.dex/LibApiService.flexionSubmitOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/honor/create` | поля формы map | AG · `classes3.dex/d.S` · GP, RU · `classes4.dex/d.S` · G113 · `classes2.dex/LibApiService.honorCreateOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/honor/submit/inAppPurchaseData` | поля формы map | AG · `classes3.dex/d.h0` · GP, RU · `classes4.dex/d.h0` · G113 · `classes2.dex/LibApiService.honorSubmitOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/huawei/create` | поля формы map | AG · `classes3.dex/d.r0` · GP, RU · `classes4.dex/d.r0` · G113 · `classes2.dex/LibApiService.huaweiCreateOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/huawei/submit/inAppPurchaseData` | поля формы map | AG · `classes3.dex/d.u0` · GP, RU · `classes4.dex/d.u0` · G113 · `classes2.dex/LibApiService.huaweiSubmitOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/onestore/create` | поля формы map | AG · `classes3.dex/d.z0` · GP, RU · `classes4.dex/d.z0` · G113 · `classes2.dex/LibApiService.oneStoreCreateOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/rustore/create` | поля формы map | AG · `classes3.dex/d.X0` · GP, RU · `classes4.dex/d.X0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/rustore/submit/receiptV2` | поля формы map | AG · `classes3.dex/d.E` · GP, RU · `classes4.dex/d.E` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/samsung/create` | поля формы map | AG · `classes3.dex/d.R` · GP, RU · `classes4.dex/d.R` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/samsung/submit/inAppPurchaseData` | поля формы map | AG · `classes3.dex/d.P` · GP, RU · `classes4.dex/d.P` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/taptap/create` | поля формы map | AG · `classes3.dex/d.J0` · GP, RU · `classes4.dex/d.J0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/taptap/submit/receipt` | поля формы map | AG · `classes3.dex/d.m0` · GP, RU · `classes4.dex/d.m0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/xsolla/confirm` | поля формы map | AG · `classes3.dex/d.N` · GP, RU · `classes4.dex/d.N` · G113 · `classes2.dex/LibApiService.xsollaConfirmOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/xsolla/create` | поля формы map | AG · `classes3.dex/d.o0` · GP, RU · `classes4.dex/d.o0` · G113 · `classes2.dex/LibApiService.xsollaCreateOrder` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/order/xsolla/getAccessToken` | поля формы map | AG · `classes3.dex/d.Y0` · GP, RU · `classes4.dex/d.Y0` · G113 · `classes2.dex/LibApiService.xsollaGetAccessToken` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/patcherSdk/getQualifiedUserAwsToken` | поля формы map | AG · `classes3.dex/d.H0` · GP, RU · `classes4.dex/d.H0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/bind/user` | поля формы map | AG · `classes3.dex/d.C` · GP, RU · `classes4.dex/d.C` · G113 · `classes2.dex/LibApiService.phoneBind` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/countryCode/list` | поля формы map | AG · `classes3.dex/d.g` · GP, RU · `classes4.dex/d.g` · G113 · `classes2.dex/LibApiService.getPhoneCountryCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/get/sms/captcha` | поля формы map | G113 · `classes2.dex/LibApiService.getSmsCode` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/get/sms/captcha/check/password/exist` | поля формы map | G113 · `classes2.dex/LibApiService.checkPwdExist` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/get/sms/captchaV2` | поля формы map | AG · `classes3.dex/d.u` · GP, RU · `classes4.dex/d.u` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/login` | поля формы map | AG · `classes3.dex/d.e` · GP, RU · `classes4.dex/d.e` · G113 · `classes2.dex/LibApiService.phoneLogin` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/login/password` | поля формы map | AG · `classes3.dex/d.B` · GP, RU · `classes4.dex/d.B` · G113 · `classes2.dex/LibApiService.phoneLoginByPwd` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/password/exist` | поля формы map | AG · `classes3.dex/d.Q0` · GP, RU · `classes4.dex/d.Q0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/phone/password/set` | поля формы map | AG · `classes3.dex/d.N0` · GP, RU · `classes4.dex/d.N0` · G113 · `classes2.dex/LibApiService.setPhonePwd` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/translation/proxy` | поля формы map | AG · `classes3.dex/d.I0` · GP, RU · `classes4.dex/d.I0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/activity/info/update` | поля формы map | AG · `classes3.dex/d.q` · GP, RU · `classes4.dex/d.q` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/ageAppeal` | поля формы map | AG · `classes3.dex/d.O` · GP, RU · `classes4.dex/d.O` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/bind/user` | поля формы map | AG · `classes3.dex/d.j0` · GP, RU · `classes4.dex/d.j0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/bind/user/config` | поля формы map | AG · `classes3.dex/d.W` · GP, RU · `classes4.dex/d.W` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/bind/user/list` | поля формы map | AG · `classes3.dex/d.f0` · GP, RU · `classes4.dex/d.f0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/bind/user/list/role` | поля формы map | AG · `classes3.dex/d.x` · GP, RU · `classes4.dex/d.x` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/bind/user/unbind` | поля формы map | AG · `classes3.dex/d.s` · GP, RU · `classes4.dex/d.s` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/delete` | поля формы map | AG · `classes3.dex/d.s0` · GP, RU · `classes4.dex/d.s0` · G113 · `classes2.dex/LibApiService.deleteUser` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/deleteWithoutRecovery` | поля формы map | AG · `classes3.dex/d.W0` · GP, RU · `classes4.dex/d.W0` · G113 · `classes2.dex/LibApiService.deleteWithoutRecover` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/event/log/get` | поля формы map | AG · `classes3.dex/d.B0` · GP, RU · `classes4.dex/d.B0` · G113 · `classes2.dex/LibApiService.eventLogGet` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/event/log/roleLoginLogInterval` | поля формы map | AG · `classes3.dex/d.G0` · GP, RU · `classes4.dex/d.G0` · G113 · `classes2.dex/LibApiService.getRoleLoginLogInterval` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/getAgeAuthenticityResult` | поля формы map | AG · `classes3.dex/d.v0` · GP, RU · `classes4.dex/d.v0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/getAgeAuthenticityUrl` | поля формы map | AG · `classes3.dex/d.H` · GP, RU · `classes4.dex/d.H` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/getChallengeUrl` | поля формы map | AG · `classes3.dex/d.k0` · GP, RU · `classes4.dex/d.k0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/getPrivacyLink` | поля формы map | AG · `classes3.dex/d.f1` · GP, RU · `classes4.dex/d.f1` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/getUserAgeAuthenticityStatus` | поля формы map | AG · `classes3.dex/d.n0` · GP, RU · `classes4.dex/d.n0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/bind/third` | поля формы map | AG · `classes3.dex/d.l0` · GP, RU · `classes4.dex/d.l0` · G113 · `classes2.dex/LibApiService.bindThird` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/deleteToUnbind` | поля формы map | AG · `classes3.dex/d.y0` · GP, RU · `classes4.dex/d.y0` · G113 · `classes2.dex/LibApiService.deleteGuestToUnBind` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/existForNdid` | поля формы map | AG · `classes3.dex/d.Z0` · GP, RU · `classes4.dex/d.Z0` · G113 · `classes2.dex/LibApiService.guestAccountExist` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/login` | поля формы map | G113 · `classes2.dex/LibApiService.guestLogin` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/loginV2` | поля формы map | AG · `classes3.dex/d.x0` · GP, RU · `classes4.dex/d.x0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/new` | поля формы map | G113 · `classes2.dex/LibApiService.newGuest` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/newV2` | поля формы map | AG · `classes3.dex/d.p` · GP, RU · `classes4.dex/d.p` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/password/bind` | поля формы map | AG · `classes3.dex/d.K0` · GP, RU · `classes4.dex/d.K0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/password/change` | поля формы map | AG · `classes3.dex/d.D` · GP, RU · `classes4.dex/d.D` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/guest/password/login` | поля формы map | AG · `classes3.dex/d.L0` · GP, RU · `classes4.dex/d.L0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/inherit/code/create` | поля формы map | AG · `classes3.dex/d.y` · GP, RU · `classes4.dex/d.y` · G113 · `classes2.dex/LibApiService.inheritCodeCreate` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/inherit/code/login` | поля формы map | AG · `classes3.dex/d.t0` · GP, RU · `classes4.dex/d.t0` · G113 · `classes2.dex/LibApiService.inheritCodeLogin` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/privacy/ageAgreement` | поля формы map | AG · `classes3.dex/d.D0` · GP, RU · `classes4.dex/d.D0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/privacy/guardianUrl` | поля формы map | AG · `classes3.dex/d.M0` · GP, RU · `classes4.dex/d.M0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/privacy/read` | поля формы map | AG · `classes3.dex/d.A` · GP, RU · `classes4.dex/d.A` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/recover` | поля формы map | G113 · `classes2.dex/LibApiService.recoverUser` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/recoverV2` | поля формы map | AG · `classes3.dex/d.m` · GP, RU · `classes4.dex/d.m` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/third/getUserInfo` | поля формы map | AG · `classes3.dex/d.A0` · GP, RU · `classes4.dex/d.A0` · G113 · `classes2.dex/LibApiService.thirdGetUserInfo` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/third/login` | поля формы map | AG · `classes3.dex/d.i` · GP, RU · `classes4.dex/d.i` · G113 · `classes2.dex/LibApiService.thirdLogin` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/third/playstation/loginUrl` | поля формы map | AG · `classes3.dex/d.f` · GP, RU · `classes4.dex/d.f` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/third/unbind` | поля формы map | AG · `classes3.dex/d.j` · GP, RU · `classes4.dex/d.j` · G113 · `classes2.dex/LibApiService.unBindThird` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/token/delete` | поля формы map | AG · `classes3.dex/d.l` · GP, RU · `classes4.dex/d.l` · G113 · `classes2.dex/LibApiService.tokenDelete` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/token/info` | поля формы map | AG · `classes3.dex/d.d1` · GP, RU · `classes4.dex/d.d1` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/token/list` | поля формы map | AG · `classes3.dex/d.w0` · GP, RU · `classes4.dex/d.w0` · G113 · `classes2.dex/LibApiService.getTokenList` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/token/login` | поля формы map | AG · `classes3.dex/d.o` · GP, RU · `classes4.dex/d.o` · G113 · `classes2.dex/LibApiService.tokenLogin` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/c/api/user/updateAge/v2` | поля формы map | AG · `classes3.dex/d.T0` · GP, RU · `classes4.dex/d.T0` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/gc/api/get/roles` | поля формы map | AG · `classes3.dex/d.d` · GP, RU · `classes4.dex/d.d` · G113 · `classes2.dex/LibApiService.getRolesWithServerId` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/gc/api/redeemCode/verify` | поля формы map | AG · `classes3.dex/d.a1` · GP, RU · `classes4.dex/d.a1` · G113 · `classes2.dex/LibApiService.redeemCodeVerifyWithRoleId` |
| SDK WPSDK | `POST` | `{wpsdk_origin}/s/api/game/common/getIpInfo` | поля формы map | AG · `classes3.dex/d.O0` · GP, RU · `classes4.dex/d.O0` |
| SDK WPSDK Gateway | `POST` | `{gateway_origin}/googlepay/createOrder` | поля формы map | AG, GP, RU · `classes4.dex/gateway/d.c` · G113 · `classes2.dex/gateway/c.d` · RU23 · `classes2.dex/gateway/d.d` |
| SDK WPSDK Gateway | `POST` | `{gateway_origin}/googlepay/submitReceipt` | поля формы map | AG, GP, RU · `classes4.dex/gateway/d.d` · G113 · `classes2.dex/gateway/c.a` · RU23 · `classes2.dex/gateway/d.a` |
| SDK WPSDK Gateway | `POST` | `{gateway_origin}/onestore/createOrder` | поля формы map | AG, GP, RU · `classes4.dex/gateway/d.a` · G113 · `classes2.dex/gateway/c.c` · RU23 · `classes2.dex/gateway/d.c` |
| SDK WPSDK Gateway | `POST` | `{gateway_origin}/onestore/submitReceipt` | поля формы map | AG, GP, RU · `classes4.dex/gateway/d.b` · G113 · `classes2.dex/gateway/c.b` · RU23 · `classes2.dex/gateway/d.b` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/cart` | путь `project_id` · query `currency`, `locale` | RU · `classes4.dex/StoreApi.getCurrentUserCart` · G113 · `classes2.dex/StoreApi.getCurrentUserCart` |
| SDK Xsolla | `PUT` | `{xsolla_origin}/api/v2/project/{project_id}/cart/clear` | путь `project_id` | RU · `classes4.dex/StoreApi.clearCurrentCart` · G113 · `classes2.dex/StoreApi.clearCurrentCart` |
| SDK Xsolla | `PUT` | `{xsolla_origin}/api/v2/project/{project_id}/cart/fill` | путь `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.fillCartWithItems` · G113 · `classes2.dex/StoreApi.fillCartWithItems` |
| SDK Xsolla | `DELETE` | `{xsolla_origin}/api/v2/project/{project_id}/cart/item/{item_sku}` | путь `item_sku`, `project_id` | RU · `classes4.dex/StoreApi.deleteItemFromCurrentCart` · G113 · `classes2.dex/StoreApi.deleteItemFromCurrentCart` |
| SDK Xsolla | `PUT` | `{xsolla_origin}/api/v2/project/{project_id}/cart/item/{item_sku}` | путь `item_sku`, `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.updateItemFromCurrentCart` · G113 · `classes2.dex/StoreApi.updateItemFromCurrentCart` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/cart/{cart_id}` | путь `cart_id`, `project_id` · query `currency`, `locale` | RU · `classes4.dex/StoreApi.getCartById` · G113 · `classes2.dex/StoreApi.getCartById` |
| SDK Xsolla | `PUT` | `{xsolla_origin}/api/v2/project/{project_id}/cart/{cart_id}/clear` | путь `cart_id`, `project_id` | RU · `classes4.dex/StoreApi.clearCartById` · G113 · `classes2.dex/StoreApi.clearCartById` |
| SDK Xsolla | `PUT` | `{xsolla_origin}/api/v2/project/{project_id}/cart/{cart_id}/fill` | путь `cart_id`, `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.fillSpecificCartWithItems` · G113 · `classes2.dex/StoreApi.fillSpecificCartWithItems` |
| SDK Xsolla | `DELETE` | `{xsolla_origin}/api/v2/project/{project_id}/cart/{cart_id}/item/{item_sku}` | путь `cart_id`, `item_sku`, `project_id` | RU · `classes4.dex/StoreApi.deleteItemFromCartByCartId` · G113 · `classes2.dex/StoreApi.deleteItemFromCartByCartId` |
| SDK Xsolla | `PUT` | `{xsolla_origin}/api/v2/project/{project_id}/cart/{cart_id}/item/{item_sku}` | путь `cart_id`, `item_sku`, `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.updateItemFromCartByCartId` · G113 · `classes2.dex/StoreApi.updateItemFromCartByCartId` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/coupon/code/{coupon_code}/rewards` | путь `coupon_code`, `project_id` | RU · `classes4.dex/StoreApi.getCouponRewardsByCode` · G113 · `classes2.dex/StoreApi.getCouponRewardsByCode` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/coupon/redeem` | путь `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.redeemCoupon` · G113 · `classes2.dex/StoreApi.redeemCoupon` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/entitlement` | путь `project_id` · query `additional_fields`, `limit`, `offset`, `sandbox` | RU · `classes4.dex/StoreApi.getListOfGamesOwned` · G113 · `classes2.dex/StoreApi.getListOfGamesOwned` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/entitlement/redeem` | путь `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.redeemGameCode` · G113 · `classes2.dex/StoreApi.redeemGameCode` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/bundle` | путь `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getBundleList` · G113 · `classes2.dex/StoreApi.getBundleList` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/bundle/sku/{sku}` | путь `project_id`, `sku` | RU · `classes4.dex/StoreApi.getBundle` · G113 · `classes2.dex/StoreApi.getBundle` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/game` | путь `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getGamesList` · G113 · `classes2.dex/StoreApi.getGamesList` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/game/drm` | путь `project_id` | RU · `classes4.dex/StoreApi.getDrmList` · G113 · `classes2.dex/StoreApi.getDrmList` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/game/group/{external_id}` | путь `external_id`, `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getGamesListBySpecifiedGroup` · G113 · `classes2.dex/StoreApi.getGamesListBySpecifiedGroup` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/game/key/group/{external_id}` | путь `external_id`, `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getGameKeysListBySpecifiedGroup` · G113 · `classes2.dex/StoreApi.getGameKeysListBySpecifiedGroup` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/game/key/sku/{item_sku}` | путь `item_sku`, `project_id` · query `additional_fields`, `country`, `locale` | RU · `classes4.dex/StoreApi.getGameKeyForCatalog` · G113 · `classes2.dex/StoreApi.getGameKeyForCatalog` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/game/sku/{item_sku}` | путь `item_sku`, `project_id` · query `additional_fields`, `country`, `locale` | RU · `classes4.dex/StoreApi.getGameForCatalog` · G113 · `classes2.dex/StoreApi.getGameForCatalog` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/groups` | путь `project_id` | RU · `classes4.dex/StoreApi.getItemsGroups` · G113 · `classes2.dex/StoreApi.getItemsGroups` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/virtual_currency` | путь `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getVirtualCurrency` · G113 · `classes2.dex/StoreApi.getVirtualCurrency` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/virtual_currency/package` | путь `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getVirtualCurrencyPackage` · G113 · `classes2.dex/StoreApi.getVirtualCurrencyPackage` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/virtual_items` | путь `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getVirtualItems` · G113 · `classes2.dex/StoreApi.getVirtualItems` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/virtual_items/all` | путь `project_id` · query `locale` | RU · `classes4.dex/StoreApi.getVirtualItemsShort` · G113 · `classes2.dex/StoreApi.getVirtualItemsShort` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/items/virtual_items/group/{external_id}` | путь `external_id`, `project_id` · query `additional_fields`, `country`, `limit`, `locale`, `offset` | RU · `classes4.dex/StoreApi.getItemsBySpecifiedGroup` · G113 · `classes2.dex/StoreApi.getItemsBySpecifiedGroup` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/order/{order_id}` | путь `order_id`, `project_id` | RU · `classes4.dex/StoreApi.getOrder` · G113 · `classes2.dex/StoreApi.getOrder` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/payment` | путь `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.createPaymentToken` · G113 · `classes2.dex/StoreApi.createPaymentToken` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/payment/cart` | путь `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.createOrderFromCurrentCart` · G113 · `classes2.dex/StoreApi.createOrderFromCurrentCart` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/payment/cart/{cart_id}` | путь `cart_id`, `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.createOrderFromCartById` · G113 · `classes2.dex/StoreApi.createOrderFromCartById` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/payment/item/{item_sku}` | путь `item_sku`, `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.createOrderByItemSku` · G113 · `classes2.dex/StoreApi.createOrderByItemSku` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/payment/item/{item_sku}/virtual/{virtual_currency_sku}` | путь `item_sku`, `project_id`, `virtual_currency_sku` · query `platform` · тело `@Body` | RU · `classes4.dex/StoreApi.createOrderByVirtualCurrency` · G113 · `classes2.dex/StoreApi.createOrderByVirtualCurrency` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/promocode/code/{promocode_code}/rewards` | путь `project_id`, `promocode_code` | RU · `classes4.dex/StoreApi.getPromocodeRewardByCode` · G113 · `classes2.dex/StoreApi.getPromocodeRewardByCode` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/promocode/redeem` | путь `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.redeemPromocode` · G113 · `classes2.dex/StoreApi.redeemPromocode` |
| SDK Xsolla | `PUT` | `{xsolla_origin}/api/v2/project/{project_id}/promocode/remove` | путь `project_id` · тело `@Body` | RU · `classes4.dex/StoreApi.removePromocode` · G113 · `classes2.dex/StoreApi.removePromocode` |
| SDK Xsolla | `POST` | `{xsolla_origin}/api/v2/project/{project_id}/user/inventory/item/consume` | путь `project_id` · query `platform` · тело `@Body` | RU · `classes4.dex/InventoryApi.consumeItem` · G113 · `classes2.dex/InventoryApi.consumeItem` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/user/inventory/items` | путь `project_id` · query `limit`, `offset`, `platform` | RU · `classes4.dex/InventoryApi.getInventory` · G113 · `classes2.dex/InventoryApi.getInventory` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/user/subscriptions` | путь `project_id` · query `platform` | RU · `classes4.dex/InventoryApi.getSubscriptions` · G113 · `classes2.dex/InventoryApi.getSubscriptions` |
| SDK Xsolla | `GET` | `{xsolla_origin}/api/v2/project/{project_id}/user/virtual_currency_balance` | путь `project_id` · query `platform` | RU · `classes4.dex/InventoryApi.getVirtualBalance` · G113 · `classes2.dex/InventoryApi.getVirtualBalance` |
| CDN, строка | — | `http://wmsj-cdn-rz-1256006132.file.myqcloud.com/online` | Префикс из метаданных, продолжение не установлено | CN · `global-metadata.dat` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}adrevenue.{af_domain}/api/v2/generic/v7.0.0/android` | query `app_id` · хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}ars.{af_domain}/api/v1/android/validate_subscription` | хост через формат SDK | G113 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}ars.{af_domain}/api/v2/android/validate_subscription_v2` | query `app_id` · хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}attr.{af_domain}/api/v4.11/androidevent` | query `app_id` · хост через формат SDK | RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}cdn-{settings_prefix}settings.{af_domain}/android/v2/{settings_id}/settings` | хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}cdn-{settings_prefix}testsettings.{af_domain}/android/v2/{settings_id}/settings` | хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}conversions.{af_domain}/api/v4.11/androidevent` | query `app_id` · хост через формат SDK | RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}dlsdk.{af_domain}/v1.0/android/` | хост через формат SDK | AG, GP, RU, G113 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}gcdsdk.{af_domain}/install_data/v4.0/` | хост через формат SDK | G113, RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}gcdsdk.{af_domain}/install_data/v5.0/` | хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}inapps.{af_domain}/api/v4.11/androidevent` | query `app_id` · хост через формат SDK | RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}launches.{af_domain}/api/v4.11/androidevent` | query `app_id` · хост через формат SDK | RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}monitorsdk.{af_domain}/api/remote-debug/v2.0` | query `app_id` · хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}monitorsdk.{af_domain}/remote-debug/exception-manager` | хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}monitorsdk.{af_domain}/remote-debug` | query `app_id` · хост через формат SDK | G113, RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}onelink.{af_domain}/shortlink-sdk/` | хост через формат SDK | G113 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}onelink.{af_domain}/shortlink-sdk/v1` | хост через формат SDK | RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}onelink.{af_domain}/shortlink-sdk/v2` | хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}pia.{af_domain}/api/v1.0/pia-android-event` | query `app_id` · хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}register.{af_domain}/api/v4.11/androidevent` | query `buildnumber`, `app_id` · хост через формат SDK | RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}sdk-services.{af_domain}/validate-android-signature` | хост через формат SDK | G113, RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}stats.{af_domain}/stats` | хост через формат SDK | G113, RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}validate-and-log.{af_domain}/api/v4.0/android/one_time_purchase/validateAndLog` | query `app_id` · хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}validate-and-log.{af_domain}/api/v4.0/android/subscription/validateAndLog` | query `app_id` · хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}validate.{af_domain}/api/v4.11/androidevent` | query `buildnumber`, `app_id` · хост через формат SDK | RU23 · `classes.dex` |
| SDK AppsFlyer, строка | — | `https://{subdomain_prefix}viap.{af_domain}/api/v1/android/validate_purchase_v2` | query `app_id` · хост через формат SDK | AG, GP, RU · `classes.dex` |
| SDK, строка | — | `http://{host}/d` | query `dn`, `clientip`, `ttl`, `id` · `{host}` из формата | CN · `classes.dex`, `classes2.dex` |
| SDK, строка | — | `http://{host}:42000/testdownload` | `{host}` из формата | CN · `classes.dex` |
| SDK, строка | — | `http://aihelp.net/elva/api/crmtoken` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `http://android.bugly.qq.com/rqd/async` | Фиксированная строка | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `http://api.pr.weixin.qq.com/cgi-bin/wxvoicereco` | Фиксированная строка | G113, RU23 · `libGCloudVoice.so` |
| SDK, строка | — | `http://apis.naver.com/rmcnmv/rmcnmv` | Фиксированная строка | RU23 · `resources.arsc` |
| SDK, строка | — | `http://astat.bugly.qcloud.com/rqd/async` | Фиксированная строка | GP, RU · `classes4.dex` · G113 · `classes2.dex` |
| SDK, строка | — | `http://cloud.tim.qq.com:15000` | query `seq` | CN · `libgmesdk.so` |
| SDK, строка | — | `http://global.apis.naver.com/currentTime` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `http://nid.naver.com/com.nhn.login_global/inweb/finish` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `http://nid.naver.com/nidlogin.logout` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `http://p.store.qq.com/qcloudfile` | query `op` | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `http://p.store.qq.com/qcloudimage` | query `op` | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `http://p.store.qq.com/qcloudvideo` | query `op` | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `http://personhead-1255700589.picsh.myqcloud.com/1.png` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| SDK, строка | — | `http://proxy.aihelp.net/elva/api/initset` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `http://quality.sys.wanmei.net:47653/openapi/solopay/googleCharge` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `http://service.image.myqcloud.com/detection/pornDetect` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| SDK, строка | — | `http://unipay.sdk.android/` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `http://web.file.myqcloud.com/files/v1` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `http://web.image.myqcloud.com/photos/v2/` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| SDK, строка | — | `http://web.imagetest.myqcloud.com/oss/cgi_log_report` | Фиксированная строка | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://{host}/authorize` | query `response_type`, `client_id`, `redirect_uri`, `state`, `force_confirm`, `origin` · `{host}` из формата | RU · `classes4.dex` |
| SDK, строка | — | `https://access.line.me/.well-known/openid-configuration` | Фиксированная строка | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://access.line.me/oauth2/v2.1/login` | Фиксированная строка | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://accounts.google.com/o/oauth2/revoke` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113 · `classes2.dex` |
| SDK, строка | — | `https://accounts.google.com/o/oauth2/revoke` | query `token` | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://accounts.google.com/o/oauth2/v2/auth` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113 · `classes2.dex` |
| SDK, строка | — | `https://aesupport.weixin.qq.com/cgi-bin/mmsupport-bin/aestackreport` | Фиксированная строка | CN · `libilink_log_uploader.so` |
| SDK, строка | — | `https://aihelp.net/elva/api/crmtoken` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://aihelp.net/elva/api/elvaapi` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://aihelp.net/elva/mFAQ/show.aspx` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://aihelp.net/forum` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://aihelp.net/forum/` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://aihelp.net/forum/home/index/bestlist` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://aihelp.net/forum/home/index/bestlist/` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://analy.qq.com/cgi-bin/mapp_apptrace` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://analytics.us.tiktok.com/api/v1/app_sdk/cache/config` | Фиксированная строка | AG, GP, RU · `classes4.dex` |
| SDK, строка | — | `https://analytics.us.tiktok.com/api/v1/app_sdk/config` | Фиксированная строка | AG, GP, RU · `classes4.dex` |
| SDK, строка | — | `https://android.crashsight.qq.com/rqd/pb/async` | Фиксированная строка | CN · `global-metadata.dat` |
| SDK, строка | — | `https://api-push.in.meizu.com/garcia/api/client/` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://api-push.meizu.com/garcia/api/client/` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://api-push.meizu.com/garcia/api/client/log/upload` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://api-push.meizu.com/garcia/api/server/getPublicKey` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://api-push.meizu.com/garcia/api/server/getPushConf` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://api.pr.weixin.qq.com/cgi-bin/wxvoicereco` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://api.tpns.tencent.com/device/v4/account/batch_operate` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://api.tpns.tencent.com/guid/v4/register_device` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://api.twitter.com/1.1/account/verify_credentials.json` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://api.vk.com/method` | Фиксированная строка | G113 · `classes2.dex` |
| SDK, строка | — | `https://api.weixin.qq.com/sns/oauth2/access_token` | query `appid` | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://api.weixin.qq.com/sns/userinfo` | query `access_token` | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://app-measurement.com/a` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://app-measurement.com/s/d` | Фиксированная строка | AG, GP, RU · `classes3.dex` |
| SDK, строка | — | `https://app.ingame.qq.com/gingame/report/sentry` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://appleid.apple.com/auth/authorize` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` |
| SDK, строка | — | `https://appleid.apple.com/auth/authorize` | query `response_type`, `response_mode`, `client_id` | AG · `classes3.dex` · GP, RU · `classes4.dex` |
| SDK, строка | — | `https://appsupport.qq.com/cgi-bin/appstage/mstats_batch_report` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://appsupport.qq.com/cgi-bin/qzapps/mapp_addapp.cgi` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://avatars.mds.yandex.net/get-yapic/{format}/islands-retina-50` | `{format}` в строке APK | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://cdn-settings.appsflyersdk.com/android/v1/{format}/settings` | `{format}` в строке APK | G113 · `classes.dex` |
| SDK, строка | — | `https://cdn-testsettings.appsflyersdk.com/android/v1/{format}/settings` | `{format}` в строке APK | G113 · `classes.dex` |
| SDK, строка | — | `https://cdn.aihelp.net/Elva` | Фиксированная строка | AG, GP, RU · `classes5.dex` · G113 · `classes3.dex` · RU23 · `classes2.dex` |
| SDK, строка | — | `https://cfg.imtt.qq.com/tbs` | query `v`, `mk` | CN · `classes2.dex` |
| SDK, строка | — | `https://cgi.connect.qq.com/qqconnectopen/openapi/policy_conf` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://connect.mail.ru/oauth/authorize` | query `client_id` | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://connect.mail.ru/oauth/success.html` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://console.tim.qq.com:443/v4/opensdk_log_poller/poll` | query `identifier`, `usersig`, `sdkappid` | CN · `classes.dex` |
| SDK, строка | — | `https://e.crashlytics.com/spi/v2/events` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://firebase-settings.crashlytics.com/spi/v2/platforms/android/gmp/{format}/settings` | `{format}` в строке APK | AG, GP, RU · `classes4.dex` · G113 · `classes2.dex` |
| SDK, строка | — | `https://fusion.qq.com/cgi-bin/prize_sharing/exchange_prize.cgi` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://fusion.qq.com/cgi-bin/prize_sharing/get_activity_state.cgi` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://fusion.qq.com/cgi-bin/prize_sharing/make_share_url.cgi` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://fusion.qq.com/cgi-bin/prize_sharing/query_unexchange_prize.cgi` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://gamecredit.qq.com/static/games/index.htm` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| SDK, строка | — | `https://gmeconf.qcloud.com/index.php` | Фиксированная строка | CN · `libgmesdk.so` |
| SDK, строка | — | `https://gmeconf.qcloud.com/v4/group_open_http_svc/` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://gmespeech.qcloud.com/v4/group_open_http_svc/` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://gmespeech.qcloud.com/v4/group_open_http_svc/convert_voice_to_text_stream` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://graph.qq.com/org/bind/query` | query `appid`, `org_id`, `word_id`, `openid`, `openkey` | CN · `classes2.dex` |
| SDK, строка | — | `https://guid.tpns.sh.tencent.com/guid/api/GetGuidAndMqttServer` | Фиксированная строка | CN · `AndroidManifest.xml` |
| SDK, строка | — | `https://hc.tdm.qq.com:8013/tdm/v1/route` | Фиксированная строка | CN · `AndroidManifest.xml` |
| SDK, строка | — | `https://hnoauth-login.cloud.hihonor.com/oauth2/v3/token` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113 · `classes2.dex` |
| SDK, строка | — | `https://htest.tdm.qq.com:8013/tdm/v1/route` | Фиксированная строка | CN · `AndroidManifest.xml` |
| SDK, строка | — | `https://kf.qq.com/touch/scene_faq.html` | query `scene_id` | AG, GP, RU, CN, G113 · `global-metadata.dat` |
| SDK, строка | — | `https://kf.qq.com/touch/scene_product.html` | query `scene_id` | RU23 · `global-metadata.dat` |
| SDK, строка | — | `https://log.tbs.qq.com/ajax` | query `c`, `k` | CN · `classes2.dex` |
| SDK, строка | — | `https://log.tbs.qq.com/ajax` | query `c`, `tk` | CN · `classes2.dex` |
| SDK, строка | — | `https://log.tbs.qq.com/ajax` | query `c`, `v`, `k` | CN · `classes2.dex` |
| SDK, строка | — | `https://log.tpns.sh.tencent.com/v3/mobile/log/upload` | Фиксированная строка | CN · `AndroidManifest.xml` |
| SDK, строка | — | `https://log.tpns.tencent.com/device/v4/sdk/list` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://log.tpns.tencent.com/log/v4/statistics/push` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://login.yandex.ru/info` | query `format`, `oauth_token` | RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://login.yandex.ru/info` | query `format`, `with_openid_identity` | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://long.open.weixin.qq.com/connect/l/qrconnect` | query `f`, `uuid` | AG, GP, RU · `classes4.dex` · CN, G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/com.nhn.login_global/inweb/finish` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/login/noauth/logout.nhn` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/mobile/user/global/idSafetyRelease.nhn` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/mobile/user/help/idInquiry.nhn` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/mobile/user/help/idSafetyRelease.nhn` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/mobile/user/help/pwInquiry.nhn` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/mobile/user/help/sleepId.nhn` | query `m`, `token_help` | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/nidlogin.login` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/nidlogin.login` | query `svctype` | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/nidlogin.login` | query `url` | AG, RU · `classes6.dex` · GP · `classes.dex` |
| SDK, строка | — | `https://nid.naver.com/nidlogin.logout` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/oauth2.0/` | Фиксированная строка | AG, GP, RU · `classes4.dex` |
| SDK, строка | — | `https://nid.naver.com/oauth2.0/authorize` | Фиксированная строка | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/oauth2.0/token` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://nid.naver.com/user/mobile_join.nhn` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://norma-external-collect.meizu.com/android/exchange/getpublickey.do` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://norma-external-collect.meizu.com/push/android/external/add.do` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://oauth-login.cloud.huawei.com/oauth2/v3/token` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://oauth.vk.com/authorize` | Фиксированная строка | AG, GP, RU · `classes4.dex` · G113 · `classes2.dex` |
| SDK, строка | — | `https://oauth.vk.com/authorize` | query `client_id` | RU23 · `classes2.dex` |
| SDK, строка | — | `https://oauth.vk.com/blank.html` | Фиксированная строка | AG, GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://oauth.yandex.ru/authorize` | query `response_type`, `client_id`, `redirect_uri`, `state`, `force_confirm`, `origin` | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://open.weixin.qq.com/connect/sdk/qrconnect` | query `appid`, `noncestr`, `timestamp`, `scope`, `signature` | AG, GP, RU · `classes4.dex` · CN, G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://openapi.naver.com/v1/` | Фиксированная строка | AG, GP, RU · `classes4.dex` |
| SDK, строка | — | `https://openapi.naver.com/v1/nid/me` | Фиксированная строка | G113, RU23 · `classes2.dex` |
| SDK, строка | — | `https://openmobile.qq.com/cgi-bin/qunopensdk/check_group` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://openmobile.qq.com/cgi-bin/qunopensdk/unbind` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://openmobile.qq.com/oauth2.0/m_authorize` | Фиксированная строка | CN · `classes.dex`, `classes2.dex` |
| SDK, строка | — | `https://openmobile.qq.com/oauth2.0/m_jump_by_version` | Фиксированная строка | CN · `classes.dex`, `classes2.dex` |
| SDK, строка | — | `https://openmobile.qq.com/oauth2.0/me` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://openmobile.qq.com/user/user_login_statis` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://openmobile.qq.com/v3/user/get_info` | Фиксированная строка | CN · `classes.dex` |
| SDK, строка | — | `https://ossweb-img.qq.com/images/js/mobile/util/zepto.js` | Фиксированная строка | CN · `msdktest.html` |
| SDK, строка | — | `https://p.rdelivery.qq.com/v1/config/pull` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://p.rdelivery.qq.com/v1/sdk/report` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://p.rdelivery.qq.com/v1/sdkconfig/get` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://p.rdelivery.qq.com/v3/config/pull` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://pay.qq.com/h5/index.shtml` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/FileService/api/upload` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/elva/api/faqs` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/elva/api/faqs1` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/elva/api/faqs2` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/elva/api/init` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/elva/api/initset` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/elva/api/point` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/elva/mFAQ/show.aspx` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/forum` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://proxy.aihelp.net/forum/home/index/bestlist` | Фиксированная строка | RU23 · `classes2.dex` |
| SDK, строка | — | `https://rdelivery.qq.com/v1/config/pull` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://rdelivery.qq.com/v1/sdk/report` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://rdelivery.qq.com/v1/sdkconfig/get` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://rdelivery.qq.com/v3/config/pull` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://reports.crashlytics.com/sdk-api/v1/platforms/android/apps/{format}/minidumps` | `{format}` в строке APK | G113 · `classes2.dex` |
| SDK, строка | — | `https://reports.crashlytics.com/spi/v1/platforms/android/apps/{format}/reports` | `{format}` в строке APK | G113 · `classes2.dex` |
| SDK, строка | — | `https://settings.crashlytics.com/spi/v2/platforms/android/apps/{format}/settings` | `{format}` в строке APK | RU23 · `classes2.dex` |
| SDK, строка | — | `https://stat.api.tpns.tencent.com/log/v4/statistics/push` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://stat.api.tpns.tencent.com/v3/mobile/log/upload` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://stat.tpns.sh.tencent.com/log/statistics/push` | Фиксированная строка | CN · `AndroidManifest.xml` |
| SDK, строка | — | `https://t.rdelivery.qq.com/v1/config/pull` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://t.rdelivery.qq.com/v1/sdk/report` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://t.rdelivery.qq.com/v1/sdkconfig/get` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://t.rdelivery.qq.com/v3/config/pull` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://tbs.imtt.qq.com/plugin/DebugPlugin_v2.tbs` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://tcloud.tim.qq.com` | query `seq` | CN · `libgmesdk.so` |
| SDK, строка | — | `https://tdid.m.qq.com` | query `mc` | CN · `classes2.dex` |
| SDK, строка | — | `https://test.snowflake.qq.com/ola/v2` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://tglog.gcloud.qq.com/tglog/report` | Фиксированная строка | G113, RU23 · `libGCloudVoice.so` |
| SDK, строка | — | `https://tun-cos-1258344701.file.myqcloud.com/fp.js` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://tun-cos-1258344701.file.myqcloud.com/my.html` | Фиксированная строка | CN · `classes2.dex` |
| SDK, строка | — | `https://update.crashlytics.com/spi/v1/platforms/android/apps` | Фиксированная строка | G113 · `classes2.dex` |
| SDK, строка | — | `https://update.crashlytics.com/spi/v1/platforms/android/apps/{format}` | `{format}` в строке APK | G113 · `classes2.dex` |
| SDK, строка | — | `https://webpresence.qq.com/getonline` | query `Type` | CN · `classes2.dex` |
| SDK, строка | — | `https://wmsj-userpicupload-1256006132.cos.ap-beijing.myqcloud.com/wmsj_fashi_nan.png` | Фиксированная строка | AG, GP, RU, CN · `global-metadata.dat` |
| SDK, строка | — | `https://www.googleadservices.com/pagead/conversion/app/deeplink` | query `id_type`, `sdk_version`, `rdid`, `bundleid`, `retry` | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/appstate` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/datastoremobile` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/drive` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/drive.appdata` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/drive.apps` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/drive.file` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.activity.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.activity.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.blood_glucose.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.blood_glucose.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.blood_pressure.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.blood_pressure.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.body.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.body.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.body_temperature.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.body_temperature.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.location.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.location.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.nutrition.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.nutrition.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.oxygen_saturation.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.oxygen_saturation.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.reproductive_health.read` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/fitness.reproductive_health.write` | Фиксированная строка | RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/games` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/games.firstparty` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/games_lite` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/plus.login` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/plus.me` | Фиксированная строка | AG, GP, RU · `classes3.dex` · G113, RU23 · `classes.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/userinfo.email` | Фиксированная строка | AG, GP, RU · `classes3.dex` |
| SDK, строка | — | `https://www.googleapis.com/auth/userinfo.profile` | Фиксированная строка | AG, GP, RU · `classes3.dex` |
| SDK, строка | — | `https://www.googleapis.com/oauth2/v4/token` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113 · `classes2.dex` |
| SDK, строка | — | `https://yx{format}.oauth.yandex.ru/auth/finish` | query `platform` · `{format}` в строке APK | G113, RU23 · `classes2.dex` |
| URL в APK | — | `http://wmsj.qq.com/` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `http://wmsj.qq.com/act/agile/145809/index.html` | Фиксированная строка | AG, GP, RU, CN, G113 · `global-metadata.dat` |
| URL в APK | — | `http://wmsj.qq.com/m/` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://accounts.int.ea.com/connect/auth` | query `response_type`, `client_id`, `response_type`, `display` | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://cdn.itopsdk.com/v5/test/nintendo/loginSuccess.html` | Фиксированная строка | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://discord.gg/perfectworldmobile` | Фиксированная строка | AG, GP, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://discord.gg/pwmru` | Фиксированная строка | RU · `global-metadata.dat` |
| URL в APK | — | `https://discord.gg/xgspVRM` | Фиксированная строка | AG, GP, G113 · `global-metadata.dat` |
| URL в APK | — | `https://e97b8a9d672e4ce4845ec6947cd66ef6-sb.accounts.nintendo.com/connect/1.0.0/authorize` | Фиксированная строка | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://game.gtimg.cn/images/wmsj/200.png` | Фиксированная строка | AG, GP, RU, CN, G113 · `global-metadata.dat` |
| URL в APK | — | `https://game.gtimg.cn/images/wmsj/200_new.png` | Фиксированная строка | AG, GP, RU, CN, G113 · `global-metadata.dat` |
| URL в APK | — | `https://game.gtimg.cn/images/wmsj/act/a20181229other/date20181229/a500400.jpg` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://game.gtimg.cn/images/wmsj/act/a20181229other/date20181229/a600338.jpg` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://game.gtimg.cn/images/wmsj/web201806/fav.png` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://game.gtimg.cn/images/wmsj/web201908/other/logo.png` | Фиксированная строка | AG, GP, RU, CN, G113 · `global-metadata.dat` |
| URL в APK | — | `https://img.ssl.msdk.qq.com/msdk_client_test/MSDKWebViewDemo.html` | Фиксированная строка | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://infiplay.com/` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| URL в APK | — | `https://infiplay.com/oauth/callNative` | Фиксированная строка | AG · `classes3.dex` · GP, RU · `classes4.dex` · G113, RU23 · `classes2.dex` |
| URL в APK | — | `https://infiplay.com/shop/pwm/buy/add` | query `server`, `user`, `role`, `product` | RU · `global-metadata.dat` |
| URL в APK | — | `https://infiplay.com/shop/pwm/buy/view` | query `server`, `user`, `role` | RU · `global-metadata.dat` |
| URL в APK | — | `https://m.onestore.co.kr/mobilepoc/etc/downloadGuide.omp` | Фиксированная строка | AG, GP, RU · `classes3.dex`, `global-appstores.json` · G113 · `global-appstores.json` · RU23 · `classes2.dex` |
| URL в APK | — | `https://m.onestore.net/etc/marketDownloadGuide` | Фиксированная строка | AG, GP, RU · `classes3.dex` |
| URL в APK | — | `https://msdk.fastplayhub.com/auth/twitter/redirect.html` | Фиксированная строка | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://play.google.com/store/apps/details` | query `id` | AG · `classes3.dex`, `classes5.dex`, `global-metadata.dat` · GP, RU · `classes4.dex`, `classes5.dex`, `global-metadata.dat` · G113 · `classes3.dex`, `global-metadata.dat` · RU23 · `classes2.dex`, `global-metadata.dat` |
| URL в APK | — | `https://privacy.qq.com/` | Фиксированная строка | RU23 · `global-metadata.dat` |
| URL в APK | — | `https://profile.callofduty.com/codm/loginMobileGame` | Фиксированная строка | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://rule.tencent.com/rule/preview/132da4c7-1b27-47f8-a5b1-55cdf7b84310` | Фиксированная строка | CN · `classes2.dex` |
| URL в APK | — | `https://rule.tencent.com/rule/preview/58f80049-2b68-49e4-a30d-32eb2581e69c` | Фиксированная строка | CN · `classes2.dex` |
| URL в APK | — | `https://rule.tencent.com/rule/preview/58f920d0-7376-4c77-b807-fa10bb5028e3` | Фиксированная строка | AG, GP, RU, CN, G113 · `global-metadata.dat` |
| URL в APK | — | `https://static.perfectworldgames.com/infiplay/login/index.html` | Фиксированная строка | RU23 · `classes2.dex`, `resources.arsc` |
| URL в APK | — | `https://sy.qq.com/wmsj/ingame/` | query `ADTAG` | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://sy.qq.com/wmsj/ingame/` | query `areaid`, `platid`, `partition`, `roleid` | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://t.me/mypwrd` | Фиксированная строка | RU · `global-metadata.dat` |
| URL в APK | — | `https://test.apgame.qq.com:7000/apgame_account_auth` | Фиксированная строка | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://wmsj.qq.com/act/5215/a20210308czfx/index.html` | query `inviteOpenid`, `inviteRoleId`, `inviteToken` | AG, GP, RU, CN, G113 · `global-metadata.dat` |
| URL в APK | — | `https://wmsj.qq.com/app/` | Фиксированная строка | CN · `MSDKConfig.ini` |
| URL в APK | — | `https://wmsj.qq.com/cp/a20181228friend/index.htm` | query `roleid`, `partition`, `areaid`, `platid` | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://wmsj.qq.com/ingame/cp/a20180516bd/index_g.html` | Фиксированная строка | AG, GP, RU, CN, G113, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://www.facebook.com/OfficialPerfectWorldMobile` | Фиксированная строка | AG, GP, G113 · `global-metadata.dat` |
| URL в APK | — | `https://www.facebook.com/mypwrd/` | Фиксированная строка | RU23 · `global-metadata.dat` |
| URL в APK | — | `https://www.facebook.com/mypwrd/` | query `ref` | RU · `global-metadata.dat` |
| URL в APK | — | `https://www.instagram.com/mypwrd/` | Фиксированная строка | RU, RU23 · `global-metadata.dat` |
| URL в APK | — | `https://www.instagram.com/officialperfectworldmobile/` | Фиксированная строка | AG, GP, G113 · `global-metadata.dat` |
| URL в APK | — | `https://www.playperfectworld.com/pay/select.html` | Фиксированная строка | AG, GP · `global-metadata.dat` |
| URL в APK | — | `https://www.youtube.com/c/PerfectWorldMobile` | Фиксированная строка | AG, GP, G113, RU23 · `global-metadata.dat` |

Типовые пути `{asset_path}` видны в самих индексах. `Update.info` задаёт пути слоя Update. Для Sub и Puf в индексах есть, например, `ResData/sub_ResData/common/…`. Общий маршрут в реестре записан один раз. Он применим и к файлам локализации и InjectFix, если их пути есть в индексе. В сохранённых каталогах AG, RU и CN проверены 10 618 записей. Снимок GP отдельно сверил 5 562 записи, совпавшие со снимком AG. [Покрытие](cdn-resources.md) · [Ресурсы и InjectFix](dynamic-resources.md#другие-каналы)

`Update.info` и `ResVersion.txt` получены из установленного снимка Dolphin 1432, `SubUpdate.info` и `SubResVersion.txt` из Dolphin 1701, `PufUpdate.info` и содержимое Puf из Puffer 2178. Эти имена показывают файлы внутри скачанных данных или состояния клиента. Адреса отдельных запросов для этих индексов не зафиксированы. Для Puffer `libgcloud.so` описывает URL, размер и MD5 в ответе, а исходный URL тела в сохранённых данных не установлен. [Снимки CN](cdn-resources.md#cn-18180) · [Порядок запуска](cn-startup.md#когда-запускается-puffer)

Для этих строк сохранённый HTTP-обмен не найден. Директории релизов свежих клиентов проверены по журналам и снимкам. Корневой сегмент URL старых клиентов остаётся неустановленным в этой сверке. [Старые клиенты](client-entry.md#ранее-сохранённые-клиенты)

## Хосты без подтверждённого HTTP-пути

| Хост или группа | APK | Основание |
|---|---|---|
| `download.1.919937361.cs.gcloud.qq.com`, `pre-download.2.919937361.cs.gcloud.qq.com` | CN | `GetDolphinUpdateUrl`, `classes2.dex` `0x2D925C`. Первый хост штатный, второй тестовый `CS`. Каналы `1432` и `1701` указаны отдельно в `resources.arsc`. |
| `puffer.5.919937361.cs.gcloud.qq.com`, `pre-puffer.6.919937361.cs.gcloud.qq.com` | CN | `GetPufferUpdateUrl`, `classes2.dex` `0x2D9368`. Штатный канал `2178`, тестовый `CS` `2177`. |
| `dir.3.919937361.cs.gcloud.qq.com`, `pre-dir.4.919937361.cs.gcloud.qq.com` | CN | `resources.arsc`, `getServerListPath_ZS` и `getServerListPath_CS`. |
| `http://wmydsy-sjy.wmupd.com` | CN | Второй хост `getCDNUrlList` в `resources.arsc`. |
| `mapi.pilistarship.com`, `mapi.perfectworldgames.net` | AG | DNS служебного запроса при конфигурации WPSDK и в отдельном опыте после выбора Guest. [Retry](client-entry.md#что-проверяет-retry) · [Guest](local-lab.md) |
| `log1.pilistarship.com`, `log2.pilistarship.com`, `clientlog.pilistarship.com` | AG | DNS в сохранённых прогонах. |
| `mapi.perfectworldgames.com`, `log1.perfectworldgames.com`, `log2.perfectworldgames.com`, `clientlog.perfectworldgames.com` | RU, G113, RU23 | Для RU DNS в `pwm-local-lab/run/endpoints.jsonl`. Для G113 и RU23 литералы в `resources.arsc` и DEX соответственно. |
| `mapi.perfectworldgames.net`, `ps.perfectworldgames.com` | G113, RU23 | Строки в `resources.arsc` и DEX соответственно. |
| `gmapi.perfectworldgames.com` / `ps.playcomb.com` | G113 / RU23 | Строки в `classes2.dex`. |
| `{prefix}.{service}.appsflyersdk.com` | AG, RU | DNS для AG (`cdn-settings`, `launches`, `inapps`, `conversions`) и RU. `{prefix}` зависит от билда/настройки. Значения из DNS здесь свёрнуты в шаблон. |
| `scv-game.io.naver.com`, `nga.naver.com` | AG | DNS в `pwm-local-lab/run/endpoints-public-cdn.jsonl` и `pwm-publisher-registration/network-metadata.jsonl`. |
| `app.adjust.com`, `app.adjust.io`, `gdpr.adjust.com`, `gdpr.adjust.io`, `ssrv.adjust.com`, `ssrv.adjust.io`, `subscription.adjust.com`, `subscription.adjust.io` | AG, GP, RU | Литералы SDK Adjust в `classes.dex`. DNS двух `app.*` также наблюдался в AG. |
| `hwconfig.gcloudcs.com:443`, `tglog-hw.gcloudsdk.com:443`, `sg.api.translator.voice.gcloudsdk.com:443` | AG, GP, RU | Конфигурация голосового SDK `config.json`, для AG и RU также журнал `GCloudVoice`. |
| `idcconfig.gcloudsdk.com:443`, `tglog.gcloudsdk.com:443`, `harmony.voice.gcloudsdk.com:443`, `api.translator.voice.gcloudsdk.com:443` | CN | Конфигурация голосового SDK `config.json`. |
| `idcconfig.gcloud.qq.com` | G113, RU23 | Строка в `libGCloudVoice.so`. |

Запись DNS показывает имя, которое разрешалось, а TLS ClientHello показывает SNI. Оба вида наблюдения оставляют HTTP-путь, query и тело за пределами видимости. DNS платформенных служб Android присутствует в тех же журналах. Принадлежность таких запросов приложению требует отдельного подтверждения. [Метод наблюдения](local-lab.md)

## Локальные наблюдения

В опытах AG изменённая копия отправляла те же пути CDN на `http://pwm-cdn.release-x.test:8088` и `https://cdn.pwm-release-local.test`. Копия получила ревизию, список миров и установочные файлы. `/healthz`, `/bootstrap`, `POST /accounts`, `POST /session`, `GET /characters` и `POST /characters` относятся к контролю собственного стенда и его тестовому клиенту. Игровое подключение APK на стенде использовало отдельный TCP. [Замена адреса CDN](global-local-bootstrap.md) · [HTTPS и API стенда](global-https-and-gameplay-data.md) · [Сценарий местного входа](local-prototype.md)

## Пределы полноты

Реестр охватывает найденные маршруты приложения и SDK в шести исходных пакетах и сохранённых наблюдениях. Сопоставлены `resources.arsc`, DEX, `global-metadata.dat`, выбранные конфигурации, нативные строки, журналы и манифесты CDN. URL из лицензий, примеров и пространств имён XML исключены из числа маршрутов. Динамические URL из ответов SDK, WebView и IFix видны только в той мере, в которой их сохранил прежний прогон. Наличие статического пути не устанавливает актуальность сервиса, доступность метода или параметры конкретной сессии. Новых сетевых запросов для этого реестра не выполнялось. [Границы сетевых наблюдений](network.md#границы-наблюдений) · [Динамические каналы](dynamic-resources.md#другие-каналы)
