"""Build the portable numeric Global codec from protocol facts only."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from google.protobuf import descriptor_pb2
from grpc_tools import protoc

SCHEMA_HASH = "ccd04670ac709908575b1793900dd20bd2f6608f1cb936c4a9e3196749d9db74"
ID_HASH = "f9fc124e52c2575cfba99bfa61cf5544e760c797c71ffac1e6f519102aad4fbb"


def render_catalog(schema, commands):
    """Emit fresh declarations with numeric fields, directions and enum domains only."""
    definitions = {f".{schema.package}.{message.name}": message for message in schema.message_type}
    names = {}
    for number, name in sorted(commands.items(), key=lambda item: int(item[0])):
        direction = definitions["." + name].name[:2]
        if direction not in ("CG", "GC") or "." + name in names:
            raise ValueError(f"Unknown direction or duplicate command {number}")
        names["." + name] = f"{direction}_{int(number)}"
    auxiliary = 0
    for name in definitions:
        if name not in names:
            auxiliary += 1
            names[name] = f"Aux_{auxiliary}"

    lines = ['syntax = "proto2";', "", "package pwm.wire;"]
    for name, alias in names.items():
        message = definitions[name]
        lines.extend(["", f"message {alias} {{"])
        enums = {}
        for index, enum in enumerate(message.enum_type, 1):
            enums[f"{name}.{enum.name}"] = f"E{index}"
            lines.append(f"  enum E{index} {{")
            for position, value in enumerate(enum.value):
                lines.append(f"    E{index}_V{position} = {value.number};")
            lines.append("  }")
        for field in sorted(message.field, key=lambda x: x.number):
            if field.label == field.LABEL_REQUIRED or field.options.packed or field.HasField("default_value"):
                raise ValueError(f"Unsupported field options in {alias}")
            if field.type == field.TYPE_MESSAGE:
                kind = names[field.type_name]
            elif field.type == field.TYPE_ENUM:
                kind = enums[field.type_name]
            else:
                kind = field.Type.Name(field.type).removeprefix("TYPE_").lower()
            label = "repeated" if field.label == field.LABEL_REPEATED else "optional"
            lines.append(f"  {label} {kind} f{field.number} = {field.number};")
        lines.append("}")
    return "\n".join(lines) + "\n"


def _checked(path, digest):
    """Read a reviewed input only if its SHA-256 digest matches.

    Args:
        path: Descriptor set or command map selected for reconstruction.
        digest: Expected hexadecimal SHA-256 digest.

    Returns:
        The verified file contents.

    Raises:
        ValueError: The selected file differs from the reviewed input.
    """
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected input: {path.name}")
    return data


def compile_catalog(source, target):
    """Compile the checked-in schema without local client inputs."""
    if protoc.main(["protoc", f"-I{source.parent}", f"--descriptor_set_out={target}", str(source)]):
        raise ValueError("Invalid Global catalog")


def main():
    """Compile the numeric catalog, optionally rebuilding its source from reviewed inputs.

    Raises:
        ValueError: An input digest differs or protoc rejects the schema.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reconstruct", type=Path, help="Rebuild numeric source from the reviewed enum catalog")
    parser.add_argument("--source", type=Path, default=Path(__file__).with_name("catalog.proto"))
    parser.add_argument("--output", type=Path, required=True, help="Destination FileDescriptorSet")
    args = parser.parse_args()
    if args.reconstruct:
        binary = _checked(args.reconstruct / "global17990-enums.proto.pb", SCHEMA_HASH)
        commands = json.loads(_checked(args.reconstruct / "global17990-enums.json", ID_HASH))
        [schema] = descriptor_pb2.FileDescriptorSet.FromString(binary).file
        args.source.write_text(render_catalog(schema, commands), encoding="utf-8", newline="\n")
    compile_catalog(args.source.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
