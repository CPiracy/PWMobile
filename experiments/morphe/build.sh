#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 && $# != 2 ]]; then
    echo "Usage: bash build.sh NEW_OUTPUT_DIR [GLOBAL_APK]" >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
api=$ANDROID_HOME/platforms/android-37.0/android.jar
desktop=$(realpath "${MORPHE_DESKTOP:?Set MORPHE_DESKTOP to desktop.jar}")
echo "7d6a28a58bd772f80646f6c4aa3bf5fae7836ded0702705750a5bd5d6144b583  $desktop" | sha256sum -c -
if [[ $# == 2 ]]; then
    echo "aff0d52a2b4185064058c14da4d330ff7fe9034e1fa919b012f186444b95283a  $2" | sha256sum -c -
fi
mkdir -- "$1"
out=$(cd "$1" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git clone --quiet --no-local "${MORPHE_TEMPLATE:-https://github.com/MorpheApp/morphe-patches-template.git}" "$work/lab"
(
    cd "$work/lab"
    git switch --quiet --detach 14c57f5ed8013ca20bc8e39b0b5fd558a859331e
    patches=patches/src/main/kotlin/app/template/patches
    mv "$patches/example" "$work/example"
    mkdir "$patches/lab"
    cp "$src/LabIdentity.kt" "$src/OpenDialogs.kt" "${AUTH_PATCH:-$src/auth/PwmAuthPatch.kt}" "$patches/lab/"
    # Optional extra patch sources (space-separated paths), e.g. isolation patches.
    if [[ -n ${EXTRA_PATCHES:-} ]]; then
        # shellcheck disable=SC2086
        cp $EXTRA_PATCHES "$patches/lab/"
    fi
    if [[ -n ${GRADLE_BIN:-} ]]; then
        "$GRADLE_BIN" --offline clean buildAndroid --no-build-cache
    else
        bash gradlew clean buildAndroid --no-build-cache
    fi
    cp patches/build/libs/patches-1.0.0.mpp "$out/identity.mpp"
)

mkdir "$work/classes" "$work/gen"
"$tools/aapt2" compile --dir "$src/dialog/res" -o "$work/res.zip"
"$tools/aapt2" link -I "$api" --manifest "$src/dialog/AndroidManifest.xml" --java "$work/gen" \
    --version-name 1.0 --version-code 1 -o "$work/dialog.apk" "$work/res.zip"
javac --release 17 -encoding UTF-8 -classpath "$api" -d "$work/classes" \
    "$work/gen/lab/pwm/dialog/R.java" "$src"/dialog/*.java
"$tools/d8" --min-api 26 --lib "$api" --output "$work" "$work/classes/lab/pwm/dialog/"*.class
jar uf "$work/dialog.apk" -C "$work" classes.dex
LAB_PASSWORD=$(openssl rand -hex 18)
export LAB_PASSWORD
keytool -genkeypair -keystore "$work/test.p12" -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=OfflineLab -validity 1

apply_patches() {
    local name=$1 source=$2 target=$3
    local apk=$out/$name.apk
    source=$(realpath "$source")
    (
        cd "$work"
        java -jar "$desktop" patch --unsigned -p "$out/identity.mpp" -o "$name-patched.apk" "$source"
    ) >"$out/$name.log" 2>&1
    grep -F 'Applied: Lab identity' "$out/$name.log"
    if [[ $name == dialog ]]; then
        grep -F 'Applied: Open offline dialogs' "$out/$name.log"
    elif grep -F 'Applied: Open offline dialogs' "$out/$name.log"; then
        exit 1
    fi
    "$tools/zipalign" -P 16 4 "$work/$name-patched.apk" "$work/$name-aligned.apk"
    "$tools/apksigner" sign --ks "$work/test.p12" --ks-pass env:LAB_PASSWORD --out "$apk" "$work/$name-aligned.apk"
    "$tools/apksigner" verify "$apk"
    "$tools/zipalign" -c -P 16 4 "$apk"
    python3 "$src/check.py" "$tools/aapt2" "$source" "$apk" "$target"
}

"$tools/zipalign" -P 16 4 "$work/dialog.apk" "$work/baseline.apk"
"$tools/apksigner" sign --ks "$work/test.p12" --ks-pass env:LAB_PASSWORD --out "$out/baseline.apk" "$work/baseline.apk"
"$tools/apksigner" verify "$out/baseline.apk"
apply_patches dialog "$work/dialog.apk" lab.pwm.practice

"$tools/aapt2" link -I "$api" --manifest "$src/dialog/AndroidManifest.xml" \
    --version-name 1.1 --version-code 2 -o "$work/newer.apk" "$work/res.zip"
jar uf "$work/newer.apk" -C "$work" classes.dex
(
    cd "$work"
    java -jar "$desktop" patch --unsigned -p "$out/identity.mpp" -o skipped.apk newer.apk
) >"$out/newer.log" 2>&1
grep -F 'Skipping "Lab identity": incompatible with lab.pwm.dialog 1.1' "$out/newer.log"
grep -F 'Skipping "Open offline dialogs": incompatible with lab.pwm.dialog 1.1' "$out/newer.log"
grep -F 'Applying 0 patches' "$out/newer.log"

if [[ $# == 2 ]]; then
    apply_patches global "$2" local.pwrd.pwm
fi
