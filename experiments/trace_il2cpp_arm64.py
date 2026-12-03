#!/usr/bin/env python3
"""Disassemble bounded ARM64 methods using RVAs from an Il2CppDumper symbol map."""

import argparse
from bisect import bisect_right
from pathlib import Path
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM


SYMBOL = re.compile(
    r"(?m)^[ \t]*// RVA: (0x[0-9A-Fa-f]+) Offset: (0x[0-9A-Fa-f]+)[^\n]*\n[ \t]*(\S[^\n]*)"
)


def load_symbols(path):
    symbols = {}
    for match in SYMBOL.finditer(path.read_text(encoding="utf-8-sig")):
        address, offset = (int(value, 16) for value in match.group(1, 2))
        declaration = match.group(3).split(" {", 1)[0].strip()
        symbols.setdefault(address, (offset, declaration))
    return symbols


def executable_segments(native):
    header = native.read(64)
    if len(header) != 64 or header[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", header, 18)[0] != 183:
        raise ValueError("An ARM64 little-endian ELF is required")
    entry_offset = struct.unpack_from("<Q", header, 32)[0]
    entry_size, entry_count = struct.unpack_from("<HH", header, 54)
    if entry_size != 56 or entry_count == 0:
        raise ValueError("Unexpected ELF program header")
    native.seek(entry_offset)
    segments = []
    for _ in range(entry_count):
        kind, flags, offset, virtual, _, size, _, _ = struct.unpack("<IIQQQQQQ", native.read(entry_size))
        if kind == 1 and flags & 1:
            segments.append((virtual, offset, size))
    return segments


def report(library, dump, targets):
    symbols = load_symbols(dump)
    addresses = sorted(symbols)
    engine = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    with library.open("rb") as native:
        segments = executable_segments(native)
        for start in targets:
            if start not in symbols:
                raise ValueError(f"{start:#x}: RVA absent from dump")
            offset, name = symbols[start]
            segment = next((entry for entry in segments if entry[0] <= start < entry[0] + entry[2]), None)
            if segment is None:
                raise ValueError(f"{start:#x}: RVA absent from executable ELF segments")
            virtual, base, size = segment
            if offset != base + (start - virtual):
                raise ValueError(f"{start:#x}: dump and ELF offsets disagree")
            index = bisect_right(addresses, start)
            if index == len(addresses):
                raise ValueError(f"{start:#x}: no next symbol to bound the disassembly")
            end = min(addresses[index], virtual + size)
            native.seek(offset)
            print(f"\n{start:#x}..{end:#x} (file {offset:#x}) {name}")
            for instruction in engine.disasm(native.read(end - start), start):
                operand = instruction.op_str
                callee = symbols.get(int(operand[1:], 16)) if operand.startswith("#0x") else None
                label = callee[1] if callee else ""
                print(f"{instruction.address:08x} {instruction.mnemonic:<9} {operand:<36} {label}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("dump", type=Path)
    parser.add_argument("rvas", nargs="+", type=lambda value: int(value, 0))
    arguments = parser.parse_args()
    try:
        report(arguments.library, arguments.dump, arguments.rvas)
    except (OSError, ValueError, struct.error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
