"""Export just the local lesson models and their transitive message dependencies."""

import sys
from pathlib import Path

from google.protobuf.descriptor_pb2 import FileDescriptorSet

from pwm.protocol.catalog import COMMANDS


def lesson_schema():
    """Select the lesson commands from the installed numeric catalog.

    The empty roster still references appearance and equipment types.
    Keep the complete descriptors so the generated parser sees those fields.

    Returns:
        A proto2 descriptor set consumable by protoc without source files.
    """
    pending = [COMMANDS[number] for number in (10001, 10002, 10003)]
    selected = {}
    while pending:
        message = pending.pop()
        if message.full_name not in selected:
            selected[message.full_name] = message
            pending.extend(field.message_type for field in message.fields if field.message_type)
    schema = FileDescriptorSet()
    source = schema.file.add(name="lesson.proto", package=COMMANDS[10001].file.package, syntax="proto2")
    source.options.java_package = "lab.pwm.dialog"
    source.options.java_outer_classname = "LessonWire"
    for name in sorted(selected):
        selected[name].CopyToProto(source.message_type.add())
    return schema


if __name__ == "__main__":
    Path(sys.argv[1]).write_bytes(lesson_schema().SerializeToString(deterministic=True))
