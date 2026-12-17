#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "Usage: bash issue.sh NEW_PRIVATE_DIRECTORY" >&2
    exit 2
fi
umask 077
repo=$(realpath "$(dirname "$0")/../../..")
dest=$(realpath -m -- "$1")
if [[ "$dest" == "$repo" || "$dest" == "$repo/"* ]]; then
    echo "Choose a directory outside the repository" >&2
    exit 2
fi
mkdir -- "$dest"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -noenc \
    -days 1 -subj '/CN=Disposable Lesson CA' -keyout ca.key -out ca.pem \
    -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' -addext 'keyUsage=critical,keyCertSign,cRLSign'
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -noenc \
    -subj '/CN=127.0.0.1' -keyout server.key -out server.csr
printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
    'extendedKeyUsage=serverAuth' 'subjectAltName=IP:127.0.0.1' > extensions
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -days 1 -extfile extensions -out leaf.pem
openssl verify -purpose sslserver -verify_ip 127.0.0.1 -CAfile ca.pem leaf.pem
if openssl verify -purpose sslserver -verify_ip 127.0.0.2 -CAfile ca.pem leaf.pem >/dev/null 2>&1; then
    echo "Unexpected second IP" >&2
    exit 1
fi
cat leaf.pem ca.pem > "$dest/server.pem"
cp ca.pem server.key "$dest/"
