"""Cross-check every numeric direction and preserve unknown field values."""

from collections import Counter

import pytest
from google.protobuf import message_factory
from protocol.audit_boundaries import encode_varint
from protocol.audit_routes import inventory, observed_field_index, summary, validate_observations

from pwm.protocol.catalog import COMMANDS, command_type, request, response

EXTENSION_NUMBER = 500_000_000
EXTENSION = encode_varint(EXTENSION_NUMBER << 3) + encode_varint(73)


def test_all_directions_and_extensions():
    """Check every command's direction, unknown-field policy and rejection of truncated extensions."""
    counts = Counter()
    for number, descriptor in COMMANDS.items():
        cls = command_type(number)
        direction = descriptor.name[:2]
        counts[direction] += 1
        assert descriptor.name == f"{direction}_{number}"
        assert EXTENSION_NUMBER not in descriptor.fields_by_number
        assert cls().IsInitialized()
        if direction == "CG":
            assert request(number, EXTENSION).SerializeToString() == EXTENSION, number
            assert request(number, EXTENSION, strict=True) is None, number
            assert request(number, EXTENSION[:-1]) is None, number
            with pytest.raises(ValueError):
                response(number, cls())
        else:
            assert request(number, b"") is None, number
            assert response(number, cls.FromString(EXTENSION)) == EXTENSION, number
            with pytest.raises(ValueError):
                response(number, command_type(10001 if number != 10001 else 10003)())
    assert counts == {"CG": 1454, "GC": 1628}


def test_nested_extensions_at_each_message_field():
    """Preserve unknown child fields on round trips and reject them in strict request mode."""
    for number, descriptor in COMMANDS.items():
        for field in descriptor.fields:
            child = field.message_type
            if child is None:
                continue
            assert EXTENSION_NUMBER not in child.fields_by_number
            instance = command_type(number)()
            target = getattr(instance, field.name)
            if field.is_repeated:
                target = target.add()
            target.CopyFrom(message_factory.GetMessageClass(child).FromString(EXTENSION))
            wire = instance.SerializeToString()
            if descriptor.name.startswith("CG_"):
                assert request(number, wire).SerializeToString() == wire, field.full_name
                assert request(number, wire, strict=True) is None, field.full_name
            else:
                assert response(number, command_type(number).FromString(wire)) == wire, field.full_name


def test_all_dispatch_sites_are_client_commands():
    """Match each server send site to a response check and keep response IDs out of dispatch."""
    rows = inventory()
    assert rows[10002]["route"]
    assert rows[10004]["route"]
    outgoing = {n for n, row in rows.items() if row["outbound_sites"]}
    checked = {r[k] for r in rows.values() for k in ("expected_reply", "expected_refusal") if r[k] is not None}
    checked.update(n for n, row in rows.items() if row["scenario_source"])
    assert outgoing == checked
    assert all(rows[n]["direction"] == "GC" for n in outgoing)
    totals = summary(rows)
    assert totals["GC"]["outbound_candidates"] == len(outgoing)
    assert totals["GC"]["routes"] == 0
    assert totals["CG"]["routes"] >= 202
    assert totals["CG"]["routes_without_stored_examples"] == [10002]
    assert not any(row["profile_source"] and row["cases"] for row in rows.values())
    assert all(r["route"] for r in rows.values() if r["profile_source"])
    assert totals["CG"]["fixtures"] + totals["GC"]["fixtures"] == 109
    assert rows[10769]["cases"] == {"exact": 2}
    for direction in totals.values():
        assert direction["cases"].keys() <= {"exact", "normalised"}


def test_outbound_report_requires_full_coverage_and_preserved_values():
    """Allow inter-tag reordering but fail incomplete runs, missing or extra replies and other rewrites."""
    rows = {10005: {"outbound_sites": ["created_role"]}}
    observations = {
        "GC:2": {"unmapped": 2},
        "CG:10004": {"decode_error": 1},
        "GC:10005": {"exact": 2, "field_order": 3},
    }
    report = {"passed": 1, "excluded": 0, "exit_status": 0, "observations": observations}
    assert validate_observations(rows, report) == {"exact": 2, "field_order": 3}
    for change in (
        {"excluded": 1},
        {"observations": {}},
        {"observations": observations | {"GC:10534": {"exact": 1}}},
        {"observations": {"GC:10005": {"normalised": 1}}},
    ):
        with pytest.raises(ValueError):
            validate_observations(rows, report | change)


def test_guild_exercise_remains_outside_regular_game_replies():
    """Require the two additional exercise replies only in a mixed test run."""
    core = {"GC:10005": {"exact": 3, "field_order": 1}}
    roster = {"GC:12572": {"exact": 4}}
    authority = {"GC:12526": {"exact": 5}}
    rows = {10005: {"outbound_sites": ["created_role"]}}
    report = {"passed": 1, "excluded": 0, "exit_status": 0, "observations": core | authority | roster}
    with pytest.raises(ValueError):
        validate_observations(rows, report)
    assert validate_observations(rows, report, guild_fixture=True) == {
        "exact": 3,
        "field_order": 1,
        "guild_fixture": {12526: {"exact": 5}, 12572: {"exact": 4}},
    }
    for counts in (
        core | roster,
        roster | authority,
        core | authority | {"GC:12572": {"normalised": 4}},
        core | roster | authority | {"GC:11279": {"exact": 1}},
    ):
        with pytest.raises(ValueError):
            validate_observations(rows, report | {"observations": counts}, guild_fixture=True)


def test_field_index_keeps_sources_but_counts_shared_item_fields_once():
    """Combine paths of the same item type from multiple slots and different responses."""
    report = {
        "field_paths": {
            "GC:10253": [[18, 1], [1], [1, 1], [18]],
            "GC:10408": [[3], [3, 1], [3, 5]],
            "CG:10004": [[1]],
        },
        "observations": {
            "GC:10253": {"field_order": 2},
            "GC:10408": {"exact": 5},
            "CG:10004": {"exact": 1, "decode_error": 1},
        },
    }
    assert observed_field_index(report) == {
        "CG_10004.1": [10004],
        "GC_10253.1": [10253],
        "GC_10253.18": [10253],
        "GC_10408.3": [10408],
        "Aux_234.1": [10253, 10408],
        "Aux_234.5": [10408],
    }


@pytest.mark.parametrize(
    "key,paths,verdict",
    [
        ("CG:10002", [[1]], "exact"),
        ("CG:10408", [[1]], "exact"),
        ("GC:10408", [[3]], "unknown_fields"),
        ("GC:10408", [[3, 1]], "exact"),
        ("GC:10408", [[1], [1, 2]], "exact"),
        ("GC:10408", [[3], [3, 99000]], "exact"),
        ("GC:10408", [[True]], "exact"),
        ("GC:10408", [[]], "exact"),
        ("GC:10408", [[3], [3]], "exact"),
    ],
)
def test_field_index_refuses_untrusted_evidence(key, paths, verdict):
    """Reject paths that the observer cannot emit for a stable, eligible message.

    Args:
        key: Direction and number to check.
        paths: Candidate tag sequences.
        verdict: Recorded wire outcome.
    """
    with pytest.raises(ValueError):
        observed_field_index({"field_paths": {key: paths}, "observations": {key: {verdict: 1}}})
