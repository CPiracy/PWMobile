"""Recover local Global 1.799.0 wire candidates from two audited ARM64 builds."""

import argparse
import hashlib
import json
import re
import struct
from bisect import bisect_right
from collections import Counter
from pathlib import Path

from grpc_tools import protoc

PACKAGE = "pwm.global17990"
BUILDS = {
    "73e7165c0e4fd4f12fe324f46e025334ab12e031da2e4ce348c70afc8517b6bf": (
        "c35a28d18befa68ca572054e2c1472784a0e6681d9f9f172ebf8be14ce3e4032",
        0x11C716C,
    ),
    "63f4b9e943c19c1e360ad51813eb7ef973ff1f4c90fe711445445cf4501818b0": (
        "e1119f3dc3a174807bfbbbe3b0b1fbfe33ff92ccb6c977bbdaabbaddf11684f0",
        0x11C713C,
    ),
}
SCALARS = {
    "int": ("int32", 0),
    "uint": ("uint32", 0),
    "bool": ("bool", 0),
    "long": ("int64", 0),
    "ulong": ("uint64", 0),
    "float": ("float", 5),
    "byte[]": ("bytes", 2),
    "string": ("string", 2),
}


def extract_tags(instructions):
    """Read WriteByte keys and two-byte varint keys passed to Stream.Write."""
    tags = []
    immediates = {}
    slots = {}
    octets = {}
    for mnemonic, operands in instructions:
        dest = operands.split(",")[0]
        if mnemonic == "mov" and re.fullmatch(r"w\d+, #.*", operands):
            immediates[dest] = int(operands.split("#")[1], 0)
        elif mnemonic == "ldr" and "#0x" in operands:
            slots[dest] = operands.split("#")[-1].strip("]")
        elif mnemonic == "strb" and "#0x2" in operands:
            octets[operands.split("#")[1].strip("]")] = immediates.get(dest)
        if mnemonic == "blr":
            slot = slots.get(operands)
            if slot == "0x378" and "w1" in immediates:
                tags.append(immediates["w1"])
            if slot == "0x358" and immediates.get("w3") == 2:
                first, second = octets.get("0x20"), octets.get("0x21")
                if first and first >= 128 and second:
                    tags.append(first - 128 + 128 * second)
            octets.clear()
        if mnemonic in ("bl", "blr"):
            immediates.pop("w1", None)
            immediates.pop("w3", None)
    return tags


def field_type(raw):
    """Keep the original int32 representation unless nested enums are requested."""
    kind = raw.removeprefix("List<").removesuffix(">")
    if "." in kind:
        return "int32", 0
    return SCALARS.get(kind, (kind, 2))


def enum_definitions(dump):
    """Index nested declarations, including unrelated enums that will not be emitted."""
    return dict(
        re.findall(r"^public enum (\w+\.\w+) // TypeDefIndex: \d+\n\{\n(.*?)^\}", dump, re.DOTALL | re.MULTILINE)
    )


def nested_enum(name, raw, enums):
    """Require a complete int-backed declaration owned by the referring message."""
    body = enums.get(raw, "")
    if not raw.startswith(name + ".") or "public int value__;" not in body:
        raise ValueError(f"{raw}: missing or unsupported enum")
    values = re.findall(rf"public const {re.escape(raw)} (\w+) = (-?\d+);", body)
    if not values or len(values) != body.count("public const"):
        raise ValueError(f"{raw}: incomplete enum")
    lines = [f"  enum {raw.split('.')[1]} {{"]
    lines.extend(f"    {label} = {value};" for label, value in values)
    return [*lines, "  }"]


