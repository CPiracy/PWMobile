# Perfect World Mobile — исследование совместимости

Срез от 4 декабря 2026 года. Лабораторная сборка Global 1.799.0 показала сохранённого персонажа в Etherblade, в окне характеристик и в сумке. Во всех трёх сборках сверены каталоги подземелий и ссылки основной линии. В RU и Global измерено покрытие геометрии, навигации, мини-карт и музыки по сохранённым каталогам CDN.

- [Журнал проверок и работ до полного запуска](progress.md)
- [Архитектура будущего выпуска и связанные задачи](server-architecture.md)
- [План проверки интеграции до карты](android-login-integration-plan.md)
- [Вход в учебном Android-приложении](android-login-experiment.md)
- [Практикум Morphe](morphe-course.md) · [Проверки учебных APK и Global](morphe-learning-plan.md)
- [Матрица приёмки интерфейса Android](ui-acceptance.md)
- [Голосовой чат в группах и подземельях](voice-chat.md)
- [Инвентаризация игровых данных Global APK](apk-content-inventory.md)
- [Матрица проверок по игровым системам APK](apk-content-coverage.md)
- [Клиенты, хэши и каналы получения](clients.md)
- [Источники загрузки APK и OBB](apk-download-sources.md)
- [Перепаковка APK Global и сравнение движков](apk-repackaging-engines.md)
- [Google SDK в Global и способы отключения](google-sdk-4pda.md)
- [Порядок загрузки Dolphin и входа CN](cn-startup.md)
- [Первичная карта сетевых сообщений и обработчиков](network.md)
- [Релизные Android APK, IFix и готовность сцены](android-release-study.md)
- [Локальный сетевой стенд и границы входа](local-lab.md)
- [Локальный прототип с собственной сессией](local-prototype.md)
- [Сценарии одиночной кампании на стенде и сверка Global](server-scenarios.md)
- [Матрица приёмки self-hosted Global и проверка двух аккаунтов](self-hosted-acceptance.md)
- [Штатный выбор языков Global](global-locales.md)
- [Перенос локализаций Global через CDN](global-localization-cdn-audit.md)
- [Чистый запуск лабораторной сборки Global с локальным CDN](global-local-bootstrap.md)
- [HTTPS Global и происхождение игровых параметров](global-https-and-gameplay-data.md)
- [Сверка сценариев с классическим PW 1.7.2, 1.7.6 и клиентом 4311](classic-scenario-crosscheck.md)
- [Штатный выбор мира и контрольные запуски RU и Global](client-entry.md)
- [Интеграция собственного модуля входа в Android](morphe-auth-bridge.md)
- [Методы SDKService и границы патча](morphe-sdkservice-inventory.md)
- [Данные для сюжетного сервера и проверенная цепочка](world-data.md)
- [Скопированные каталоги Android CDN и покрытие ресурсов](cdn-resources.md)
- [Вклад Update, Sub и Puffer в покрытие подземелий](cache-layers.md)
- [Windows Android Emulator и готовый кэш Global](windows-android-pilot.md)
- [Установка полного кэша и первый игровой вход Global](global-runtime.md)
- [Код динамической загрузки трёх клиентов](dynamic-resources.md)
- [Покрытие всего каталога подземелий](dungeon-coverage.md)
- [Навигационные сетки и переключаемые регионы](navigation.md)
- [Квестовые ссылки и открытые вопросы серверной части](server-readiness.md)
- [Исполнение квестовых событий и указатели сценариев](quest-runtime.md)
- [Почему останавливается пакетная сборка заданий](quest-admission-study.md) · [Воспроизведение](quest-admission-replay.md)
- [Проект сборки и исполнения заданий](quest-architecture.md) · [Учёт заданий в балансировщике](quest-balancer.md)
- [Источники NPC, фазы подземелий и состояние персонажа](world-runtime.md)
- [Проверка автономного прохождения](offline-verification.md)
- [Воспроизводимые проверки и инструменты](../experiments/README.md)

## С чем сравнивать

