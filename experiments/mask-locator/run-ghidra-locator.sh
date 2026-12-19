#!/bin/bash
# Mode B (name-based, heavy): Ghidra headless decompilation of the XOR-key ctors.
# Usage: run-ghidra-locator.sh <APK> <out-dir>
set -e
APK=$1; OUT=$2
ROOT=/data/pwmobile
GHIDRA=$ROOT/work/ghidra/ghidra_12.2_PUBLIC
WORK=$ROOT/work/il2cpp/locate
PRE=$ROOT/work/ghidra-pre
mkdir -p "$OUT" "$WORK" "$PRE" "$ROOT/work/ghidra-proj"
python3 - "$APK" "$WORK" <<'EOF'
import sys, zipfile
from pathlib import Path
apk, work = sys.argv[1], Path(sys.argv[2])
with zipfile.ZipFile(apk) as z:
    (work/"libil2cpp.so").write_bytes(z.read("lib/arm64-v8a/libil2cpp.so"))
    (work/"global-metadata.dat").write_bytes(z.read("assets/bin/Data/Managed/Metadata/global-metadata.dat"))
EOF
if [ ! -f "$WORK/out/script.json" ]; then
  mkdir -p "$WORK/out"
  DOTNET_ROLL_FORWARD=Major "$ROOT/work/dotnet/dotnet" "$ROOT/work/il2cpp/dumper/Il2CppDumper.dll" \
    "$WORK/libil2cpp.so" "$WORK/global-metadata.dat" "$WORK/out" >/dev/null 2>&1 || true
fi
# Il2CppDumper ghidra.py uses askFile (interactive); headless needs a fixed path.
sed -e 's/^import json/import json, os/' \
    -e 's|^f = askFile(.*|f = java.io.File(os.environ["IL2CPP_SCRIPT_JSON"])|' \
    "$ROOT/work/il2cpp/dumper/ghidra.py" > "$PRE/il2cpp_import.py"
export IL2CPP_SCRIPT_JSON="$WORK/out/script.json"
# Ghidra 12.2 requires JDK 25; prefer the locally installed Temurin 25.
if [ -x "$ROOT/work/jdk25/bin/java" ]; then export JAVA_HOME="$ROOT/work/jdk25"; fi
export JAVA_HOME="${JAVA_HOME:-$(java -XshowSettings:properties -version 2>&1 | awk -F'= ' '/java.home/{print $2}')}"
"$GHIDRA/support/analyzeHeadless" "$ROOT/work/ghidra-proj" pwm \
  -import "$WORK/libil2cpp.so" \
  -preScript il2cpp_import.py \
  -postScript ghidra_extract_masks.py \
  -scriptPath "$PRE;$ROOT/PWMobile/experiments/mask-locator" \
  -deleteProject > "$OUT/ghidra-masks.log" 2>&1 || true
echo "=== decompiled ctors:"
grep -A40 "==== " "$OUT/ghidra-masks.log" | head -80
