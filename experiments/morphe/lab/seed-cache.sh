#!/bin/bash
# Seed the minimal Android external cache from the CDN mirror (pilot layout).
# Run AFTER one empty first launch: Utils.CleanCacheSourceByBigVersion wipes
# the cache while PlayerPrefs keyAppVersion is unset, and the uid changes on
# reinstall. Env: ADB, MIRROR, PKG, UID_GID (auto from the files dir).
set -e
ADB=${ADB:-adb}
MIRROR=${MIRROR:-"/data/pwmobile/Версия 1.799.0 Perfect World Mobile (Global - Google Play)/Ресурсы CDN ASTC"}
PKG=${PKG:-local.pwrd.pwm}
D=/storage/emulated/0/Android/data/$PKG/files
$ADB shell am force-stop "$PKG"
$ADB push -Z "$MIRROR/SubResPackage/ResData" "$D/SubResPackage/ResData"
$ADB push "$MIRROR/SubResPackage/Map/Zc_jianxiancheng.poles" "$D/SubResPackage/Map/"
$ADB shell "mkdir -p $D/PufResPackage/ResData/sub_ResData/common $D/VersionData"
for f in puf_deps_equip puf_deps_fashion puf_depstexture; do
  $ADB push "$MIRROR/PufResPackage/ResData/sub_ResData/common/$f.data" \
    "$D/PufResPackage/ResData/sub_ResData/common/"
done
$ADB push "$MIRROR/SubResPackage/SubUpdate.info" "$D/VersionData/SubUpdate.info"
$ADB push "$MIRROR/PufResPackage/PufUpdate.info" "$D/VersionData/PufUpdate.info"
EN_IDX=${WORK:-/data/pwmobile/work}/update-en.info
python3 - "$MIRROR/UpdateResPackage/Update.info" "$EN_IDX" <<'EOF'
import json, sys
idx = json.load(open(sys.argv[1]))
en = {k: v for k, v in idx.items() if k.startswith(('ResData/EN/', 'ResData/IFix/'))}
json.dump(en, open(sys.argv[2], 'w'))
EOF
$ADB push "$EN_IDX" "$D/VersionData/Update.info"
$ADB shell "printf 3715 > $D/VersionData/ResVersion.txt; printf -- -1 > $D/VersionData/SubResVersion.txt; printf -- -1 > $D/VersionData/PufResVersion.txt"
UG=${UID_GID:-$($ADB shell "ls -ldn $D" | awk '{print $3":"$4}')}
$ADB shell "su 0 chown -R $UG $D/SubResPackage $D/PufResPackage $D/VersionData"
echo "cache seeded, owner $UG"
