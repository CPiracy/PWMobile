"""Known wire literals and rejection checks for the synthetic descriptor audit."""

import pytest
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from protocol.audit_boundaries import audit, compare_package, encode_varint, field_vectors

Field = descriptor_pb2.FieldDescriptorProto


@pytest.mark.parametrize(
    ("number", "expected"),
    [(0, "00"), (127, "7f"), (128, "8001"), (-1, "ffffffffffffffffff01"), (-(2**31), "80808080f8ffffffff01")],
)
def test_varint(number, expected):
    assert encode_varint(number) == bytes.fromhex(expected)


@pytest.fixture
def schema():
    file = descriptor_pb2.FileDescriptorProto(name="sample.proto", package="test", syntax="proto2")
    packet = file.message_type.add(name="CG_Test")
    packet.field.add(name="children", number=1, type=Field.TYPE_MESSAGE, type_name=".test.Child", label=3)
    packet.field.add(name="counters", number=2, type=Field.TYPE_UINT32, label=3)
    child = file.message_type.add(name="Child")
    child.field.add(name="enabled", number=16, type=Field.TYPE_BOOL, label=1)
    file.message_type.add(name="GC_Empty")
    return file


def test_nested_lengths_and_duplicate_elements(schema):
    pool = descriptor_pool.DescriptorPool()
    pool.Add(schema)
    field = pool.FindMessageTypeByName("test.CG_Test").fields_by_number[1]
    [(values, expected, packed)] = field_vectors(field)
    assert [child.SerializeToString() for child in values] == [b"", b"\x80\x01\x01", b""]
    assert expected == bytes.fromhex("0a00 0a03 800101 0a00")
    assert packed is None


def test_aggregate_counts_and_packed_alternative(schema):
    report = audit(schema, {"10": "test.CG_Test", "11": "test.GC_Empty"})
    assert report["commands"] == 2
    assert report["types"] == 3
    assert report["empty_types"] == 1
    assert report["fields"] == 3
    assert report["packed_inputs"] == 1
    assert report["wire_counts"] == {"0": 2, "2": 1}


def test_missing_command_is_not_counted(schema):
    with pytest.raises(ValueError, match="registry"):
        audit(schema, {"10": "test.CG_Test"})


def test_packed_declaration_changes_the_wire_contract(schema):
    schema.message_type[0].field[1].options.packed = True
    with pytest.raises(ValueError, match="counters"):
        audit(schema, {"10": "test.CG_Test", "11": "test.GC_Empty"})


def test_compare_nested_fields_preserves_type_and_cardinality(schema):
    pool = descriptor_pool.DescriptorPool()
    pool.Add(schema)
    cls = message_factory.GetMessageClass(pool.FindMessageTypeByName("test.CG_Test"))
    schema.message_type[1].field[0].type = Field.TYPE_UINT32
    schema.message_type[0].field[1].label = 1
    schema.message_type[0].field.add(name="extra", number=4, type=Field.TYPE_BYTES, label=1)
    report = compare_package(schema, {"10": "test.CG_Test"}, {"10": {"message": "CG_Test"}}, lambda _: cls)
    assert report["compared"] == 3
    assert report["absent_from_package"] == 1
    assert report["differences"] == ["test.CG_Test.counters", "test.Child.enabled"]


def test_enum_boundaries_and_disagreement_with_packaged_values(schema):
    child = schema.message_type[1]
    field = child.field[0]
    field.type = Field.TYPE_ENUM
    field.type_name = ".test.Child.State"
    enum = child.enum_type.add(name="State")
    enum.value.add(name="FAILED", number=-1)
    enum.value.add(name="DONE", number=1)
    commands = {"10": "test.CG_Test", "11": "test.GC_Empty"}
    assert audit(schema, commands)["type_counts"]["TYPE_ENUM"] == 1
    pool = descriptor_pool.DescriptorPool()
    pool.Add(schema)
    cls = message_factory.GetMessageClass(pool.FindMessageTypeByName("test.CG_Test"))
    enum.value[0].number = 0
    report = compare_package(schema, commands, {"10": {"message": "CG_Test"}}, lambda _: cls)
    assert report["differences"] == ["test.Child.enabled"]
