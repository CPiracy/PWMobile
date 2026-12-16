import unittest

from pwm.game.global_personal_chat import personal_chat_delivery, personal_chat_request

TEXT = "Привет"
TEXT_BYTES = "d0 9f d1 80 d0 b8 d0 b2 d0 b5 d1 82"
REQUEST = bytes.fromhex(f"0a 0c {TEXT_BYTES} 10 87 80 80 80 10")


class GlobalPersonalChatTest(unittest.TestCase):
    def test_tell_chat_checks_the_channel_and_typed_recipient_fields(self):
        from pwm.game.global_personal_chat import tell_chat_request

        tell = bytes.fromhex(f"0a 0c {TEXT_BYTES} 10 09 28 87 80 80 80 10 32 04 4c 61 62 42")
        self.assertEqual(tell_chat_request(tell), (4294967303, TEXT))
        self.assertEqual(tell_chat_request(tell + bytes.fromhex("38 00 48 04")), (4294967303, TEXT))
        for invalid in (
            tell[:-1],
            tell + b"\x28\x07",
            tell + b"\x1a\x01v",
            tell + b"\x30\x07",
            tell + b"\x48\x80\x80\x80\x80\x08",
            tell.replace(b"\x10\x09", b"\x10\x01"),
            tell.replace(b"LabB", b"\xffabB"),
        ):
            with self.subTest(payload=invalid):
                self.assertIsNone(tell_chat_request(invalid))

    def test_decodes_utf8_and_the_unsigned_recipient_guid(self):
        fixtures = (
            (REQUEST, (4294967303, TEXT, None)),
            (REQUEST + bytes.fromhex("28 ff ff ff ff ff ff ff ff ff 01"), (4294967303, TEXT, -1)),
            (bytes.fromhex(f"10 ac 02 28 02 0a 0c {TEXT_BYTES}"), (300, TEXT, 2)),
        )
        for payload, expected in fixtures:
            with self.subTest(payload=payload):
                self.assertEqual(personal_chat_request(payload), expected)

    def test_rejects_malformed_or_non_text_requests(self):
        invalid = (
            b"",
            REQUEST[:-1],
            REQUEST + b"\x10\x02",
            REQUEST + b"\x1a\x01v",
            REQUEST + b"\x20\x01",
            REQUEST + b"\x32\x00",
            REQUEST + b"\x2a\x01a",
            b"\x0a\x01\xff\x10\x01",
            b"\x0a\x00\x10\x01",
            b"\x0a\x01a\x10\x00",
            REQUEST + bytes.fromhex("28 80 80 80 80 08"),
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                self.assertIsNone(personal_chat_request(payload))

    def test_encodes_both_identities_in_the_personal_delivery(self):
        sender = {"id": 4294967303, "name": "LabA", "profession": 5, "sex": 1}
        recipient = {"id": 300, "name": "LabB"}
        identities = "20 05 28 01 58 ac 02 62 04 4c 61 62 42"
        content = f"aa 01 0c {TEXT_BYTES}"
        common = "08 87 80 80 80 10 12 04 4c 61 62 41"
        self.assertEqual(
            personal_chat_delivery(sender, recipient, TEXT), bytes.fromhex(f"{common} {identities} {content}")
        )
        self.assertEqual(
            personal_chat_delivery(sender, recipient, TEXT, world_name="Lab World", frame_style=2),
            bytes.fromhex(f"{common} 1a 09 4c 61 62 20 57 6f 72 6c 64 {identities} {content} c8 01 02"),
        )
