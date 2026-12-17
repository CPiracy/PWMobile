"""Cross-check every numeric direction and preserve unknown field values."""

from collections import Counter

import pytest
from google.protobuf import message_factory
from protocol.audit_boundaries import encode_varint
from protocol.audit_routes import inventory, summary

from pwm.protocol.catalog import COMMANDS, command_type, request, response

EXTENSION_NUMBER = 500_000_000
EXTENSION = encode_varint(EXTENSION_NUMBER << 3) + encode_varint(73)


def test_all_directions_and_extensions():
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
    rows = inventory()
    assert rows[10002]["route"]
    assert rows[10004]["route"]
    totals = summary(rows)
    assert totals["GC"]["routes"] == 0
    assert totals["CG"]["routes"] >= 202
    assert totals["CG"]["routes_without_stored_examples"] == [10002]
    assert not any(row["profile_source"] and row["cases"] for row in rows.values())
    assert all(r["route"] for r in rows.values() if r["profile_source"])
    assert totals["CG"]["fixtures"] + totals["GC"]["fixtures"] == 108
    for direction in totals.values():
        assert direction["cases"].keys() <= {"exact", "normalised"}
