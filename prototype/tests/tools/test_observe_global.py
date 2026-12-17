"""Structural observations must not count malformed input as a wire match."""

import json
from types import SimpleNamespace

import pytest
from google.protobuf import descriptor_pb2
from protocol import observe_global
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


def observer_config(options):
    """Initialize the observer with the same counters as a regular pytest run.

    Args:
        options: Enabled command-line options and the output path.

    Returns:
        A local configuration initialized by the plugin.
    """
    config = SimpleNamespace(option=SimpleNamespace(), getoption=lambda name, default=None: options.get(name, default))
    observe_global.pytest_configure(config)
    return config


@pytest.mark.parametrize("inbound", [False, True])
def test_summary_excludes_failures_and_identifiers(tmp_path, inbound):
    """Exclude failed tests from both the wire summary and optional variations.

    Args:
        tmp_path: Temporary report directory.
        inbound: Include the request variation summary.
    """
    output = tmp_path / "result.json"
    options = {"--global-audit": output}
    if inbound:
        options["--global-inbound"] = True
    config = observer_config(options)
    config.global_passed.update({"success", "failed"})
    config.global_failed.add("failed")
    config.global_counts["success"].update({("CG", 100, "exact"): 2, ("profile", 12933, "packed"): 1})
    config.global_counts["failed"].update({("GC", 150, "normalised"): 1, ("other", 12933, "packed"): 3})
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


def test_field_report_uses_tag_paths_not_values():
    """Include explicit zero, repeated fields and nested tags only for matching payloads."""
    layouts = Layouts(report_order=True)
    paths = set()
    nested = layouts.types[12507](f1={"f11": 85254}, f3=0)
    assert layouts.classify("GC", 12507, nested.SerializeToString(), paths=paths) == "exact"
    assert layouts.classify("CG", 12933, b"\x10\x02\x08\x01\x10\x03", paths=paths) == "field_order"
    assert paths == {
        ("GC", 12507, (1,)),
        ("GC", 12507, (1, 11)),
        ("GC", 12507, (3,)),
        ("CG", 12933, (1,)),
        ("CG", 12933, (2,)),
    }


def test_field_report_skips_login_and_unstable_bodies():
    """Exclude login, malformed bytes, extensions and normalized requests."""
    layouts = Layouts(report_order=True)
    paths = set()
    login = layouts.types[10002](f6="fixture")
    assert layouts.classify("CG", 10002, login.SerializeToString(), paths=paths) == "exact"
    assert layouts.classify("CG", 12933, b"\x08", paths=paths) == "decode_error"
    assert layouts.classify("CG", 12933, b"\x08\x01\x18\x01", paths=paths) == "unknown_fields"
    assert layouts.classify("CG", 12933, b"\x08\x01\x08\x02", paths=paths) == "normalised"
    assert not paths


def test_field_report_combines_only_passed_cases(tmp_path):
    """Report each numeric path once, with no case names or refused results.

    Args:
        tmp_path: Temporary report directory.
    """
    output = tmp_path / "report.json"
    config = observer_config({"--global-audit": output, "--global-fields": True})
    config.global_passed.update({"first", "second", "failed"})
    config.global_failed.add("failed")
    for name in config.global_passed:
        config.global_counts[name]["GC", 12507, "exact"] = 1
    config.global_fields["first"].update({("GC", 12507, (1,)), ("GC", 12507, (1, 11))})
    config.global_fields["second"].update({("GC", 12507, (1,)), ("GC", 12507, (3,))})
    config.global_fields["failed"].add(("GC", 12507, (4,)))
    write_summary(SimpleNamespace(config=config), 1)
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["field_paths"] == {"GC:12507": [[1], [1, 11], [3]]}
    assert report["passed"] == 2 and report["excluded"] == 1
