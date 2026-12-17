#!/usr/bin/env bash
set -euo pipefail

if [[ ! ${SERIAL:-} =~ ^emulator-[0-9]+$ ]]; then
    echo "Set SERIAL to the dedicated PwmPolicy278 emulator serial" >&2
    exit 2
fi
package=lab.pwm.trust
device() {
    "${ADB:-adb}" -s "$SERIAL" "$@" | tr -d '\r'
}

previous=
for phase in cancel enroll reject policy return confirm reopen; do
    [[ $(device emu avd name) == $'PwmPolicy278\nOK' ]]
    [[ $(device shell pm list packages -3) == "package:$package" ]]
    [[ $(device shell dumpsys connectivity) == *'Active default network: none'* ]]
    [[ -z $(device reverse --list) ]]
    for family in -4 -6; do
        routes=$(device shell ip "$family" route show table all)
        [[ -n $routes ]]
        if grep -E '\bdev ' <<< "$routes" | grep -Ev '\bdev (lo|dummy0)\b'; then
            echo "Unexpected route" >&2
            exit 1
        fi
    done
    device shell am force-stop "$package"
    [[ -z $(device shell pidof "$package") ]]
    result=$(device shell am instrument -w -e phase "$phase" "$package/lab.pwm.dialog.PolicyExercise")
    echo "$phase $result"
    grep -q '^INSTRUMENTATION_CODE: -1$' <<< "$result"
    grep -q '^INSTRUMENTATION_RESULT: result=PASS ' <<< "$result"
    pid=$(sed -n 's/^INSTRUMENTATION_RESULT: pid=\([0-9]*\)$/\1/p' <<< "$result")
    [[ -n $pid && $pid != "$previous" ]]
    previous=$pid
done
