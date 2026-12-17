"""Cross-check the diagnostic labels against the runtime Protobuf models."""

import pytest
from google.protobuf.descriptor_pb2 import FieldDescriptorProto

from pwm.game.global_game import SELF_ROLE_VIEW, STAT_FIELDS, SYNC_ATTRIBUTES, encode_attributes
from pwm.protocol.catalog import command_type


@pytest.mark.parametrize("opcode", [SELF_ROLE_VIEW, SYNC_ATTRIBUTES])
def test_attribute_report_matches_the_runtime_projection(opcode):
    """Match each attribute tag, value type and repetition rule against its runtime descriptor.

    Args:
        opcode: Nested self-view or flat attribute synchronization message.
    """
    descriptor = command_type(opcode).DESCRIPTOR
    report = STAT_FIELDS[str(opcode)]
    groups = [(report["fields"], descriptor.fields)]
    if opcode == SELF_ROLE_VIEW:
        groups = [
            (report["fields"], descriptor.fields_by_number[1].message_type.fields),
            (report["envelope_fields"], [f for f in descriptor.fields if f.number != 1]),
        ]
    for labels, fields in groups:
        assert set(labels) == {str(f.number) for f in fields}
        for field in fields:
            expected = labels[str(field.number)]["type"]
            actual = FieldDescriptorProto.Type.Name(field.type).removeprefix("TYPE_").lower()
            if field.is_repeated:
                actual = "repeated " + actual
            assert actual == expected.replace("_ATTRDATA", "message")


@pytest.mark.parametrize("opcode,tag", [(SELF_ROLE_VIEW, 198), (SYNC_ATTRIBUTES, 2)])
def test_attribute_encoding_follows_the_declared_type(opcode, tag):
    """Round-trip a stat through the descriptor selected by the update command.

    Args:
        opcode: Self-view or attribute update message.
        tag: Numeric attribute in the selected projection.
    """
    payload = encode_attributes({tag: 12}, message=opcode)
    packet = command_type(opcode).FromString(payload)
    values = packet.f1 if opcode == SELF_ROLE_VIEW else packet
    assert getattr(values, f"f{tag}") == 12
