#!/usr/bin/env python3
"""Read the inbound frame mask from the local Global AppGallery 1.799.0 (17990) APK."""

import argparse
import os
from pathlib import Path
import struct
from zipfile import BadZipFile, ZipFile


STRING_SLOT = 0x74DE288
ELF_SEGMENT = struct.Struct("<IIQQQQQQ")
METADATA = "assets/bin/Data/Managed/Metadata/global-metadata.dat"


def literal_token(elf):
    header = elf.read(64)
    if header[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", header, 18)[0] != 183:
        raise ValueError("Expected little-endian AArch64 ELF")
    offset = struct.unpack_from("<Q", header, 32)[0]
    stride, count = struct.unpack_from("<HH", header, 54)
    if stride != ELF_SEGMENT.size:
        raise ValueError("Unexpected ELF program header size")
    elf.seek(offset)
    for kind, _, file_offset, virtual, _, size, _, _ in ELF_SEGMENT.iter_unpack(elf.read(stride * count)):
        if kind == 1 and virtual <= STRING_SLOT <= virtual + size - 8:
            elf.seek(file_offset + STRING_SLOT - virtual)
            return struct.unpack("<Q", elf.read(8))[0]
    raise ValueError("Literal slot not found in the expected APK build")


def read_literal(metadata, token):
    magic, version, table, table_size, data, data_size = struct.unpack("<IIIIII", metadata.read(24))
    if magic != 0xFAB11BAF or version != 31 or token >> 29 != 5 or not token & 1:
        raise ValueError("Unexpected metadata version or string-literal token")
    index = (token & 0x1FFFFFFE) >> 1
    if index * 8 + 8 > table_size:
        raise ValueError("String-literal index is outside the metadata table")
    metadata.seek(table + index * 8)
    size, offset = struct.unpack("<II", metadata.read(8))
    if size != 32 or offset + size > data_size:
        raise ValueError("Unexpected inbound mask range")
    metadata.seek(data + offset)
    mask = metadata.read(size)
    if len(mask) != size or not mask.isascii():
        raise ValueError("Expected a 32-byte ASCII mask")
    return mask


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="original Global AppGallery 1.799.0 APK")
    parser.add_argument("--output", type=Path, required=True, help="new mask file outside the repository")
    args = parser.parse_args()
    try:
        with ZipFile(args.apk) as apk, apk.open("lib/arm64-v8a/libil2cpp.so") as elf, apk.open(METADATA) as metadata:
            mask = read_literal(metadata, literal_token(elf))
        with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(mask)
    except (OSError, ValueError, BadZipFile, KeyError, struct.error) as error:
        parser.exit(1, f"Unable to read the inbound mask: {error}\n")
    print(f"Verified a {len(mask)}-byte inbound mask")


if __name__ == "__main__":
    main()
