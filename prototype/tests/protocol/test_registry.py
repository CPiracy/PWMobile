"""Exercise the optional gameplay validator without client files."""

import json
from hashlib import sha256

import pytest
from google.protobuf import descriptor_pb2

from pwm.protocol import registry


@pytest.fixture
def schemas(tmp_path, monkeypatch):
    """Build a local pair of artifacts with one request and one response."""
    descriptor = descriptor_pb2.FileDescriptorSet()
    file = descriptor.file.add(name="local.proto", package="test", syntax="proto2")
    request = file.message_type.add(name="CG_TEST")
    request.field.add(name="amount", number=1, type=5, label=1)
    file.message_type.add(name="GC_TEST")
    files = {
        "global17990.proto.pb": descriptor.SerializeToString(),
        "global17990.json": json.dumps({"1": "test.CG_TEST", "2": "test.GC_TEST"}).encode(),
    }
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
        monkeypatch.setitem(registry._EXPECTED, name, sha256(data).hexdigest())
    return tmp_path


@pytest.mark.parametrize(
    ("number", "data", "expected"),
    [(1, "0801", True), (1, "1001", False), (1, "08", False), (2, "", False), (3, "", False)],
)
def test_incoming_payload(schemas, number, data, expected):
    """Reject malformed input, unknown fields, wrong directions and unmapped IDs."""
    classes = registry.load_registry(schemas)
    assert registry.valid_request(classes, number, bytes.fromhex(data)) is expected


@pytest.mark.parametrize("filename", ["global17990.proto.pb", "global17990.json"])
def test_mixed_versions(schemas, filename):
    """Reject a partial upgrade before any game frame is read."""
    (schemas / filename).write_bytes(b"other")
    with pytest.raises(ValueError, match=filename):
        registry.load_registry(schemas)


def test_prefer_complete_enum_pair(schemas, monkeypatch):
    """Do not silently fall back to the old pair after a partial enum upgrade."""
    data = (schemas / "global17990.proto.pb").read_bytes()
    (schemas / "global17990-enums.proto.pb").write_bytes(data)
    monkeypatch.setattr(registry, "_ENUM_DIGEST", sha256(data).hexdigest())
    with pytest.raises(FileNotFoundError):
        registry.load_registry(schemas)
    (schemas / "global17990-enums.json").write_bytes((schemas / "global17990.json").read_bytes())
    assert len(registry.load_registry(schemas)) == 2
