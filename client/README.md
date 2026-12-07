# Утилита клиента Perfect World Mobile

## Установка uv

### Windows (WinGet)

```powershell
winget install --id astral-sh.uv --exact
```

### Ubuntu

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### macOS (Homebrew)

```bash
brew install uv
```

Откройте новый терминал и проверьте установку командой `uv --version`.
[Официальная инструкция uv](https://docs.astral.sh/uv/getting-started/installation/)

## Ручная загрузка клиента

Откройте APKCube для нужного издания.

- Global (`com.pwrd.pwm`). [Perfect World Mobile](https://apkcube.com/apk-downloader?url=com.pwrd.pwm)
- RU (`com.pwrd.pwmru`). [Perfect World Mobile Gods War](https://apkcube.com/apk-downloader?url=com.pwrd.pwmru)

Проверьте имя пакета и нажмите `Get APK`. Для комплекта ARM64 выберите
`64-bit ARM` в параметрах загрузки.

Сохраните полученный APK или архив APKS/XAPK целиком. Если OBB выданы
отдельными файлами, сохраните их рядом с APK.

## Использование

Из этого каталога запустите `uv run client --help`, чтобы посмотреть справку.

```console
uv run client download apk inputs/apk-global
uv run client download apk inputs/apk-ru --region ru
uv run client download apk inputs/apk-cn --region cn --adb
uv run client download cdn inputs/cdn --region ru
uv run client patch apk source.apk output.apk
uv run client patch cdn source-cdn output-cdn --add-locale ru
```

`download apk` по умолчанию выбирает Global и копирует пакет из Google Play
с подключённого Android. Для RU и CN команда читает текущую ссылку у
издателя и скачивает APK по HTTPS. Флаг `--adb` включает копирование
с Android для любого региона. Укажите новый или пустой каталог для результата.

Во время передачи команда показывает имя файла и шкалу прогресса
в интерактивном терминале через stderr.
Готовые пути выводятся в stdout после сохранения всего комплекта.

При копировании с Android утилита сама выбирает единственное устройство,
готовое к работе через ADB. Для USB-подключения запускайте утилиту на системе,
к которой подключён телефон. Включите на телефоне режим разработчика и
USB-отладку. Подробности есть в `uv run client download apk --help`.
После установки ADB через WinGet откройте новый PowerShell, чтобы Windows
передала ему обновлённый `PATH`.

Команды `download cdn` и `patch` выводят предпросмотр.
