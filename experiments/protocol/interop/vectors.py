"""Produce Python Protobuf vectors and check the independent JVM responses offline."""

import argparse
import sys
from collections import Counter
from pathlib import Path

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory, text_format
from protocol.audit_boundaries import field_vectors


def vectors(catalog, counts):
    """Exercise each field, its packed form when available, and every whole model.

    Args:
        catalog: Packaged FileDescriptorSet with numeric server types.
        counts: Counter for completed cases by type and input form.

    Yields:
        The input representation, expected value and expected JVM output bytes.
    """
    [schema] = descriptor_pb2.FileDescriptorSet.FromString(catalog.read_bytes()).file
    messages = descriptor_pool.DescriptorPool().Add(schema).message_types_by_name
    for name, descriptor in messages.items():
        counts["types"] += 1
        counts[name.split("_", 1)[0] if name.startswith(("CG_", "GC_")) else "children"] += 1
        cls = message_factory.GetMessageClass(descriptor)
        fields = {}
        for field in descriptor.fields:
            counts["fields"] += 1
            counts["repeated"] += field.is_repeated
            for value, reference, packed in field_vectors(field):
                model = cls(**{field.name: value})
                if model.SerializeToString() != reference:
                    raise ValueError(f"Python differs from wire reference for {field.full_name}")
                counts["isolated"] += 1
                yield "regular", model, reference
                if packed is not None:
                    counts["packed"] += 1
                    yield "packed", model, packed
                fields[field.name] = value
            if field.type == field.TYPE_FLOAT:
                for special in (float("inf"), float("-inf"), float("nan")):
                    counts["nonfinite"] += 1
                    model = cls(**{field.name: [special] if field.is_repeated else special})
                    yield "regular", model, model.SerializeToString()
        model = cls(**fields)
        yield "regular", model, model.SerializeToString()


def run(catalog, verify):
    """Stream synthetic fixtures without retaining a corpus in the repository.

    Args:
        catalog: Local numeric descriptor set shared with the JVM.
        verify: Read JVM output on stdin instead of writing fixtures to stdout.

    Raises:
        ValueError: A typed value, presence, wire form, row identity or count differs.
    """
    counts = Counter()
    for index, (mode, model, reference) in enumerate(vectors(catalog, counts), 1):
        name = model.DESCRIPTOR.name
        if not verify:
            text = text_format.MessageToString(model, as_utf8=False, as_one_line=True)
            print(index, name, mode, reference.hex(), text, sep="\t")
            continue
        row = sys.stdin.readline().rstrip("\r\n").split("\t")
        if len(row) != 4 or row[:3] != [str(index), name, mode]:
            raise ValueError(f"Missing or mismatched JVM output at {index} ({name})")
        wire = bytes.fromhex(row[3])
        actual = type(model).FromString(wire)
        if actual != model or actual.SerializeToString() != model.SerializeToString():
            raise ValueError(f"Python decoded a different value at {index} ({name})")
        if wire != reference:
            raise ValueError(f"JVM encoding differs at {index} ({name}, {mode})")
        counts["verified"] += 1
    if verify and sys.stdin.readline():
        raise ValueError("Unexpected trailing JVM output")
    print(dict(counts), file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--verify", action="store_true", help="Read JVM responses on stdin")
    options = parser.parse_args()
    run(options.catalog, options.verify)
