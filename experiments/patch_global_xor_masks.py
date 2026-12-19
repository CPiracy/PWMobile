#!/usr/bin/env python3
"""Patch Global XOR key constants in an APK's il2cpp metadata, by content match.

Rewrites the 32-byte ASCII key literals (inbound ReceiveXorCrypto key and/or the
outbound NetworkLogic.Session bootstrap) inside global-metadata.dat in place,
keeping their length so the string-literal table stays valid, and repacks the
APK. Locating by value makes this independent of build-specific slot addresses.
Setting a key to 32 zero bytes turns that direction's XOR into identity
(plaintext). This is a standalone capability: it is NOT wired into Morphe or the
lab build; the stock-client + server-side-mask path remains the default.
"""

import argparse
import shutil
import struct
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

METADATA = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
KEY_LEN = 32


def patch_metadata(meta, replacements):
    """Return metadata bytes with each old key literal replaced by new bytes."""
    magic, version, table, table_size, data, data_size = struct.unpack_from("<IIIIII", meta, 0)
    if magic != 0xFAB11BAF:
        raise ValueError("Unexpected global-metadata magic")
    out = bytearray(meta)
    for old, new in replacements:
        if len(old) != KEY_LEN or len(new) != KEY_LEN:
            raise ValueError("Keys and replacements must be 32 bytes")
        region = bytes(out[data:data + data_size])
        count = region.count(old)
        if count != 1:
            raise ValueError(f"Key {old!r} occurs {count} times in literal data; expected 1")
        start = data + region.index(old)
        out[start:start + KEY_LEN] = new
    return bytes(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--output-apk", type=Path, required=True)
    parser.add_argument("--old", action="append", required=True, help="32-char key value to replace (repeatable)")
    parser.add_argument("--new", help="32-char replacement value; default 32 zero bytes (identity)")
    parser.add_argument("--zero", action="store_true", help="replace with 32 zero bytes (identity/plaintext)")
    args = parser.parse_args()
    new = (args.new.encode("ascii") if args.new else b"\x00" * KEY_LEN)
    replacements = [(old.encode("ascii"), new) for old in args.old]
    with ZipFile(args.apk) as z:
        meta = z.read(METADATA)
        patched = patch_metadata(meta, replacements)
        names = z.namelist()
        infos = {i.filename: i for i in z.infolist()}
        with ZipFile(args.output_apk, "w") as out:
            for name in names:
                payload = patched if name == METADATA else z.read(name)
                info = infos[name]
                out.writestr(info, payload, compress_type=info.compress_type)
    print(f"Patched {len(replacements)} key(s) -> {args.output_apk}")


if __name__ == "__main__":
    main()
