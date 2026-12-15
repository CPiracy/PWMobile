"""Measure fields present in the local Global 17990 payload corpus."""

from pathlib import Path
from tempfile import TemporaryDirectory

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from grpc_tools import protoc

from protocol.examples import PACKETS, example_body


PREFIX = "pwmobile.global17990."


def load_schemas():
    """Compile the local schemas and return the pool and all declared field names."""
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


def main():
    """List unexercised schema fields without treating them as gameplay failures."""
    pool, declared = load_schemas()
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


if __name__ == "__main__":
    main()
