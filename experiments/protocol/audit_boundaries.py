"""Cross-check the Global descriptor set with synthetic wire boundaries, offline."""

import argparse
import json
import struct
from collections import Counter
from pathlib import Path

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.descriptor import FieldDescriptor as Field

LIMITS = {
    Field.TYPE_INT32: (-(2**31), -1, 0, 1, 127, 128, 2**31 - 1),
    Field.TYPE_UINT32: (0, 1, 127, 128, 2**32 - 1),
    Field.TYPE_INT64: (-(2**63), -1, 0, 1, 127, 128, 2**63 - 1),
    Field.TYPE_UINT64: (0, 1, 127, 128, 2**63, 2**64 - 1),
    Field.TYPE_BOOL: (False, True),
}
MAX_FLOAT = float.fromhex("0x1.fffffep+127")


def encode_varint(number):
    """Emit the unsigned 64-bit representation of a signed or unsigned value."""
    number &= 2**64 - 1
    result = bytearray()
    while number >= 128:
        result.append((number & 127) | 128)
        number >>= 7
    result.append(number)
    return bytes(result)


def _sized(body):
    return encode_varint(len(body)) + body


def _samples(field):
    if field.type == Field.TYPE_ENUM:
        return 0, [(entry.number, encode_varint(entry.number)) for entry in field.enum_type.values]
    if field.type in LIMITS:
        return 0, [(value, encode_varint(value)) for value in LIMITS[field.type]]
    if field.type == Field.TYPE_FLOAT:
        values = (-MAX_FLOAT, -0.0, 0.0, 2**-149, MAX_FLOAT)
        return 5, [(value, struct.pack("<f", value)) for value in values]
    if field.type == Field.TYPE_STRING:
        return 2, [(s, _sized(s.encode())) for s in ("", "ё界", "a" * 127, "a" * 128)]
    if field.type == Field.TYPE_BYTES:
        return 2, [(b, _sized(b)) for b in (b"", b"\0\xff", bytes(127), bytes(128))]
    if field.type != Field.TYPE_MESSAGE:
        raise ValueError(f"{field.full_name}: unsupported field type {field.type}")
    child = field.message_type
    cls = message_factory.GetMessageClass(child)
    values = [(cls(), _sized(b""))]
    if child.fields:
        leaf = next((item for item in child.fields if item.type != Field.TYPE_MESSAGE), child.fields[0])
        value, raw, _ = list(field_vectors(leaf))[-1]
        values.append((cls(**{leaf.name: value}), _sized(raw)))
    return 2, values


def field_vectors(field):
    """Yield the model input, expected bytes and optional packed input for one field."""
    wire, samples = _samples(field)
    key = encode_varint((field.number << 3) | wire)
    if not field.is_repeated:
        for value, data in samples:
            yield value, key + data, None
        return
    samples.append(samples[0])
    raw = b"".join(key + data for _, data in samples)
    packed = None
    if wire != 2:
        packed = encode_varint((field.number << 3) | 2) + _sized(b"".join(data for _, data in samples))
    yield [value for value, _ in samples], raw, packed


def _check(model, expected, packed, label):
    if model.SerializeToString() != expected:
        raise ValueError(f"{label}: different wire representation")
    for data in (expected, packed):
        if data is not None and type(model).FromString(data) != model:
            raise ValueError(f"{label}: different decoded value")


