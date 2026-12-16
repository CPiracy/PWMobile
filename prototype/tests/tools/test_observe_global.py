"""Structural observations must not count malformed input as a wire match."""

import json
from types import SimpleNamespace

import pytest
from google.protobuf import descriptor_pb2
from protocol.observe_global import Layouts
from protocol.observe_global import pytest_sessionfinish as write_summary


@pytest.fixture
def layouts(tmp_path):
    descriptor = descriptor_pb2.FileDescriptorSet()
    file = descriptor.file.add(name="inventory.proto", syntax="proto2")
    packet = file.message_type.add(name="CG_Request")
    packet.field.add(number=1, name="id", type=5, label=1)
    packet.field.add(number=2, name="count", type=5, label=1)
    (tmp_path / "global17990.proto.pb").write_bytes(descriptor.SerializeToString())
    (tmp_path / "global17990.json").write_text('{"100": "CG_Request"}', encoding="utf-8")
    return Layouts(tmp_path)


@pytest.mark.parametrize(
    ("direction", "number", "body", "expected"),
    [
        ("CG", 100, b"\x08\x01", "exact"),
        ("CG", 100, b"\x10\x02\x08\x01", "normalised"),
        ("CG", 100, b"\x18\x04", "unknown_fields"),
        ("CG", 100, b"\x08", "decode_error"),
        ("GC", 100, b"", "wrong_direction"),
        ("CG", 1, b"", "unmapped"),
    ],
)
def test_classification(layouts, direction, number, body, expected):
    assert layouts.classify(direction, number, body) == expected


def test_summary_excludes_failures_and_identifiers(tmp_path):
    output = tmp_path / "result.json"
    config = SimpleNamespace(
        global_passed={"success", "failed"},
        global_failed={"failed"},
        global_counts={
            "success": {("CG", 100, "exact"): 2},
            "failed": {("GC", 150, "normalised"): 1},
        },
        getoption=lambda _: output,
    )
    write_summary(SimpleNamespace(config=config), 1)
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "passed": 1,
        "excluded": 1,
        "exit_status": 1,
        "observations": {"CG:100": {"exact": 2}},
    }
