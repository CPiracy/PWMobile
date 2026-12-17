#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "Usage: PWM_PROTOBUF_DIR=DEPS bash messages/build.sh NEW_OUTPUT_DIR" >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
deps=$(cd "${PWM_PROTOBUF_DIR:?Set PWM_PROTOBUF_DIR to the local Maven artifacts}" && pwd)
compiler=protoc-3.25.5-linux-x86_64.exe
runtime=protobuf-javalite-3.25.5.jar
(
    cd "$deps"
    sha256sum --check <<EOF
d69b0a9ac8264bb3d464ae22742430943aa0a6cdf3734180af5a607c0bf8adaa  $compiler
79a3ff51ac2a8b1be7fffa228483d64974f17f3effffd966b054d87179e45634  $runtime
EOF
)
mkdir "$1"
out=$(cd "$1" && pwd)
cd "$out"
mkdir generated classes
cp "$deps/$runtime" .
project=$(realpath "$src/../../../prototype")
export PYTHONPATH="$project/src:$src/../api"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export UV_PROJECT_ENVIRONMENT="$work/venv"
uv sync --offline --project "$project" --locked --no-dev --no-install-project --quiet
python=("$work/venv/bin/python" -B)
"${python[@]}" "$src/generate.py" lesson.pb
"$deps/$compiler" --descriptor_set_in=lesson.pb --java_out=lite:generated lesson.proto
javac --release 17 -encoding UTF-8 -classpath "$runtime" -d classes \
    generated/lab/pwm/dialog/LessonWire.java "$src/LessonMessages.java"
jar --create --file lesson-messages.jar -C classes .
"${python[@]}" "$src/check.py" "$out/lesson-messages.jar:$out/$runtime"