def audit(schema, commands):
    """Verify every declared field in isolation and each message as a whole."""
    pool = descriptor_pool.DescriptorPool()
    definitions = pool.Add(schema).message_types_by_name.values()
    names = {m.full_name for m in definitions if m.name.startswith(("CG_", "GC_"))}
    if names != set(commands.values()) or len(names) != len(commands):
        raise ValueError("Incomplete or ambiguous command registry")
    wires, kinds, flags = Counter(), Counter(), Counter()
    reordered = []
    for message in definitions:
        cls = message_factory.GetMessageClass(message)
        members = {}
        parts = {}
        for field in message.fields:
            flags["fields"] += 1
            flags["repeated"] += field.is_repeated
            flags["large_keys"] += field.number >= 2048
            kinds[descriptor_pb2.FieldDescriptorProto.Type.Name(field.type)] += 1
            for value, expected, packed in field_vectors(field):
                _check(cls(**{field.name: value}), expected, packed, field.full_name)
                flags["field_vectors"] += 1
                flags["packed_inputs"] += packed is not None
                members[field.name] = value
                parts[field.number] = expected
            wires[str(parts[field.number][0] & 7)] += 1
        flags["empty_types"] += not message.fields
        flags["types_with_numeric_lists"] += any(
            f.is_repeated and (f.type in LIMITS or f.type in (Field.TYPE_FLOAT, Field.TYPE_ENUM))
            for f in message.fields
        )
        if list(parts) != sorted(parts):
            reordered.append(message.name)
        _check(cls(**members), b"".join(parts[n] for n in sorted(parts)), None, message.name)
    return {
        "commands": len(commands),
        "types": len(definitions),
        "wire_counts": wires,
        "type_counts": kinds,
        "declaration_order_differs": reordered,
        **flags,
    }


def compare_package(schema, commands, examples, message_type):
    """Compare field shapes reachable from fixture message names, ignoring differences in spelling."""
    pool = descriptor_pool.DescriptorPool()
    pool.Add(schema)
    visited = set()
    differences = []
    presence = []
    compared = missing = 0

    def visit(known, recovered):
        """Compare a named descriptor with its numeric counterpart once per type pair.

        The same nested types can be reached through multiple commands. Count
        their fields once and report requiredness separately from wire shape.

        Args:
            known: Descriptor from the named local schema.
            recovered: Corresponding descriptor in the candidate catalog.
        """
        nonlocal compared, missing
        pair = known.full_name, recovered.full_name
        if pair in visited:
            return
        visited.add(pair)
        missing += len(set(recovered.fields_by_number) - set(known.fields_by_number))
        for field in known.fields:
            compared += 1
            other = recovered.fields_by_number.get(field.number)
            if other is not None and field.is_required != other.is_required:
                presence.append(field.full_name)
            if other is None or (field.type, field.is_repeated, field.is_packed) != (
                other.type,
                other.is_repeated,
                other.is_packed,
            ):
                differences.append(field.full_name)
            elif field.type == Field.TYPE_ENUM:
                if [v.number for v in field.enum_type.values] != [v.number for v in other.enum_type.values]:
                    differences.append(field.full_name)
            elif field.type == Field.TYPE_MESSAGE:
                visit(field.message_type, other.message_type)

    for number, case in examples.items():
        visit(message_type(case["message"]).DESCRIPTOR, pool.FindMessageTypeByName(commands[number]))
    return {
        "fixture_commands": len(examples),
        "type_pairs": len(visited),
        "compared": compared,
        "absent_from_package": missing,
        "differences": sorted(differences),
        "required_differences": sorted(presence),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--compare-package", action="store_true", help="Compare fixture types from the installed pwm")
    parser.add_argument(
        "--nested-enums", action="store_true", help="Audit the separate catalog with explicit enum types"
    )
    args = parser.parse_args()
    base = args.directory / ("global17990-enums" if args.nested_enums else "global17990")
    binary = base.with_suffix(".proto.pb").read_bytes()
    [schema] = descriptor_pb2.FileDescriptorSet.FromString(binary).file
    commands = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
    report = audit(schema, commands)
    if (report["commands"], report["types"], report["fields"]) != (3082, 3484, 14807):
        raise ValueError("Unexpected Global catalog size")
    if args.compare_package:
        from pwm.protocol.messages import message_type

        examples = json.loads(Path(__file__).with_name("global_17990_payloads.json").read_text(encoding="utf-8"))
        report["package"] = compare_package(schema, commands, examples, message_type)
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
