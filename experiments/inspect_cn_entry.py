#!/usr/bin/env python3
"""Locate methods and direct ARM64 branches in Perfect World Mobile CN 1.818.0."""

import argparse
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import re
import struct
import zipfile


MASK = 0x66666666
TYPE = struct.Struct("<16I8H2I")
METHOD = struct.Struct("<6I4H")
RELOCATION = struct.Struct("<QQq")
RELATIVE = 0x403
METADATA = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
LIBRARY = "lib/arm64-v8a/libil2cpp.so"


def method_names(data):
    chunks = []
    for offset, length in struct.iter_unpack("<II", data[8:8 + 21 * 8]):
        start, size = offset ^ MASK, length ^ MASK
        if not 0x100 <= start <= start + size <= len(data):
            raise ValueError("Invalid CN metadata section")
        chunks.append(memoryview(data)[start:start + size])
    strings = bytes(chunks[2])

    def name(index):
        index = index if index < len(strings) else index ^ MASK
        value = strings[index:strings.index(0, index)]
        mask_byte = MASK & 255
        if (index and strings[index - 1] == mask_byte) or any(byte < 32 for byte in value):
            end = strings.index(mask_byte, index)
            value = bytes(byte ^ mask_byte for byte in strings[index:end])
        return value.decode("utf-8", "replace")

    types = list(TYPE.iter_unpack(chunks[19]))
    images = [tuple(field ^ MASK for field in image)
              for image in struct.iter_unpack("<10I", chunks[20])]
    image, = [item for item in images if name(item[0]) == "Assembly-CSharp.dll"]
    owners = {index: name(types[index][0]) for index in range(image[2], image[2] + image[3])}
    methods = {}
    for index, owner, _, _, _, token, *_ in METHOD.iter_unpack(chunks[5]):
        owner = owner if owner < len(types) else owner ^ MASK
        if owner not in owners:
            continue
        token = token if token >> 24 == 6 else token ^ MASK
        rid = token & 0xFFFFFF
        if token >> 24 != 6 or not rid or rid in methods:
            raise ValueError(f"Invalid or duplicate method token {token:#x}")
        methods[rid] = f"{owners[owner]}.{name(index)}"
    if max(methods, default=0) != len(methods) or not methods:
        raise ValueError("Expected a contiguous nonempty method table")
    return methods


def elf_layout(data):
    header = struct.unpack_from("<16sHHIQQQIHHHHHH", data)
    if header[0][:6] != b"\x7fELF\x02\x01" or header[2] != 183:
        raise ValueError("Expected a little-endian ARM64 ELF")
    loads = []
    for slot in range(header[10]):
        kind, flags, offset, virtual, _, size, *_ = struct.unpack_from(
            "<IIQQQQQQ", data, header[5] + header[9] * slot,
        )
        if kind == 1:
            loads.append((offset, virtual, size, flags))
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, header[6] + header[11] * slot)
                for slot in range(header[12])]
    names = sections[header[13]][4]
    relocation, = [item for item in sections
                   if data[names + item[0]:data.index(0, names + item[0])] == b".rela.dyn"]
    return loads, memoryview(data)[relocation[4]:relocation[4] + relocation[5]]


def method_addresses(data, methods, loads, relocations):
    needle = struct.pack("<Q", len(methods))
    if data.count(needle) != 1:
        raise ValueError("Method count does not identify a unique ELF module")
    module_offset = data.index(needle) - 8
    module, = [virtual + module_offset - offset for offset, virtual, size, flags in loads
               if flags == 6 and offset <= module_offset < offset + size]
    table, = [value for where, kind, value in RELOCATION.iter_unpack(relocations)
              if where == module + 16 and kind == RELATIVE]
    symbols = defaultdict(list)
    for where, kind, target in RELOCATION.iter_unpack(relocations):
        distance = where - table
        if kind != RELATIVE or not 0 <= distance < 8 * len(methods):
            continue
        if distance % 8 or not any(virtual <= target < virtual + size and flags & 1
                                  for _, virtual, size, flags in loads):
            raise ValueError(f"Invalid method address in relocation {where:#x}")
        rid = distance // 8 + 1
        symbols[target].append((rid, methods[rid]))
    print(f"Assembly-CSharp: {len(methods)} method RID; module {module:#x}; pointer table {table:#x}")
    return symbols


def direct_branches(data, executable_segments):
    for offset, virtual, size, _ in executable_segments:
        words = memoryview(data)[offset:offset + size - size % 4]
        for index, (word,) in enumerate(struct.iter_unpack("<I", words)):
            if word & 0x7C000000 != 0x14000000:
                continue
            displacement = word & 0x03FFFFFF
            if displacement & 0x02000000:
                displacement -= 0x04000000
            site = virtual + 4 * index
            yield site, site + 4 * displacement, "bl" if word >> 31 else "b"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("method_regex", type=re.compile)
    parser.add_argument("--incoming", action="store_true", help="list direct branches into matching methods")
    args = parser.parse_args()
    with zipfile.ZipFile(args.apk) as archive:
        methods = method_names(archive.read(METADATA))
        data = archive.read(LIBRARY)
    loads, relocations = elf_layout(data)
    symbols = method_addresses(data, methods, loads, relocations)
    matches = {address: [f"{name} [RID {rid}]" for rid, name in entries if args.method_regex.search(name)]
               for address, entries in symbols.items()}
    matches = {address: names for address, names in matches.items() if names}
    if not args.incoming:
        for address, names in sorted(matches.items()):
            print(f"{address:#x} {' / '.join(names)}")
        return

    addresses = sorted(symbols)
    executable_segments = [segment for segment in loads if segment[3] & 1]
    for site, target, mnemonic in direct_branches(data, executable_segments):
        if target not in matches:
            continue
        index = bisect_right(addresses, site) - 1
        caller = "unknown"
        if index >= 0:
            address = addresses[index]
            names = " / ".join(name for _, name in symbols[address])
            caller = f"{names} ({address:#x})"
        print(f"@{site:#x} {mnemonic} {target:#x} {' / '.join(matches[target])} <- {caller}")


if __name__ == "__main__":
    main()
