#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 && ( $# != 2 || ${2:-} != --policy ) ]]; then
    echo "Usage: bash trust/build.sh NEW_OUTPUT_DIR [--policy]" >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
api=$ANDROID_HOME/platforms/android-37.0/android.jar
mkdir -- "$1"
out=$(cd "$1" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir assets classes gen
for id in a b c; do
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -noenc \
        -subj "/CN=Offline Test $id" -days 2 -keyout "$id.key" -out "$id.pem" \
        -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
    cp "$id.pem" assets/
    printf 'Root %s ' "$id"
    openssl x509 -in "$id.pem" -noout -fingerprint -sha256
done

issue() {
    local id=$1 issuer=$2
    shift 2
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -noenc \
        -subj "/CN=Offline $id" -keyout "$id.key" -out "$id.csr"
    openssl x509 -req -in "$id.csr" -CA "$issuer.pem" -CAkey "$issuer.key" \
        -out "$id.pem" -days 1 -extfile extensions "$@"
}

bundle() {
    local file=$1 leaf=$2
    shift 2
    openssl pkcs12 -export -in "$leaf.pem" -inkey "$leaf.key" -name local \
        -out "assets/$file.p12" -passout pass:localtest "$@"
}

printf '%s\n' 'basicConstraints=critical,CA:TRUE,pathlen:0' 'keyUsage=critical,keyCertSign,cRLSign' > extensions
issue intermediate a
cat intermediate.pem a.pem > chain.pem
printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
    'extendedKeyUsage=serverAuth' 'subjectAltName=IP:127.0.0.1' > extensions
issue first a
issue renewed a
issue second b
issue systemTest c
issue systemRenewed c
issue nested intermediate
issue expired a -not_before 20200101000000Z -not_after 20200102000000Z
sed -i 's/127.0.0.1/127.0.0.2/' extensions
issue mismatch a
for leaf in first renewed expired mismatch; do
    bundle "$leaf" "$leaf" -certfile a.pem
done
bundle second second -certfile b.pem
bundle systemTest systemTest -certfile c.pem
bundle systemRenewed systemRenewed -certfile c.pem
bundle missingRoot first
bundle fullChain nested -certfile chain.pem
bundle intermediateOnly nested -certfile intermediate.pem
bundle missingIntermediate nested

"$tools/aapt2" compile --dir "$src/../dialog/res" -o res.zip
manifest="$src/AndroidManifest.xml"
resources=(res.zip)
if [[ ${2:-} == --policy ]]; then
    issue systemMismatch c
    bundle systemMismatch systemMismatch -certfile c.pem
    mkdir -p res/raw res/xml
    mv assets/c.pem res/raw/lesson_ca.pem
    cp "$src/policy.xml" res/xml/
    "$tools/aapt2" compile --dir res -o policy.zip
    resources+=(policy.zip)
    sed -e 's/<application /<application android:networkSecurityConfig="@xml\/policy" /' \
        -e 's/dialog.LiveExercise/dialog.PolicyExercise/' -e '/\.\(Public\)\?TrustTest"/d' \
        "$manifest" > AndroidManifest.xml
    manifest=AndroidManifest.xml
fi
"$tools/aapt2" link -I "$api" --manifest "$manifest" -A assets --java gen \
    --custom-package lab.pwm.dialog -o unsigned.apk "${resources[@]}"
javac --release 17 -encoding UTF-8 -classpath "$api" -d classes "$src"/*.java "$src/../dialog/Lab.java" gen/lab/pwm/dialog/R.java
"$tools/d8" --min-api 34 --lib "$api" --output . classes/lab/pwm/trust/*.class classes/lab/pwm/dialog/*.class
jar uf unsigned.apk classes.dex
"$tools/zipalign" -P 16 4 unsigned.apk aligned.apk
LAB_PASSWORD=$(openssl rand -hex 18)
export LAB_PASSWORD
keytool -genkeypair -keystore test.p12 -storepass:env LAB_PASSWORD -keyalg RSA \
    -alias lab -dname CN=OfflineTLS -validity 1
"$tools/apksigner" sign --ks test.p12 --ks-pass env:LAB_PASSWORD --out "$out/trust.apk" aligned.apk
"$tools/apksigner" verify "$out/trust.apk"