В [CPiracy/PWServer](https://github.com/CPiracy/PWServer) упаковывается сервер классического Perfect World в DEB и Docker. [VYF-71](https://linear.app/vyfadeev/issue/VYF-71/offlajn-opyt-dlya-perfect-world-server) задаёт офлайн-цель для классического PW 1.7.6. Для PWM это аналог пользовательского сценария. Для сравнения протоколов нужен исходный сетевой код классического клиента и сервера, например локальное зеркало `GitHub/huzeming-176source` в папке материалов с ревизией `c0992a29c0848de4de139a8958ceb11edcf2d38b`.

| Проверка | Эталон классического PW 1.7.6 | Что должно совпасть в PWM |
|---|---|---|
| Транспорт и кадр | В `ActiveIO` есть TCP. `Protocol::Encode/Decode` используют `CompactUINT(type)` и длину сериализованного тела. [TCP](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/share/io/activeio.h#L80), [декодер](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/share/io/protocol.h#L534) | Реальный вызываемый транспорт, порядок байтов, кодирование типа и размера, границы сообщений |
| Начало сеанса | `Challenge` 1, `KeyExchange` 2, `Response` 3. `gclient/keyexchange.hpp` переключает режим обработки потока после обмена. [Реестр](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cnet/rpcalls.xml#L1217), [смена режима](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cnet/gclient/keyexchange.hpp#L34) | ID, направление, поля, ветки ошибок и переходы состояний после ответа |
| Персонажи и мир | `RoleList/RoleList_Re` 82/83, `CreateRole/CreateRole_Re` 84/85, `SelectRole/SelectRole_Re` 70/71, `EnterWorld` 72. [Список и создание](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cnet/rpcalls.xml#L1498), [выбор и вход](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cnet/rpcalls.xml#L1379) | Порядок полей на байтах, модуль регистрации обработчиков, изменения клиентского состояния |
| Данные | В локальном клиенте PW 1.7.6 Build 4311 присутствуют Angelica `.pck`, `element/data/elements.data`, `tasks.data` и `gshop.data`. Исходник содержит проверку версии `elements.data`. [Загрузчик](https://github.com/huzeming/176source/blob/c0992a29c0848de4de139a8958ceb11edcf2d38b/cgame/gs/template/elementdataman.cpp#L6392) | Заголовок, версия, представление записи и хотя бы одна независимо прочитанная структура |
| Логика | На стороне классического сервера доступны обработчики мира и исходники вычислений навыков в `cgame` и `cskill`. [Классический PW](https://github.com/huzeming/176source) | Место принятия решения в PWM. Наличие таблицы, интерфейса или обработчика ответа на клиенте не устанавливает авторитетную сторону |

Проверка локального пакета `perfect-world-data_1.7.6~20261201_all.deb` подтвердила каталог `opt/pwserver/data/gamed/config/m01/`. Его присутствие согласуется с обсуждением RaGEZONE. Назначение карты и связь с PWM остаются открытыми. В изученных обсуждениях и результатах поиска GitHub готовый эмулятор оригинального мобильного клиента не обнаружен. `pwm_engine` описан автором как отдельно написанная браузерная игра. [RaGEZONE 2017](https://forum.ragezone.com/threads/perfect-world-mobile.1129352/), [RaGEZONE 2021](https://forum.ragezone.com/threads/help-with-emu-perfect-world-mobile.1196808/), [`pwm_engine`](https://github.com/hackforumsru/pwm_engine), [архив версий 4PDA](https://4pda.to/forum/index.php?showtopic=913476&st=860).

В PWM найден заголовок с 4-байтовой длиной и 2-байтовым ID в сетевом порядке. У Classic PW тип и размер имеют переменную длину и идут в другом порядке. Значения `MessageID` для выбора персонажа различаются даже между мобильными выпусками. Для первого опыта предлагается один подтверждённый профиль сборки, переносимость отдельных структур нужно проверять отдельно.

## Следующий этап

После диагностического входа требуется штатная локальная авторизация и проверка канала Google Play с нашим игровым TCP. Первые открытые игровые проверки включают характеристики персонажа, состояние сумки, NPC и смену сцен. Для оценки готовности применяются критерии по всему каталогу подземелий и обязательным веткам кампании. [Журнал проекта](progress.md), [серверные зависимости](server-readiness.md#когда-можно-говорить-о-достаточности), [контрольные опыты](offline-verification.md).
