"""Verify Global 17990 payload fixtures using the reconstructed schemas."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from grpc_tools import protoc


PROTOCOL_DIR = Path(__file__).resolve().parent


class Global17990ProtocolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Compile the checked-in schemas into an isolated descriptor pool."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "global_17990.pb"
            schemas = sorted(str(schema) for schema in PROTOCOL_DIR.glob("global_17990_*.proto"))
            status = protoc.main([
                "protoc", f"--proto_path={PROTOCOL_DIR}", f"--descriptor_set_out={path}", *schemas,
            ])
            if status:
                raise RuntimeError(f"protoc exited with status {status}")
            descriptors = descriptor_pb2.FileDescriptorSet.FromString(path.read_bytes())
        cls.pool = descriptor_pool.DescriptorPool()
        for descriptor in descriptors.file:
            cls.pool.Add(descriptor)

    def test_payload_fixtures(self):
        """Check field presence, values and serialization for each payload."""
        fixtures = json.loads((PROTOCOL_DIR / "global_17990_payloads.json").read_text(encoding="utf-8"))
        for opcode, packet in fixtures.items():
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