def render_message(name, fields, tags, *, enums=None):
    """Require a distinct wire-compatible tag for every declaration."""
    lines = [f"message {name} {{"]
    seen = set()
    emitted = set()
    for (raw, field), tag in zip(fields, tags, strict=True):
        number, wire = divmod(tag, 8)
        kind, expected = field_type(raw)
        if enums is not None and "." in raw:
            reference = raw.removeprefix("List<").removesuffix(">")
            if reference not in emitted:
                lines.extend(nested_enum(name, reference, enums))
                emitted.add(reference)
            kind = reference.split(".")[1]
        if number <= 0 or number in seen or expected != wire:
            raise ValueError(f"{name}.{field}: inconsistent tag {tag}")
        seen.add(number)
        label = "repeated" if raw.startswith("List<") else "optional"
        lines.append(f"  {label} {kind} {field} = {number};")
    return "\n".join([*lines, "}"])


def config_tail(binary, table_offset, declaration, instructions, fields):
    """Resolve three-byte keys through the final game-config decoder switch."""
    setters = {
        int(addr, 16): field
        for addr, field in re.findall(r"// RVA: (0x\w+) .*\n\s*public void set_(\w+)\(", declaration)
    }
    start = max(i for i, (op, _) in enumerate(instructions) if op == "br") + 1
    dispatch = struct.unpack_from("<318H", binary, table_offset)
    keys = []
    for number, offset in enumerate(dispatch[47:], 2048):
        if offset == 10:
            continue
        raw, name, location = fields[len(keys)]
        block = instructions[start + offset : start + offset + 15]
        if raw.startswith("List<"):
            if not any(op == "ldr" and f"[x19, #{hex(int(location, 16))}]" in arg for op, arg in block):
                raise ValueError(f"Unverified list {name}")
        elif not any(op == "bl" and setters.get(int(arg[1:], 0)) == name for op, arg in block):
            raise ValueError(f"Unverified setter {name}")
        keys.append(number * 8 + field_type(raw)[1])
    return keys


def read_offsets(instructions, fields):
    """Check first-load order against instance offsets on both pinned builds."""
    bases = {"x1": 0}
    seen = {}
    prior = ""
    for mnemonic, args in instructions:
        dest, _, rest = args.partition(", ")
        if mnemonic == "mov" and rest == "x1" and len(bases) == 1:
            bases[dest] = 0
        if mnemonic == "add" and rest == "x20, #1, lsl #12":
            bases[dest] = 4096
        if mnemonic == "add" and rest == "x20, x8" and prior.startswith("w8, #"):
            bases[dest] = int(prior.split("#")[1], 0)
        prior = args
        if mnemonic.startswith("ldr"):
            address = re.fullmatch(r"\[(x\d+), #(0x\w+|\d+)\]", rest)
            if address and address[1] in bases:
                offset = bases[address[1]] + int(address[2], 0)
                if offset in fields:
                    seen[offset] = None
    return list(seen)


