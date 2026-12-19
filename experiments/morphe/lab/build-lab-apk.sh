#!/bin/bash
# Build the lab APK: Morphe patch + classes9.dex + embedded OBB assets.
# Env: PWM_ROOT, WORK, MPP, NAME, KS, MIRROR, OBB, INSTALL (1 to install+launch).
set -e
ROOT=${PWM_ROOT:-/data/pwmobile}
WORK=${WORK:-$ROOT/work/morphe-r12}
MPP=${MPP:-$ROOT/work/mpp-rebuild5}
NAME=${NAME:-final18}
KS=${KS:-$ROOT/work/morphe-global/r7.p12}
MIRROR=${MIRROR:-"$ROOT/Версия 1.799.0 Perfect World Mobile (Global - Google Play)/Ресурсы CDN ASTC"}
OBB=${OBB:-$ROOT/work/xapk/Android/obb/com.pwrd.pwm}
SRC=${SRC:-$ROOT/work/xapk/global.apk}
export ANDROID_HOME=${ANDROID_HOME:-$ROOT/android-sdk}
BT=$ANDROID_HOME/build-tools/36.0.0
API=$ANDROID_HOME/platforms/android-37.0/android.jar
ADB=$ANDROID_HOME/platform-tools/adb
HERE=$(cd "$(dirname "$0")/.." && pwd)

mkdir -p "$WORK"
if [[ ! -f $WORK/patched.apk || ${REPATCH:-0} = 1 ]]; then
  java -jar "${MORPHE_DESKTOP:-$ROOT/tools/morphe-desktop-2.7.0-all.jar}" patch --unsigned \
    -p "$MPP/identity.mpp" -o "$WORK/patched.apk" "$SRC"
fi

# classes9.dex: auth module against compile-time stubs (real classes win at runtime).
# VARIANT=listener adds the stock-callback delivery (auth-listener/).
STUBS=$WORK/stubs
rm -rf "$STUBS" && mkdir -p "$STUBS/out"
EXTRA=()
if [[ ${VARIANT:-direct} = listener ]]; then
  EXTRA=("$HERE/auth-listener/stubs/"*.java "$HERE/auth-listener/"*.java)
fi
javac --release 17 -encoding UTF-8 -classpath "$API" -d "$STUBS/out" \
  "$HERE/trust/PeerTrust.java" "$HERE/trust/ServerTrust.java" "$HERE/auth/stubs/"*.java "$HERE/auth/"*.java "${EXTRA[@]}"
# Keep package directories: flat copying would collide same-named classes
# from different packages and break D8 nest-host resolution.
mapfile -t CLASSES < <(find "$STUBS/out" -name '*.class')
$BT/d8 --min-api 26 --lib "$API" --output "$STUBS" "${CLASSES[@]}"

python3 - "$WORK" "$NAME" "$STUBS/classes.dex" "$OBB" "$MIRROR" <<'EOF'
import sys, zipfile, os
work, name, dex, obb, mirror = sys.argv[1:6]
# This Python emits needless ZIP64 extras past 2 GiB offsets; every value
# here fits 32 bits and zipalign/Android reject ZIP64.
zipfile.ZIP64_LIMIT = (1 << 32) - 1
with open(dex, 'rb') as f: dex_data = f.read()
zi = zipfile.ZipFile(f'{work}/patched.apk')
zo = zipfile.ZipFile(f'{work}/{name}.apk', 'w', zipfile.ZIP_DEFLATED)
drop_guid = os.environ.get('DROP_OBB_GUID', '0') == '1'
seen = set()
for i in zi.infolist():
    if drop_guid and i.filename == 'assets/unity_obb_guid':
        continue
    zo.writestr(i, zi.read(i.filename)); seen.add(i.filename)
zo.writestr('classes9.dex', dex_data)
embed = os.environ.get('EMBED', '1')
if embed != '0':
    # EMBED=1 mirrors the AppGallery single-APK layout: base + patch assets
    # only; Sub/Puf content arrives from the CDN. EMBED=2 additionally
    # embeds main common bundles and depstexture for offline runs.
    patch = zipfile.ZipFile(f'{obb}/patch.252.com.pwrd.pwm.obb')
    for i in patch.infolist():
        if i.filename.startswith('assets/') and i.filename not in seen:
            zo.writestr(i, patch.read(i.filename)); seen.add(i.filename)
    patch.close()
    # EMBED=2: main common bundles + depstexture for offline runs.
    # EMBED=3: EMBED=1 + main scene/single bundles. Morphe strips
    # unity_obb_guid, so every lab APK runs embedded-mode; world entry
    # (GC_ENTER_SCENE) needs ResData/scene/single, which GP base and patch
    # OBB both lack. The AppGallery single-APK embeds scene .data the same
    # way. Only scene/single is embedded (0.31 GB); the rest of the main
    # OBB (common, scene/block) is covered by the CDN mirror, and the full
    # main-OBB variant would exceed the 4 GB APK install limit.
    if embed == '2':
        main = zipfile.ZipFile(f'{obb}/main.252.com.pwrd.pwm.obb')
        for i in main.infolist():
            if i.filename.startswith('assets/ResData/common/') and i.filename not in seen:
                zo.writestr(i, main.read(i.filename)); seen.add(i.filename)
        main.close()
        common = f'{mirror}/SubResPackage/ResData/sub_ResData/common/'
        for n in sorted(os.listdir(common)):
            if n.startswith('depstexture_') and 'assets/ResData/common/' + n not in seen:
                with open(common + n, 'rb') as f:
                    zo.writestr('assets/ResData/common/' + n, f.read())
    if embed == '3':
        main = zipfile.ZipFile(f'{obb}/main.252.com.pwrd.pwm.obb')
        for i in main.infolist():
            if i.filename.startswith('assets/ResData/scene/single/') and i.filename not in seen:
                zo.writestr(i, main.read(i.filename)); seen.add(i.filename)
        main.close()
zo.close(); zi.close()
print(f"APK: {os.path.getsize(f'{work}/{name}.apk')/1e9:.2f} GB")
EOF

$BT/zipalign -f 4 "$WORK/$NAME.apk" "$WORK/$NAME-aligned.apk"
$BT/apksigner sign --ks "$KS" --ks-pass pass:pwm123 --key-pass pass:pwm123 --ks-key-alias 1 \
  --out "$WORK/global-$NAME.apk" "$WORK/$NAME-aligned.apk"
echo "signed $WORK/global-$NAME.apk"
if [[ ${INSTALL:-0} = 1 ]]; then
  $ADB install -r "$WORK/global-$NAME.apk"
  for p in 19544 19545 19546 19547; do $ADB reverse tcp:$p tcp:$p; done
  $ADB shell am start -n local.pwrd.pwm/com.wanmei.pwim.UnityPlayerActivity
fi
