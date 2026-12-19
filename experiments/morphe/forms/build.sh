#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 1 && ( $# != 2 || ${2:-} != --module-only ) ]]; then
    echo "Usage: bash forms/build.sh NEW_OUTPUT_DIR [--module-only]" >&2
    exit 2
fi
umask 077

src=$(cd "$(dirname "$0")" && pwd)
sdk=${ANDROID_HOME:?Set ANDROID_HOME}
tools="$sdk/build-tools/36.0.0"
api="$sdk/platforms/android-35/android.jar"
dest=$(realpath -m "$1")
repo=$(git -C "$src" rev-parse --show-toplevel 2>/dev/null || true)
if [[ -n $repo && ( $dest == "$repo" || $dest == "$repo/"* ) ]]; then
    echo "Choose a directory outside the repository" >&2
    exit 2
fi
mkdir -- "$dest"
cd "$dest"
mkdir session-classes checks

javac --release 17 -encoding UTF-8 -d checks "$src/../centered/"{Rules,RulesTest}.java
java -ea -cp checks lab.pwm.dialog.RulesTest
javac --release 17 -encoding UTF-8 -cp "$api" -d session-classes \
    "$src/"{AuthSession,FormTrust,ProfileStore}.java \
    "$src/../api/"{LessonApi,Renewal}.java \
    "$src/../centered/Rules.java" "$src/../trust/PeerTrust.java"
jar cf auth-session.jar -C session-classes .
if [[ ${2:-} == --module-only ]]; then
    printf 'PASS authentication module build\n'
    exit 0
fi
mkdir demo-classes
javac --release 17 -encoding UTF-8 -cp "$api:auth-session.jar" -d demo-classes "$src/FormsActivity.java"
jar cf forms-demo.jar -C demo-classes .
"$tools/d8" --min-api 35 --lib "$api" auth-session.jar forms-demo.jar
"$tools/aapt2" link -I "$api" --manifest "$src/AndroidManifest.xml" -o base.apk
"$tools/aapt" add base.apk classes.dex
"$tools/zipalign" -P 16 4 base.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -alias forms -storepass:env LAB_PASSWORD \
    -keyalg RSA -validity 1 -dname CN=FormsTest
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out forms.apk aligned.apk
"$tools/apksigner" verify forms.apk
"$tools/zipalign" -c -P 16 4 forms.apk
printf 'PASS forms build\n'
