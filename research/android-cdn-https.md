# Доверие к HTTPS-серверу ресурсов

## Контроль с установленным корнем

На RTX в изолированной сети Android 15 (API 35) обращался к нашему [CDN](../experiments/morphe/lab/cdn-server.py) через loopback и ADB reverse. Для двух независимых центров сертификации дважды запускали [issue.sh](../experiments/morphe/api/issue.sh). В отдельном тестовом APK первый публичный корень был единственным якорем доверия в Network Security Config. Системное хранилище не менялось.

| Проверка | Результат |
|---|---|
| Корень в списке стандартного TrustManager приложения | Да |
| GET https://127.0.0.1:19544/check.txt | 200, содержимое совпало |
| Второй центр сертификации на порту 19545 | SSLHandshakeException |
| Имя localhost при сертификате только для IP | SSLPeerUnverifiedException |

Проверка подтверждает поведение Android HttpsURLConnection при заранее заданном доверии. В ней не участвовали Unity и динамическое подтверждение первого подключения. Сертификаты временные. Ключи и APK в Git не входят.

## Первое подключение без встроенного корня

В [тестовом приложении](../experiments/morphe/trust/cdn/CdnTrustActivity.java) нет файла CA. Системное хранилище не меняется. При первой попытке обычная проверка TLS отклоняет незнакомую цепочку. [PeerTrust](../experiments/morphe/trust/PeerTrust.java) проверяет предъявленный самоподписанный корень, цепочку и IP лабораторного сервера. Это ещё не удостоверяет владельца. Отпечаток SHA-256 необходимо сверить по независимому каналу до подтверждения. Без корня в предъявленной цепочке проверка останавливается.

После подтверждения приложение создаёт отдельное HTTPS-соединение с этим корнем, проверяет имя штатным механизмом Android и читает контрольный файл без перенаправлений. Только после проверки ответа сохраняет публичный сертификат для одного адреса и порта. При смене корня запрос завершается ошибкой. Автоматической замены доверия нет.

### Воспроизведение

На изолированном стенде с Android 15, SDK 35, build-tools 36.0.0 и JDK 21 из каталога experiments/morphe. Оба процесса CDN слушают на всех интерфейсах, поэтому в опыте использовано отдельное сетевое пространство только с loopback. Укажите ANDROID_HOME и выберите отдельный тестовый эмулятор.

```bash
work=$(mktemp -d)
mkdir "$work/site"
printf 'cdn-ok\n' > "$work/site/check.txt"
bash api/issue.sh "$work/first"
bash api/issue.sh "$work/other"
bash trust/cdn/build.sh "$work/build"
python3 lab/cdn-server.py --root "$work/site" --port 19544 --cert "$work/first/server.pem" --key "$work/first/server.key" &
first=$!
python3 lab/cdn-server.py --root "$work/site" --port 19545 --cert "$work/other/server.pem" --key "$work/other/server.key" &
other=$!
adb reverse tcp:19544 tcp:19544
adb install "$work/build/check.apk"
openssl x509 -in "$work/first/ca.pem" -noout -fingerprint -sha256
adb shell am start -W -n lab.pwm.cdntrust/lab.pwm.trust.CdnTrustActivity
```

Для каждого перезапуска выполните `adb shell am force-stop lab.pwm.cdntrust` и повторите команду запуска. Журнал читается через `adb logcat -d -s CdnTrust:I`. После проверки остановите процессы командой `kill "$first" "$other"`, снимите проброс через `adb reverse --remove tcp:19544` и удалите временный каталог стенда с одноразовыми ключами.

| Действие | Наблюдение на RTX |
|---|---|
| Чистая установка, отмена | Нет GET. После перезапуска снова запрошено подтверждение |
| Сверка полного отпечатка на экране с OpenSSL и подтверждение | HTTPS 200, содержимое совпало |
| Холодный запуск | HTTPS 200 без диалога |
| `adb reverse tcp:19544 tcp:19545` и перезапуск | SSLHandshakeException, у второго сервера нет GET |
| `adb reverse tcp:19544 tcp:19544` и перезапуск | Исходное доверие сохранено, HTTPS 200 |

Журнал первого сервера содержит три GET, второго — ноль. Это проверка HttpsURLConnection для одного фиксированного адреса. Она не устанавливает доверие для Unity, не проверяет смену произвольных адресов и не меняет основной клиент.
