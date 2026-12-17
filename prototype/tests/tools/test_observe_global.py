"""Structural observations must not count malformed input as a wire match."""

import json
from types import SimpleNamespace

import pytest
from google.protobuf import descriptor_pb2
from protocol.observe_global import Layouts, check_local_cases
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


@pytest.mark.parametrize("inbound", [False, True])
def test_summary_excludes_failures_and_identifiers(tmp_path, inbound):
    """Exclude failed tests from both the wire summary and optional variations."""
    output = tmp_path / "result.json"
    options = {"--global-audit": output}
    if inbound:
        options["--global-inbound"] = True
    config = SimpleNamespace(
        global_passed={"success", "failed"},
        global_failed={"failed"},
        global_counts={
            "success": {("CG", 100, "exact"): 2, ("profile", 12933, "packed"): 1},
            "failed": {("GC", 150, "normalised"): 1, ("other", 12933, "packed"): 3},
        },
        getoption=lambda name, default=None: options.get(name, default),
    )
    write_summary(SimpleNamespace(config=config), 1)
    expected = {
        "passed": 1,
        "excluded": 1,
        "exit_status": 1,
        "observations": {"CG:100": {"exact": 2}},
    }
    if inbound:
        expected["request_variations"] = {"profile": {"12933:packed": 1}}
    assert json.loads(output.read_text(encoding="utf-8")) == expected


def test_synthetic_cases_use_the_installed_numeric_catalog():
    """Reproduce the extra local examples without retaining named client descriptors."""
    commands = check_local_cases(Layouts())
    assert commands == [
        10051,
        10276,
        10954,
        11162,
        11251,
        11271,
        11407,
        11795,
        11847,
        11952,
        12035,
        12354,
        12433,
        12507,
        12640,
        12766,
        12878,
    ]
