#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "Usage: bash pair/build.sh NEW_OUTPUT_DIR" >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
api=$ANDROID_HOME/platforms/android-37.0/android.jar
mkdir -- "$1"
out=$(cd "$1" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir classes gen
"$tools/aapt2" compile --dir "$src/res" -o res.zip
"$tools/aapt2" link -I "$api" --manifest "$src/AndroidManifest.xml" --java gen -o unsigned.apk res.zip
javac --release 17 -encoding UTF-8 -classpath "$api" -d classes "$src"/*.java gen/lab/pwm/pair/R.java
"$tools/d8" --min-api 34 --lib "$api" --output . classes/lab/pwm/pair/*.class
jar uf unsigned.apk classes.dex
"$tools/zipalign" -P 16 4 unsigned.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=OfflinePair -validity 1
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out "$out/pair.apk" aligned.apk
"$tools/apksigner" verify "$out/pair.apk"
"$tools/aapt2" dump permissions "$out/pair.apk" >"$out/permissions.txt"
if grep -q 'uses-permission' "$out/permissions.txt"; then
    echo "The exercise cannot request permissions" >&2
    exit 1
fi
