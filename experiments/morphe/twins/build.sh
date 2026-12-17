#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 1 ]]; then
    echo "Usage: bash twins/build.sh NEW_OUTPUT_DIR" >&2
    exit 2
fi
umask 077
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
api=$ANDROID_HOME/platforms/android-37.0/android.jar
mkdir -- "$1"
out=$(cd "$1" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir -p gen classes res/xml res/raw
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -noenc -days 1 \
    -subj /CN=Loopback -addext subjectAltName=IP:127.0.0.1 -keyout "$out/board.key" -out "$out/board.pem"
cp "$out/board.pem" res/raw/
cp "$src/loopback.xml" res/xml/
"$tools/aapt2" compile --dir "$src/../pair/res" -o strings.zip
"$tools/aapt2" compile --dir res -o network.zip
"$tools/aapt2" link -I "$api" --manifest "$src/AndroidManifest.xml" --java gen -o unsigned.apk strings.zip network.zip
javac --release 17 -encoding UTF-8 -classpath "$api" -d classes "$src"/*.java gen/lab/pwm/twins/R.java
"$tools/d8" --min-api 34 --lib "$api" --output . classes/lab/pwm/twins/*.class
jar uf unsigned.apk classes.dex
"$tools/zipalign" -P 16 4 unsigned.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=Twins -validity 1
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out "$out/twins.apk" aligned.apk
"$tools/apksigner" verify "$out/twins.apk"
"$tools/aapt2" dump permissions "$out/twins.apk"
