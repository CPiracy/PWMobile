#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || $1 != --output ]]; then
  echo "Usage: ANDROID_HOME=/path/to/sdk bash $0 --output OUTPUT_DIR" >&2
  exit 2
fi

source_dir=$(cd -- "$(dirname -- "$0")" && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME to the Android SDK directory}/build-tools/36.0.0
android_jar=$ANDROID_HOME/platforms/android-34/android.jar
min_sdk=24
mkdir -p -- "$2"
output_dir=$(cd -- "$2" && pwd)
build=$(mktemp -d "$output_dir/.build.XXXXXXXX")
trap 'rm -rf -- "$build"' EXIT
mkdir "$build/classes"

"$tools/aapt2" compile --dir "$source_dir/res" -o "$build/resources.zip"
"$tools/aapt2" link -I "$android_jar" --manifest "$source_dir/AndroidManifest.xml" \
  --min-sdk-version "$min_sdk" --target-sdk-version 34 --version-code 1 --version-name 0.1.0 \
  -o "$build/unsigned.apk" "$build/resources.zip"
javac --release 8 -Xlint:-options -encoding UTF-8 -classpath "$android_jar" -d "$build/classes" \
  "$source_dir"/src/org/cpiracy/pwmobile/diagnostics/*.java
jar --create --file "$build/classes.jar" -C "$build/classes" .
"$tools/d8" --min-api "$min_sdk" --lib "$android_jar" --output "$build" "$build/classes.jar"
jar --update --file "$build/unsigned.apk" -C "$build" classes.dex
"$tools/zipalign" -P 16 -f 4 "$build/unsigned.apk" "$build/aligned.apk"

key=$output_dir/diagnostic-debug.p12
if [[ ! -f $key ]]; then
  keytool -genkeypair -keystore "$key" -storetype PKCS12 -storepass android \
    -alias diagnostic -dname "CN=PWMobile Diagnostics Debug" -keyalg RSA -keysize 2048 -validity 10000
fi

apk=pwmobile-diagnostics.apk
"$tools/apksigner" sign --ks "$key" --ks-key-alias diagnostic --ks-pass pass:android \
  --v4-signing-enabled false --out "$build/$apk" "$build/aligned.apk"
"$tools/apksigner" verify --verbose "$build/$apk"
"$tools/zipalign" -c -P 16 4 "$build/$apk"
mv -f -- "$build/$apk" "$output_dir/$apk"
printf '%s\n' "$output_dir/$apk"
