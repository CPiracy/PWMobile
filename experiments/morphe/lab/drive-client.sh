#!/bin/bash
# Drive the lab client robustly: retry START until the click registers
# (NormalEnterGame), wait for the local Sub download, then Enter.
set -e
ADB=${ADB:-/data/pwmobile/android-sdk/platform-tools/adb}
$ADB shell am force-stop local.pwrd.pwm
$ADB logcat -c
$ADB shell am start -n local.pwrd.pwm/com.wanmei.pwim.UnityPlayerActivity
for i in $(seq 1 30); do
  $ADB logcat -d | grep -q gameGetServerListSuccess && break
  sleep 5
done
for i in $(seq 1 15); do
  $ADB logcat -d | grep -q "onLogin -> Unity" && break
  sleep 4
done
for i in $(seq 1 12); do
  $ADB shell input tap 1128 842
  sleep 6
  $ADB logcat -d | grep -qE "NormalEnterGame|jniCall:doLogin" && break
done
for i in $(seq 1 120); do
  $ADB logcat -d | grep -qE "RoleChooseWinOpen" && break
  sleep 5
done
sleep 5
$ADB exec-out screencap -p > /data/pwmobile/work/lab-roles-v3.png
$ADB shell input tap 2086 1015
sleep 40
grep -E "game_scene_assigned|game_scene_ack|game_reject" /data/pwmobile/work/serve.log | tail -2
$ADB logcat -d | grep -E "Load Scene Bundle Error|Fatal signal|GC_ENTER_SCENE" | tail -3
$ADB exec-out screencap -p > /data/pwmobile/work/lab-world-v3.png
