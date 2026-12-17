#!/usr/bin/env bash
set -euo pipefail
src=$(realpath "$(dirname "$0")/..")
tools="$ANDROID_HOME/build-tools/36.0.0"
sdk="$ANDROID_HOME/platforms/android-37.0/android.jar"
mkdir -p entry/classes
javac --release 17 -encoding UTF-8 -classpath "$sdk" -d entry/classes \
    "$src/entry/Start.java" "$src/api/LessonApi.java" "$src/api/Renewal.java"
"$tools/d8" --lib "$sdk" --min-api 34 --output entry entry/classes/lab/pwm/dialog/*.class
openssl x509 -in "$1" -out entry/ca.pem
