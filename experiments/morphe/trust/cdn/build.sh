#!/usr/bin/env bash
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_HOME:?}/build-tools/36.0.0
api=$ANDROID_HOME/platforms/android-35/android.jar
mkdir -- "$1"
cd "$1"
mkdir classes
javac --release 17 -encoding UTF-8 -cp "$api" -d classes "$src/../PeerTrust.java" "$src/../ServerTrust.java" "$src/CdnTrustActivity.java"
jar cf check.jar -C classes .
"$tools/d8" --lib "$api" --min-api 35 check.jar
"$tools/aapt2" link -I "$api" --manifest "$src/AndroidManifest.xml" -o check.apk
"$tools/aapt" add check.apk classes.dex
keytool -genkeypair -keystore test.jks -alias test -storepass android -keypass android -keyalg RSA -validity 1 -dname CN=Test
"$tools/apksigner" sign --ks test.jks --ks-pass pass:android check.apk
