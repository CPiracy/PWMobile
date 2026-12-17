#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 || -z "$1" ]]; then
    echo "Usage: bash android/build.sh NEW_OUTPUT_DIR" >&2
    exit 2
fi
umask 077
src=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$src/../../../.." && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
api=$ANDROID_HOME/platforms/android-37.0/android.jar
library=$(realpath "${PROTOBUF_JAR:?Set PROTOBUF_JAR}")
test "$(sha256sum < "$library" | cut -d' ' -f1)" = 8540247fad9e06baefa8fb45eb313802d019f485f14300e0f9d6b556ed88e753
out=$(realpath -m -- "$1")
if [[ "$out" == "$repo" || "$out" == "$repo/"* ]]; then
    echo "Choose a directory outside the repository" >&2
    exit 2
fi
mkdir -- "$out"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir assets classes
cp "$repo/prototype/src/pwm/protocol/catalog.pb" assets/
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$repo/experiments"
export UV_PROJECT_ENVIRONMENT="$work/venv"
uv sync --project "$repo/prototype" --offline --locked --no-dev --no-install-project --quiet
venv/bin/python -m protocol.interop.vectors assets/catalog.pb > assets/input.tsv
cut -f1-4 assets/input.tsv > expected.tsv
venv/bin/python -m protocol.interop.vectors assets/catalog.pb --verify < expected.tsv
count=$(wc -l < expected.tsv)
test "$count" -gt 0
printf '%s %s\n' "$count" "$(sha256sum < expected.tsv | cut -d' ' -f1)" > assets/expected.txt

javac --release 17 -encoding UTF-8 -classpath "$api:$library" -d classes \
    "$src/../Interop.java" "$src/Verify.java"
java -Xmx128m -cp "classes:$library" lab.pwm.wire.Interop assets/catalog.pb \
    < assets/input.tsv | cmp - expected.tsv
"$tools/d8" --min-api 34 --lib "$api" --output . classes/lab/pwm/wire/*.class "$library"
"$tools/aapt2" link -I "$api" --manifest "$src/AndroidManifest.xml" -A assets \
    --version-name 1.0 --version-code 1 -o original.apk
jar uf original.apk classes.dex
"$tools/zipalign" -P 16 4 original.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=OfflineProtobuf -validity 1
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out "$out/wire.apk" aligned.apk
"$tools/apksigner" verify --verbose "$out/wire.apk"
cp assets/expected.txt "$out/"
cat "$out/expected.txt"
