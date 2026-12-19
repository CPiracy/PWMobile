#!/usr/bin/env python3
"""Extract Global XOR key constants from an APK using pure Python metadata parsing.

This is the external-tool-free alternative to the Il2CppDumper-based content locator.
It reads `global-metadata.dat` directly from the APK, iterates the string-literal
table, selects 32-character uppercase hexadecimal candidates, and writes one binary
file per key to the requested output directory.

The same role heuristic as the original content locator is used:
- 32-byte ASCII uppercase hex literals are XOR key candidates.
- 32-byte ASCII lowercase hex literals are treated as MD5-style digests and ignored.
- If exactly one uppercase key is known to be inbound on the build under test, label it;
  otherwise report both keys as candidates and let the operator confirm roles.

Usage:
    uv run python experiments/locate_global_xor_masks_pure.py --apk <APK> --out-dir <DIR>
"""

import argparse
import json
import re
import struct
from pathlib import Path
from zipfile import ZipFile

METADATA_PATH = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
KEY_LEN = 32
HEX32 = re.compile(r"[0-9A-Fa-f]{32}")


def read_metadata(apk: Path) -> bytes:
    """Read the il2cpp metadata payload from an APK file."""
    with ZipFile(apk) as z:
        return z.read(METADATA_PATH)


def iter_string_literals(metadata: bytes):
    """Yield decoded string literal values from an il2cpp metadata file.

    Args:
        metadata: Raw bytes of `global-metadata.dat`.

    Yields:
        bytes: Each non-empty string literal payload in the metadata data section.

    Raises:
        ValueError: If the metadata header is malformed or a literal range is invalid.
    """
    magic, version, table_offset, table_size, data_offset, data_size = struct.unpack_from(
        "<IIIIII", metadata, 0
    )
    if magic != 0xFAB11BAF:
        raise ValueError("Unexpected global-metadata magic")

    table_end = min(table_offset + table_size, len(metadata))
    candidate_start = None
    for off in range(table_offset, table_end - 8, 4):
        size, offset = struct.unpack_from("<II", metadata, off)
        if size == 0 and offset == 0:
            continue
        if not (0 < offset < data_size and 0 < size <= data_size - offset):
            continue
        candidate_start = off
        break
    if candidate_start is None:
        raise ValueError("Could not locate a plausible string literal table")

    idx = candidate_start
    while idx + 8 <= table_end:
        size, offset = struct.unpack_from("<II", metadata, idx)
        if size == 0 and offset == 0:
            break
        if not (0 < offset < data_size and 0 < size <= data_size - offset):
            # We may have drifted past the string literal table into another table.
            # Stop at the first invalid pair rather than scanning the whole file.
            break
        yield metadata[data_offset + offset : data_offset + offset + size]
        idx += 8


def extract_keys(literals):
    """Return uppercase and lowercase 32-hex candidates from string literals."""
    upper, lower = [], []
    seen = set()
    for raw in literals:
        if len(raw) != KEY_LEN:
            continue
        if not all(0x20 <= b < 0x7F for b in raw):
            continue
        try:
            value = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if not HEX32.fullmatch(value):
            continue
        if value in seen:
            continue
        seen.add(value)
        (upper if value.isupper() else lower).append(value)
    return upper, lower


def main() -> None:
    """Extract XOR key candidates from an APK and write them to disk."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="APK to scan")
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory for mask files")
    args = parser.parse_args()

    metadata = read_metadata(args.apk)
    upper, lower = extract_keys(iter_string_literals(metadata))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    roles = {}
    for value in upper:
        path = args.out_dir / f"key-{value[:8]}.bin"
        path.write_bytes(value.encode("ascii"))
        roles[value] = str(path)

    report = {
        "method": "pure-python metadata string-literal table scan",
        "uppercase_keys": upper,
        "lowercase_digests": lower,
        "roles": roles,
    }
    (args.out_dir / "candidates.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"uppercase key candidates: {len(upper)}; lowercase digests ignored: {len(lower)}")
    for value in upper:
        print(f"  key {value} -> {args.out_dir / ('key-' + value[:8] + '.bin')}")
    print("Confirm inbound via inspect_global_receive_mask.py on known builds, or one live frame.")


if __name__ == "__main__":
    main()
