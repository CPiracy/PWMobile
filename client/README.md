# Утилита клиента Perfect World Mobile

Из этого каталога запустите `uv run client --help`, чтобы посмотреть справку.

```console
uv run client versions
uv run client download apk inputs/apk
uv run client download cdn inputs/cdn --region ru --version 1.781.3
uv run client patch apk source.apk output.apk
uv run client patch cdn source-cdn output-cdn --add-locale ru
```

По умолчанию `--region` выбирает `global`. При пропуске `--version` команды
загрузки используют `latest` для указанного региона.

В макете команды `versions`, `download` и `patch` выводят предпросмотр выбранной
операции и её параметров.
