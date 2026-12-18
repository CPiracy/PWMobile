# Вариант 2: штатные listener-ы WPSDK как доставка результата

Отличие от `../auth/` (вариант 1, прямой `UnitySendMessage` из Bridge):
патчится `SDKService.initSDK()` — всё его тело это проводка WPSDK
(`GlobalSDKGamePlatform.initSdk(activity, $2, $3, $4)`), поэтому полная
замена тела не теряет локальную часть `init()` (версия, activity,
`SetUpConfigAppID`). Прежний сбой верификации D8 относился к **append**-хуку
в `init`, а не к замене тела; `initSDK` — более узкий и безопасный шов.

`SDKServiceOverride.initSDK() (пакет lab.pwm.auth.listener)`:
- конструирует штатные `SDKService$3`/`$4` **рефлексией** с null outer:
  классы package-private (access 0x0000), прямое `new` из нашего пакета
  даёт `IllegalAccessError`; `onLoginSuccess` не читает `this$0`
  (только `uid + "\t" + token` → `AndroidHelper.onLogin`), поэтому null
  outer безопасен; поле `unity3DActivity` тоже читается рефлексией (private);
- передаёт их в `Bridge.setDelivery` — исходы входа (success/fail/logout)
  идут через штатные callback-объекты, формат Unity-сообщений не
  переопределяется и не дублируется;
- в сам WPSDK передаёт инертные моки по интерфейсам
  `IGlobalSdkAPICallback$*` (менеджер WPSDK инициализируется как раньше,
  его ветки входа остаются мертвы).

Триггеры (`doLogin/doLogout/enterUserCenter`) — те же редиректы, что в
варианте 1. Хвостовой хук `jniCall` здесь **не нужен**: штатный диспетчер
`SDKService$5` в ветках `doLogin`/`doLogout` вызывает одноимённые методы
`SDKService` (сверено по дизассемблеру), а ленивая инициализация Bridge
переехала в `initSDK` (activity к этому моменту уже сохранён в `init`).

Переопределения `PlatformHelper` остаются, они не связаны с доставкой
callback-ов: `getCDNUrlList`/`getCDNIP` (CDN только от сервера после логина),
`isEnableUpdate` (гейт «формы до докачки»), `getDeviceUDID` (`CG_LOGIN.bimac`:
карта WPSDK `getDFUniqueIDs()` пуста и с моками).

## Сборка

```sh
export ANDROID_HOME=/data/pwmobile/android-sdk
export MORPHE_DESKTOP=/data/pwmobile/tools/morphe-desktop-2.7.0-all.jar
export LAB_PASSWORD=pwm123   # keytool self-test в build.sh
AUTH_PATCH=$PWD/experiments/morphe/auth-listener/PwmAuthListenerPatch.kt \
  bash experiments/morphe/build.sh <mpp-out>
VARIANT=listener MPP=<mpp-out> NAME=listener1 REPATCH=1 INSTALL=1 \
  bash experiments/morphe/lab/build-lab-apk.sh
```

Compile-time stub-ы контракта (`stubs/`) существуют только для javac:
в рантайме настоящие интерфейсы и `$3/$4` загружаются из штатных DEX раньше
нашего `classes9.dex`.

## Что вариант 2 не меняет

- Издательский конфиг-запрос `initSdk` (`POST /c/api/config/getV2`) остаётся,
  как и в варианте 1: моки меняют только получателей callback-ов.
- Ранние модули (`GlobalApplication.onCreate → GlobalSdk.init`, lifecycle
  Activity) живут вне `SDKService` и не затрагиваются обоими вариантами.
- Гейт «формы до ресурсов» и подстановка CDN — общие (`Bridge`).