def recover(root, *, nested_enums=False):
    """Match external inputs to audited digests before applying build-specific rules."""
    import capstone

    binary = (root / "libil2cpp.so").read_bytes()
    listing = (root / "out" / "dump.cs").read_bytes()
    digest = hashlib.sha256(binary).hexdigest()
    if digest not in BUILDS or hashlib.sha256(listing).hexdigest() != BUILDS[digest][0]:
        raise ValueError("Unrecognised Global ARM64 library or client listing")
    dump = listing.decode("utf-8").replace("\r\n", "\n")
    ids = {
        int(number): PACKAGE + "." + name
        for name, number in re.findall(r"public const MessageID PACKETID_((?:CG|GC)_\w+) = (\d+);", dump)
    }
    defs = dict(re.findall(r"^public class (\w+) // TypeDefIndex: \d+\n\{\n(.*?)^\}", dump, re.DOTALL | re.MULTILINE))
    addresses = {
        name: int(addr, 16)
        for addr, name in re.findall(
            r"// RVA: (0x\w+) .*\n\s*public static void Serialize\(Stream stream, (\w+) instance\)", dump
        )
    }
    if len(ids) != 3082 or len(addresses) != 3484:
        raise ValueError("Incomplete Global type listing")
    bounds = sorted({int(addr, 16) for addr in re.findall(r"// RVA: (0x\w+)", dump)})
    decoder = capstone.Cs(capstone.CS_ARCH_ARM64, 0)

    def decode(addr):
        end = bounds[bisect_right(bounds, addr)]
        return [(op, arg) for _, _, op, arg in decoder.disasm_lite(binary[addr - 0x4000 : end - 0x4000], addr)]

    enums = enum_definitions(dump) if nested_enums else None
    messages = []
    counts = Counter()
    for name, address in sorted(addresses.items()):
        declaration = defs[name]
        fields = re.findall(r"private (?:readonly )?([\w<>\[\].]+) m_(?!isHave_)(\w+); // (0x\w+)", declaration)
        instructions = decode(address)
        offsets = [int(location, 16) for _, _, location in fields]
        if read_offsets(instructions, set(offsets)) != offsets:
            raise ValueError(f"{name}: field loads differ from declarations")
        if not fields and instructions != [("ret", "")]:
            raise ValueError(f"{name}: unexplained serializer")
        tags = extract_tags(instructions)
        if name == "GC_SYNC_GAMECONFIG":
            reader = re.search(
                r"// RVA: (0x\w+) .*\n\s*public static GC_SYNC_GAMECONFIG Deserialize\(Stream stream, GC_SYNC_GAMECONFIG",
                declaration,
            )
            tags.extend(
                config_tail(binary, BUILDS[digest][1], declaration, decode(int(reader[1], 16)), fields[len(tags) :])
            )
        messages.append(render_message(name, [(a, b) for a, b, _ in fields], tags, enums=enums))
        counts["fields"] += len(tags)
        counts["empty"] += not tags
        counts["nonsequential"] += any(key >> 3 != n for n, key in enumerate(tags, 1))
    print(digest, len(ids), len(messages), counts)
    return ids, messages


def check_examples(descriptor, ids, packets):
    """Reject missing IDs, invalid payloads, unrecognised fields and unstable round trips."""
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

    pool = descriptor_pool.DescriptorPool()
    for file in descriptor_pb2.FileDescriptorSet.FromString(descriptor).file:
        pool.Add(file)
    types = {number: pool.FindMessageTypeByName(name) for number, name in ids.items()}
    counts = Counter()
    for number, packet in packets.items():
        schema = types[int(number)]
        direction = "client_to_server" if schema.name.startswith("CG_") else "server_to_client"
        if packet["direction"] != direction:
            raise ValueError(f"{number}: wrong direction")
        cls = message_factory.GetMessageClass(schema)
        for label, case in packet["cases"].items():
            data = bytes.fromhex(" ".join(case["body_hex"]))
            message = cls.FromString(data)
            encoded = message.SerializeToString()
            message.DiscardUnknownFields()
            if message.SerializeToString() != encoded or cls.FromString(encoded) != message:
                raise ValueError(f"{number}.{label}: unknown fields or unstable round trip")
            counts["exact" if encoded == data else "normalised"] += 1
    return counts


def main():
    """Compile the local proto and write fully qualified names by message ID."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--nested-enums", action="store_true", help="Write a separate catalog with explicit enum types")
    options = parser.parse_args()
    ids, messages = recover(options.root, nested_enums=options.nested_enums)
    out = options.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source = out / ("global17990-enums.proto" if options.nested_enums else "global17990.proto")
    source.write_text(
        'syntax = "proto2";\npackage ' + PACKAGE + ";\n\n" + "\n\n".join(messages) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    descriptor = source.with_suffix(".proto.pb")
    if protoc.main(["protoc", f"-I{out}", f"--descriptor_set_out={descriptor}", str(source)]):
        raise ValueError("Recovered schema failed compilation")
    cases = Path(__file__).with_name("global_17990_payloads.json")
    print(check_examples(descriptor.read_bytes(), ids, json.loads(cases.read_text(encoding="utf-8"))))
    source.with_suffix(".json").write_text(
        json.dumps(ids, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
