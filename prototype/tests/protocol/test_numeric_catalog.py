"""Check reproducibility and numeric identity of the packaged Global codec."""

from importlib.resources import files
from pathlib import Path

import pytest
from google.protobuf import descriptor_pb2
from protocol.audit_boundaries import audit, compare_package
from protocol.compile_catalog import compile_catalog, render_catalog
from protocol.examples import PACKETS, example_body

from pwm.protocol.catalog import COMMANDS, command_type, request, response
from pwm.protocol.messages import message_type


def test_rebuild_package(tmp_path):
    source = Path(__file__).resolve().parents[3] / "experiments/protocol/catalog.proto"
    output = tmp_path / "catalog.pb"
    compile_catalog(source, output)
    assert output.read_bytes() == files("pwm.protocol").joinpath("catalog.pb").read_bytes()
    [file] = descriptor_pb2.FileDescriptorSet.FromString(output.read_bytes()).file
    assert len(file.message_type) == 3484
    assert sum(len(message.field) for message in file.message_type) == 14807
    assert set(COMMANDS) == set(range(10001, 13083))


def test_all_packaged_fields_match_wire_boundaries_and_fixtures():
    data = files("pwm.protocol").joinpath("catalog.pb").read_bytes()
    [schema] = descriptor_pb2.FileDescriptorSet.FromString(data).file
    commands = {str(number): definition.full_name for number, definition in COMMANDS.items()}
    report = audit(schema, commands)
    assert report["field_vectors"] == 75282
    assert report["packed_inputs"] == 1840
    comparison = compare_package(schema, commands, PACKETS, message_type)
    assert comparison["differences"] == []
    assert comparison["required_differences"] == [
        f"pwmobile.global17990.PneumaOperation.{field}" for field in ("card_id", "operation", "param0", "param1")
    ]
    assert comparison["absent_from_package"] == 0


def test_numeric_source_drops_names_and_unreferenced_constants():
    schema = descriptor_pb2.FileDescriptorProto(package="sample")
    message = schema.message_type.add(name="CG_Action")
    message.field.add(name="private", number=3, type=11, type_name=".sample.Hidden", label=3)
    nested = schema.message_type.add(name="Hidden")
    state = nested.enum_type.add(name="Action")
    state.value.add(name="PRIVATE", number=-1)
    state.value.add(name="OTHER", number=2)
    nested.field.add(name="details", number=1, type=14, label=1, type_name=".sample.Hidden.Action")
    output = render_catalog(schema, {"10": "sample.CG_Action"})
    assert "message CG_10" in output and "repeated Aux_1 f3 = 3;" in output
    assert " = -1;" in output and " = 2;" in output
    assert all(name not in output for name in ("sample", "Action", "private", "Hidden", "details", "PRIVATE", "OTHER"))


@pytest.mark.parametrize("number", PACKETS, ids=str)
def test_all_local_examples_use_typed_commands(number):
    packet = PACKETS[number]
    number = int(number)
    cls = command_type(number)
    for case in packet["cases"]:
        body = example_body(number, case)
        if packet["direction"] == "client_to_server":
            parsed = request(number, body)
            assert type(parsed) is cls
        else:
            parsed = cls.FromString(body)
            assert cls.FromString(response(number, parsed)) == parsed


def test_direction_and_nested_unknown_fields():
    assert request(10486, b"") is None
    assert request(0, b"") is None
    assert request(10371, b"\x32\x00") is not None
    assert request(10371, b"\x32\x03\xf8\x07\x01", strict=True) is None
    assert request(11257, b"\x08") is None
    assert request(11257, b"\x10\x01", strict=True) is None
    with pytest.raises(ValueError):
        response(10486, command_type(12599)())
    with pytest.raises(ValueError):
        response(11257, command_type(11257)())


@pytest.mark.parametrize(("number", "body"), [(11257, b"\x08\x01\x10\x03"), (10371, b"\x32\x03\xf8\x07\x01")])
def test_optional_unknown_extensions_round_trip(number, body):
    assert request(number, body).SerializeToString() == body
    assert request(number, body, strict=True) is None
