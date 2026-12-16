"""Verify the offline schema generator without any client files."""

import unittest

from protocol.recover_schemas import check_examples, enum_definitions, extract_tags, render_message


class SchemaTests(unittest.TestCase):
    def test_skip_virtual_calls_and_keep_number_gaps(self):
        instructions = [
            ("mov", "w1, #8"),
            ("ldr", "x9, [x8, #0x378]"),
            ("blr", "x9"),
            ("ldr", "x9, [x8, #0x258]"),
            ("blr", "x9"),
            ("mov", "w1, #0x1a"),
            ("ldr", "x9, [x8, #0x378]"),
            ("blr", "x9"),
        ]
        tags = extract_tags(instructions)
        self.assertEqual(tags, [8, 26])
        result = render_message("Event", [("int", "id"), ("List<string>", "labels")], tags)
        self.assertIn("optional int32 id = 1;", result)
        self.assertIn("repeated string labels = 3;", result)

    def test_multibyte_key(self):
        instructions = [
            ("mov", "w9, #0x82"),
            ("strb", "w9, [x1, #0x20]"),
            ("mov", "w8, #2"),
            ("strb", "w8, [x1, #0x21]"),
            ("mov", "w3, #2"),
            ("ldr", "x9, [x8, #0x358]"),
            ("blr", "x9"),
        ]
        self.assertEqual(extract_tags(instructions), [258])

    def test_invalid_layouts_fail_closed(self):
        fields = [("int", "id"), ("string", "label")]
        for tags in ([8], [8, 10], [0, 18], [8, 16], [8, 18, 24]):
            with self.subTest(tags=tags), self.assertRaises(ValueError):
                render_message("Event", fields, tags)

    def test_wire_unknown_fields_do_not_count_as_coverage(self):
        from google.protobuf import descriptor_pb2

        files = descriptor_pb2.FileDescriptorSet()
        file = files.file.add(name="sample.proto", syntax="proto2")
        file.message_type.add(name="CG_Empty")
        packet = {"direction": "client_to_server", "cases": {"unexpected": {"body_hex": ["08 01"]}}}
        with self.assertRaisesRegex(ValueError, "unknown fields"):
            check_examples(files.SerializeToString(), {1: "CG_Empty"}, {"1": packet})

    def test_explicit_enum_references_share_one_nested_declaration(self):
        dump = """public enum Event.Mode // TypeDefIndex: 5
{
    public int value__; // 0x0
    public const Event.Mode INVALID = -1;
    public const Event.Mode START = 1;
}
"""
        fields = [("Event.Mode", "state"), ("List<Event.Mode>", "past"), ("int", "other")]
        legacy = render_message("Event", fields, [8, 16, 24])
        self.assertIn("optional int32 state = 1;", legacy)
        self.assertIn("repeated int32 past = 2;", legacy)
        output = render_message("Event", fields, [8, 16, 24], enums=enum_definitions(dump))
        self.assertEqual(output.count("enum Mode"), 1)
        self.assertIn("INVALID = -1;", output)
        self.assertIn("optional Mode state = 1;", output)
        self.assertIn("repeated Mode past = 2;", output)
        self.assertIn("optional int32 other = 3;", output)

    def test_missing_or_incomplete_declaration_stops_enum_mode(self):
        definition = """public enum Event.Mode // TypeDefIndex: 5
{
    public int value__; // 0x0
    public const Event.Mode START = 0;
    public const Event.Mode UNKNOWN = UNRESOLVED;
}
"""
        for dump in ("", definition, definition.replace("int value__", "byte value__")):
            with self.subTest(dump=dump), self.assertRaisesRegex(ValueError, "Event.Mode"):
                render_message("Event", [("Event.Mode", "state")], [8], enums=enum_definitions(dump))
