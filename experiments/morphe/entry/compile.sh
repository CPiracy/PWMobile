#!/usr/bin/env bash
set -euo pipefail
src=$(realpath "$(dirname "$0")/..")
tools="$ANDROID_HOME/build-tools/36.0.0"
sdk="$ANDROID_HOME/platforms/android-37.0/android.jar"
mkdir -p entry/classes
bash "$src/messages/build.sh" entry/messages
messages=entry/messages/lesson-messages.jar
runtime=entry/messages/protobuf-javalite-3.25.5.jar
python3 - "$src" > entry/Words.java <<'PY'
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

def words(locale):
    result = {}
    for folder in ("dialog", "api"):
        path = Path(sys.argv[1]) / folder / "res" / locale / "strings.xml"
        for node in ET.parse(path).findall("string"):
            result[node.attrib["name"]] = node.text
    return result

en, ru = words("values"), words("values-ru")
en.pop("role_entry")
assert en.keys() == ru.keys()
print("package lab.pwm.dialog; final class Words {")
print('private static final boolean ru = java.util.Locale.getDefault().getLanguage().equals("ru");')
for name in en:
    print(f"static final String {name} = ru ? {json.dumps(ru[name])} : {json.dumps(en[name])};")
print("}")
PY
ui=("$src/entry/Start.java" "$src/entry/Forms.java")
mkdir -p entry/stubs
if [[ ${2:-} == --unity ]]; then
    ui=("$src/unity/Start.java" "$src/unity/World.java")
    export UV_PROJECT_ENVIRONMENT="$PWD/scene-venv"
    uv sync --offline --project "$src/../../prototype" --locked --no-install-project --quiet
    scene="$src/unity/lesson_scene.py"
    case ${PWM_UNITY_UI:-classic} in
        classic) ;;
        centered|preview)
            scene="$src/centered/scene.py"
            ui+=("$src/centered/Rules.java" "$src/centered/Inputs.java" entry/InputGeometry.java)
            export PYTHONPATH="$src/unity${PYTHONPATH:+:$PYTHONPATH}"
            if [[ $PWM_UNITY_UI == centered ]]; then
                ui[1]="$src/centered/World.java"
            else
                ui[1]="$src/centered/preview/World.java"
                ui+=("$src/navigation/Flow.java")
            fi
            ;;
        *) echo "Expected PWM_UNITY_UI=classic, centered or preview" >&2; exit 2 ;;
    esac
    "$UV_PROJECT_ENVIRONMENT/bin/python" -B "$scene" unsigned.apk entry/level0
    if [[ -f entry/InputGeometry.java ]]; then
        javac --release 17 -d entry/checks "$src/centered/"{Rules,RulesTest}.java
        java -ea -cp entry/checks lab.pwm.dialog.RulesTest
    fi
    printf '%s\n' 'package com.wanmei.pwim; public class UnityPlayerActivity extends android.app.Activity { protected com.unity3d.player.UnityPlayer mUnityPlayer; }' > entry/UnityPlayerActivity.java
    printf '%s\n' 'package com.unity3d.player; public class UnityPlayer { public native void pause(); public native void resume(); public static native void UnitySendMessage(String target, String method, String argument); }' > entry/UnityPlayer.java
    javac --release 17 -classpath "$sdk" -d entry/stubs entry/UnityPlayerActivity.java entry/UnityPlayer.java
fi
javac --release 17 -encoding UTF-8 -classpath "entry/stubs:$sdk:$messages:$runtime" -d entry/classes \
    "${ui[@]}" "$src/api/LessonApi.java" "$src/api/Renewal.java" \
    "$src/api/LessonGame.java" "$src/trust/PeerTrust.java" entry/Words.java
"$tools/d8" --lib "$sdk" --classpath entry/stubs --min-api 34 --output entry entry/classes/lab/pwm/{dialog,trust}/*.class "$messages" "$runtime"
openssl x509 -in "$1" -out entry/ca.pem
