"""Measure fields present in the local Global 17990 payload corpus."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.descriptor import FieldDescriptor
from grpc_tools import protoc

from protocol.examples import PACKETS, example_body


PREFIX = "pwmobile.global17990."


def load_schemas(*, descriptor_set=None):
    """Compile the reconstructed local schemas.

    Args:
        descriptor_set: Optional new file for the compiled FileDescriptorSet.

    Returns:
        Isolated descriptor pool and all declared field names.
    """
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as directory:
        path = Path(directory) / "global_17990.pb"
        schemas = sorted(str(schema) for schema in root.glob("global_17990_*.proto"))
        status = protoc.main([
            "protoc", f"--proto_path={root}", f"--descriptor_set_out={path}", *schemas,
        ])
        if status:
            raise RuntimeError(f"protoc exited with status {status}")
        descriptors = descriptor_pb2.FileDescriptorSet.FromString(path.read_bytes())
    pool = descriptor_pool.DescriptorPool()
    pending = []
    for schema in descriptors.file:
        pending.extend(pool.Add(schema).message_types_by_name.values())
    fields = set()
    while pending:
        message = pending.pop()
        fields.update(field.full_name.removeprefix(PREFIX) for field in message.fields)
        pending.extend(message.nested_types)
    if descriptor_set is not None:
        with descriptor_set.open("xb") as stream:
            stream.write(descriptors.SerializeToString(deterministic=True))
    return pool, fields


def observed_fields(packet):
    """Collect names explicitly present in a decoded message and its children.

    Args:
        packet: Decoded local Protobuf message.

    Returns:
        Unique field names qualified by their declaring message.
    """
    fields = set()
    for field, value in packet.ListFields():
        fields.add(field.full_name.removeprefix(PREFIX))
        if field.message_type is not None:
            for child in value if field.is_repeated else (value,):
                fields.update(observed_fields(child))
    return fields


def field_counts(pool, rows):
    """Compare top-level declaration counts without inferring wire tags.

    Args:
        pool: Compiled descriptor pool.
        rows: Request or response inventory from command_coverage.

    Yields:
        Message ID, local type, schema count and optional client field count.
    """
    for row in rows:
        packet = PACKETS.get(str(row["id"]))
        if packet is None:
            continue
        name = packet["message"]
        schema = pool.FindMessageTypeByName(PREFIX + name)
        fields = row["fields"]
        yield row["id"], name, len(schema.fields), None if fields is None else len(fields)


def field_shapes(pool, rows):
    """Compare complete scalar layouts without treating listing order as wire order.

    Args:
        pool: Compiled descriptor pool.
        rows: Request or response inventory from command_coverage.

    Yields:
        Message ID and surplus type names in the schema and client, respectively.
        Skip unequal totals, absent listings and unsupported or nested types.
    """
    scalars = {
        FieldDescriptor.TYPE_INT32: "int", FieldDescriptor.TYPE_UINT32: "uint",
        FieldDescriptor.TYPE_INT64: "long", FieldDescriptor.TYPE_UINT64: "ulong",
        FieldDescriptor.TYPE_FLOAT: "float", FieldDescriptor.TYPE_DOUBLE: "double",
        FieldDescriptor.TYPE_BOOL: "bool", FieldDescriptor.TYPE_STRING: "string",
        FieldDescriptor.TYPE_BYTES: "byte[]",
    }
    supported = set(scalars.values()) | {f"List<{kind}>" for kind in scalars.values()}
    for row in rows:
        packet = PACKETS.get(str(row["id"]))
        if packet is None or row["fields"] is None:
            continue
        fields = pool.FindMessageTypeByName(PREFIX + packet["message"]).fields
        if len(fields) != len(row["fields"]) or any(field.type not in scalars for field in fields):
            continue
        client = Counter(text.partition(" ")[0] for text in row["fields"])
        if not client.keys() <= supported:
            continue
        schema = Counter(f"List<{scalars[f.type]}>" if f.is_repeated else scalars[f.type] for f in fields)
        yield row["id"], sorted((schema - client).elements()), sorted((client - schema).elements())


def main():
    """List unexercised schema fields without treating them as gameplay failures."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptor-set", type=Path, help="Export local schemas to a new .pb file")
    parser.add_argument("--inventory", type=Path, nargs="+", default=[],
                        help="Compare top-level counts with command_coverage JSON files")
    args = parser.parse_args()
    try:
        pool, declared = load_schemas(descriptor_set=args.descriptor_set)
    except FileExistsError:
        parser.error("Choose a new file for the descriptor set")
    observed = set()
    for number, packet in PACKETS.items():
        descriptor = pool.FindMessageTypeByName(PREFIX + packet["message"])
        cls = message_factory.GetMessageClass(descriptor)
        for name in packet["cases"]:
            observed.update(observed_fields(cls.FromString(example_body(number, name))))
    print("Opcodes", len(PACKETS), "examples", sum(len(p["cases"]) for p in PACKETS.values()))
    print("Declared fields", len(declared), "observed", len(observed))
    for name in sorted(declared - observed):
        print("Missing example", name)
    for path in args.inventory:
        rows = json.loads(path.read_text(encoding="utf-8"))
        counts = list(field_counts(pool, rows))
        print(path.name, "matched IDs", len(counts))
        shapes = list(field_shapes(pool, rows))
        print("Scalar layouts compared", len(shapes), "skipped", len(counts) - len(shapes))
        for number, extra, missing in shapes:
            if extra or missing:
                print("Scalar type mismatch", number, "schema surplus", extra, "client surplus", missing)
        for number, name, local, client in counts:
            if local != client:
                print("Field count mismatch", number, name, "schema", local, "client", client)


if __name__ == "__main__":
    main()
