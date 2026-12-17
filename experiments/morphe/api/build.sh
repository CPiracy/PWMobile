#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 && ( $# != 3 || ${3:-} != --first-contact ) ]]; then
    echo "Usage: bash api/build.sh NEW_OUTPUT_DIR LESSON_CA_PEM [--first-contact]" >&2
    exit 2
fi
umask 077
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
api=$ANDROID_HOME/platforms/android-37.0/android.jar
desktop=$(realpath "${MORPHE_DESKTOP:?Set MORPHE_DESKTOP}")
ca=$(realpath "$2")
repo=$(realpath "$src/../../..")
dest=$(realpath -m -- "$1")
if [[ "$dest" == "$repo" || "$dest" == "$repo/"* ]]; then
    echo "Choose a directory outside the repository" >&2
    exit 2
fi
mkdir -- "$1"
out=$(cd "$1" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir -p gen classes res/xml res/raw
openssl x509 -in "$ca" -out res/raw/lesson_ca.pem
openssl x509 -in res/raw/lesson_ca.pem -noout -ext basicConstraints | grep -q 'CA:TRUE'
openssl verify -CAfile res/raw/lesson_ca.pem res/raw/lesson_ca.pem
mkdir res/values
first=false
if [[ ${3:-} == --first-contact ]]; then
    first=true
    printf '%s\n' '<network-security-config><base-config cleartextTrafficPermitted="false"><trust-anchors>' \
        '<certificates src="system" /></trust-anchors></base-config></network-security-config>' > res/xml/lesson.xml
else
    cp "$src/lesson.xml" res/xml/
fi
printf '<resources><bool name="first_contact">%s</bool></resources>\n' "$first" > res/values/approval.xml
bash "$src/../messages/build.sh" "$work/messages"
messages="$work/messages/lesson-messages.jar"
runtime="$work/messages/protobuf-javalite-3.25.5.jar"
bash "$src/../build.sh" "$work/control" > "$out/build.log" 2>&1
"$tools/aapt2" compile --dir "$src/../dialog/res" -o strings.zip
cp -r "$src/res/." res/
"$tools/aapt2" compile --dir res -o network.zip
"$tools/aapt2" link -I "$api" --manifest "$src/AndroidManifest.xml" --java gen \
    --version-name 1.0 --version-code 1 -o original.apk strings.zip network.zip
javac --release 17 -encoding UTF-8 -classpath "$api:$messages:$runtime" -d classes "$src"/*.java \
    "$src/../dialog/Lab.java" "$src/../dialog/Intro.java" "$src/../trust/PeerTrust.java" gen/lab/pwm/dialog/R.java
"$tools/d8" --min-api 34 --lib "$api" --output . classes/lab/pwm/dialog/*.class classes/lab/pwm/trust/*.class "$messages" "$runtime"
jar uf original.apk classes.dex
java -jar "$desktop" patch --unsigned -p control/identity.mpp -o lesson.apk original.apk > "$out/patch.log" 2>&1
grep -F 'Applied: Lab identity' "$out/patch.log"
grep -F 'Applied: Open offline dialogs' "$out/patch.log"
test "$(grep -c 'Applied:' "$out/patch.log")" -eq 2
"$tools/zipalign" -P 16 4 lesson.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=LoopbackOnly -validity 1
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out "$out/api.apk" aligned.apk
"$tools/apksigner" verify "$out/api.apk"
"$tools/zipalign" -c -P 16 4 "$out/api.apk"
"$tools/aapt2" dump badging "$out/api.apk" > "$out/badging.txt"
grep -Fq "package: name='lab.pwm.practice'" "$out/badging.txt"
grep -Fq "launchable-activity: name='lab.pwm.dialog.Lab'" "$out/badging.txt"
"$tools/aapt2" dump xmltree "$out/api.apk" --file AndroidManifest.xml > "$out/manifest.txt"
"$tools/aapt2" dump xmltree "$out/api.apk" --file res/xml/lesson.xml > "$out/security.txt"
if [[ $first == true ]]; then
    grep -F 'src="system"' "$out/security.txt"
    if grep -Fq 'src=@' "$out/security.txt"; then
        echo "Unexpected app trust anchor" >&2
        exit 1
    fi
else
    grep -F 'src=@' "$out/security.txt"
fi
grep 'targetPackage' "$out/manifest.txt" | grep -F 'lab.pwm.practice'
"$tools/aapt2" dump permissions "$out/api.apk" > "$out/permissions.txt"
test "$(grep -c '^uses-permission' "$out/permissions.txt")" -eq 1
grep -F 'android.permission.INTERNET' "$out/permissions.txt"
python3 -B - "$out/api.apk" <<'PY'
from pathlib import Path
from zipfile import ZipFile
import sys

with ZipFile("original.apk") as before, ZipFile(sys.argv[1]) as after:
    for name in ("classes.dex", "res/xml/lesson.xml", "res/raw/lesson_ca.pem"):
        if before.read(name) != after.read(name):
            raise SystemExit(f"Unexpected patch change: {name}")
    if after.read("res/raw/lesson_ca.pem") != Path("res/raw/lesson_ca.pem").read_bytes():
        raise SystemExit("Unexpected lesson CA")
print("Unchanged code, TLS policy and public lab certificate")
PY
