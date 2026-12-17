#!/usr/bin/env bash
set -euo pipefail
umask 077
if [[ $# != 3 && $# != 4 ]]; then
    echo "Usage: bash single.sh GLOBAL_XAPK MPP NEW_APK [LESSON_CA_PEM]" >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
desktop=$(realpath "${MORPHE_DESKTOP:?Set MORPHE_DESKTOP}")
archive=$(realpath "$1")
patch=$(realpath "$2")
output=$(realpath -m -s "$3")
[[ ! -e "$output" && ! -L "$output" ]] || { echo "Output already exists" >&2; exit 1; }
ca=""
if [[ $# == 4 ]]; then ca=$(realpath "$4"); fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
echo "7d6a28a58bd772f80646f6c4aa3bf5fae7836ded0702705750a5bd5d6144b583  $desktop" | sha256sum -c -
unzip -p "$archive" com.pwrd.pwm.apk > global.apk
unzip -p "$archive" Android/obb/com.pwrd.pwm/patch.252.com.pwrd.pwm.obb > patch.obb
sha256sum -c - <<'HASHES'
aff0d52a2b4185064058c14da4d330ff7fe9034e1fa919b012f186444b95283a  global.apk
00397495a68e94a9391c24dcaba49b3043d8ee743da8819595a93cc8725aa26f  patch.obb
HASHES
java -jar "$desktop" patch --unsigned -p "$patch" -o unsigned.apk global.apk > patch.log 2>&1 || {
    tail -20 patch.log >&2
    exit 1
}
args=()
expected=1
if [[ -n "$ca" ]]; then
    if grep -F 'Applied: Unity HTTPS lesson' patch.log; then
        bash "$src/entry/compile.sh" "$ca" --unity
    else
        grep -F 'Applied: Local HTTPS lesson' patch.log
        bash "$src/entry/compile.sh" "$ca"
    fi
    args=(--entry entry)
    expected=2
fi
test "$(grep -c 'Applied:' patch.log)" -eq "$expected"
grep -F 'Applied: Lab identity' patch.log
python3 -B "$src/assemble.py" unsigned.apk patch.obb merged.apk "${args[@]}"
"$tools/zipalign" -P 16 4 merged.apk aligned.apk
export LAB_PASSWORD
LAB_PASSWORD=$(openssl rand -hex 18)
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=OfflineLab -validity 3650
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out local.apk aligned.apk
unset LAB_PASSWORD
"$tools/apksigner" verify --verbose local.apk > verify.log 2>&1 || { tail -20 verify.log >&2; exit 1; }
head -4 verify.log
"$tools/zipalign" -c -P 16 4 local.apk
python3 -B "$src/check.py" "$tools/aapt2" global.apk local.apk local.pwrd.pwm patch.obb "${args[@]}"
python3 - "$output" <<'PY'
import shutil
import sys
with open("local.apk", "rb") as source, open(sys.argv[1], "xb") as target:
    shutil.copyfileobj(source, target, 1024 * 1024)
PY
sha256sum "$output"
