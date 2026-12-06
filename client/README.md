# Утилита клиента Perfect World Mobile

Из этого каталога запустите `uv run client --help`, чтобы посмотреть справку.

```console
uv run client download apk inputs/apk-global
uv run client download apk inputs/apk-ru --region ru
uv run client download apk inputs/apk-cn --region cn --adb
uv run client download apk inputs/apk-global --device SERIAL
uv run client download cdn inputs/cdn --region ru
uv run client patch apk source.apk output.apk
uv run client patch cdn source-cdn output-cdn --add-locale ru
```

`download apk` по умолчанию выбирает Global и копирует пакет из Google Play
с подключённого Android. Для RU и CN команда читает текущую ссылку у
издателя и скачивает APK по HTTPS. `--adb` и `--device` выбирают Android
для любого региона. Укажите новый или пустой каталог для результата.

Для ADB включите режим разработчика и USB-отладку на телефоне. Подробности
есть в `uv run client download apk --help`.

Команды `download cdn` и `patch` выводят предпросмотр.
