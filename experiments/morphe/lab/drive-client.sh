#!/bin/bash
# Drive the lab client: wait for login delivery, START, cancel pre-create
# tips, wait for the local Sub download, Enter, then report scene events.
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
sleep 2
$ADB shell input tap 1128 842
sleep 10
python3 - "$ADB" <<'EOF'
import subprocess, sys, time
adb = sys.argv[1]
d = subprocess.run([adb, "exec-out", "screencap"], capture_output=True).stdout
w = int.from_bytes(d[0:4], "little")
white = 0
for y in range(420, 700, 10):
    for x in range(900, 1400, 25):
        p = 12 + (y * w + x) * 4
        if d[p] > 235 and d[p+1] > 235 and d[p+2] > 235:
            white += 1
if white > 30:
    subprocess.run([adb, "shell", "input", "tap", "988", "721"], check=True)
    print("tips cancelled")
else:
    print("no tips dialog")
EOF
sleep 60
$ADB shell input tap 2086 1015
sleep 40
grep -E "game_scene_assigned|game_scene_ack|game_reject" /data/pwmobile/work/serve.log | tail -2
$ADB logcat -d | grep -E "Load Scene Bundle Error|Fatal signal|GC_ENTER_SCENE" | tail -3
$ADB exec-out screencap -p > /data/pwmobile/work/lab-world-flow2.png
