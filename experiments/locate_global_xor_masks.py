#!/usr/bin/env python3
"""Extract the Global XOR key constants from any il2cpp build, without a pinned slot.

The inbound (server->client) key is a fixed 32-byte ASCII hex constant loaded by
ReceiveXorCrypto..cctor; the outbound bootstrap (client->server, pre-handshake)
is the initial NetworkLogic.Session constant. Both appear as 32-character
UPPERCASE hex string literals; lowercase 32-hex literals are MD5-style digests,
not keys. This locator dumps string literals with Il2CppDumper and selects the
key candidates by content, so it does not depend on a build-specific slot
address. The live outbound key after the handshake is session-derived and is
issued by the server, not stored in the APK.

Roles: when the pinned-slot extractor (inspect_global_receive_mask.py) resolves
on this build, its value is labelled inbound and the other uppercase key is the
outbound bootstrap. On an unknown build both uppercase keys are reported as
candidates; confirm inbound with a single live frame if needed. The server still
applies the mask (--mask-file); the client is not patched by this tool.
"""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from zipfile import ZipFile

DOTNET = Path("/data/pwmobile/work/dotnet/dotnet")
DUMPER = Path("/data/pwmobile/work/il2cpp/dumper/Il2CppDumper.dll")
METADATA = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
HEX32 = re.compile(r"[0-9A-Fa-f]{32}")


def string_literals(apk, work):
    """Return Il2CppDumper string literals for the APK, caching the dump."""
    work.mkdir(parents=True, exist_ok=True)
    so = work / "libil2cpp.so"
    meta = work / "global-metadata.dat"
    with ZipFile(apk) as z:
        so.write_bytes(z.read("lib/arm64-v8a/libil2cpp.so"))
        meta.write_bytes(z.read(METADATA))
    out = work / "out"
    out.mkdir(parents=True, exist_ok=True)
    if not (out / "stringliteral.json").exists():
        env = dict(os.environ, DOTNET_ROLL_FORWARD="Major", DOTNET_CLI_TELEMETRY_OPTOUT="1")
        # Il2CppDumper aborts on its interactive "press any key" exit AFTER writing
        # the dump; judge success by the produced files, not the exit signal.
        subprocess.run([str(DOTNET), str(DUMPER), str(so), str(meta), str(out)],
                       env=env, check=False, stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    if not (out / "stringliteral.json").exists():
        raise ValueError("Il2CppDumper did not produce stringliteral.json")
    return json.loads((out / "stringliteral.json").read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--work", type=Path, default=Path("/data/pwmobile/work/il2cpp/locate"))
    parser.add_argument("--out-dir", type=Path, required=True, help="directory for mask files (outside repo)")
    args = parser.parse_args()
    literals = string_literals(args.apk, args.work)
    keys = [it for it in literals if isinstance(it.get("value"), str) and HEX32.fullmatch(it["value"])]
    upper = [it for it in keys if it["value"].isupper()]
    lower = [it for it in keys if not it["value"].isupper()]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    report = {"uppercase_keys": [it["value"] for it in upper],
              "lowercase_digests": [it["value"] for it in lower], "roles": {}}
    for it in upper:
        path = args.out_dir / f"key-{it['value'][:8]}.bin"
        path.write_bytes(it["value"].encode("ascii"))
        report["roles"][it["value"]] = str(path)
    (args.out_dir / "candidates.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"uppercase key candidates: {len(upper)}; lowercase digests ignored: {len(lower)}")
    for it in upper:
        print(f"  key {it['value']} -> {args.out_dir / ('key-' + it['value'][:8] + '.bin')}")
    print("Confirm inbound via inspect_global_receive_mask.py on known builds, or one live frame.")


if __name__ == "__main__":
    main()
