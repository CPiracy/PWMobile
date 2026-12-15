"""Verify Global 17990 payload fixtures using the reconstructed schemas."""

import unittest

from google.protobuf import message_factory
from google.protobuf.message import DecodeError

from protocol.coverage_report import load_schemas, observed_fields
from protocol.examples import PACKETS


class Global17990ProtocolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Compile the checked-in schemas into an isolated descriptor pool."""
        cls.pool, _ = load_schemas()

    def test_payload_fixtures(self):
        """Check field presence, values and serialization for each payload."""
        for opcode, packet in PACKETS.items():
            descriptor = self.pool.FindMessageTypeByName(f"pwmobile.global17990.{packet['message']}")
            message_type = message_factory.GetMessageClass(descriptor)
            for name, case in packet["cases"].items():
                with self.subTest(opcode=opcode, case=name):
                    body = bytes.fromhex(" ".join(case["body_hex"]))
                    expected = message_type(**case["fields"])
                    decoded = message_type.FromString(body)
                    self.assertEqual(decoded, expected)
                    encoded = bytes.fromhex(" ".join(case.get("encoded_hex", case["body_hex"])))
                    self.assertEqual(decoded.SerializeToString(deterministic=True), encoded)

    def test_explicit_zero_and_nested_repeated_fields_count_only_when_present(self):
        """Keep zero values distinct from omitted fields, even inside repeated data."""
        cls = message_factory.GetMessageClass(
            self.pool.FindMessageTypeByName("pwmobile.global17990.MissionSyncList"))
        packet = cls(missions=[{"mission_id": 0}, {"targets": [{"state": 1}, {"parameters": [0]}]}])
        self.assertEqual(observed_fields(packet), {
            "MissionSyncList.missions", "Mission.mission_id", "Mission.targets",
            "MissionTarget.state", "MissionTarget.parameters",
        })
        self.assertEqual(observed_fields(cls()), set())

    def test_invalid_payloads_do_not_decode(self):
        """Reject truncated values and incomplete submessages in the standard codec."""
        for name, body in (("BagSort", "08 80"), ("SoloFloorAction", "12 01 80"),
                           ("SoloFloorSnapshot", "12 03 08 01"), ("GuildWarAgreement", "00")):
            with self.subTest(message=name, body=body):
                cls = message_factory.GetMessageClass(
                    self.pool.FindMessageTypeByName(f"pwmobile.global17990.{name}"))
                with self.assertRaises(DecodeError):
                    cls.FromString(bytes.fromhex(body))

    def test_unknown_optional_field_survives_without_counting_as_a_known_field(self):
        """Allow compatible additions without inflating reviewed schema coverage."""
        cls = message_factory.GetMessageClass(
            self.pool.FindMessageTypeByName("pwmobile.global17990.SoloFloorAction"))
        body = bytes.fromhex("08 00 f8 07 2a")
        packet = cls.FromString(body)
        self.assertEqual(observed_fields(packet), {"SoloFloorAction.operation"})
        self.assertEqual(packet.SerializeToString(deterministic=True), body)
