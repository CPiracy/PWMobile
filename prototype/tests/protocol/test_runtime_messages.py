"""Check the installed Global descriptors and the strict inventory boundary."""

import pytest
from protocol.coverage_report import load_schemas
from protocol.examples import PACKETS, example_body
from protocol.fixture_fields import integer

from pwm.game import global_inventory as bag
from pwm.protocol import global_wire
from pwm.protocol.messages import DESCRIPTORS, message_type


def test_installed_descriptors_match_sources(tmp_path):
    """Compile the reconstruction independently and compare the shipped descriptors."""
    target = tmp_path / "global.pb"
    load_schemas(descriptor_set=target)
    assert DESCRIPTORS == target.read_bytes()


@pytest.mark.parametrize("opcode", PACKETS, ids=str)
def test_decode_examples_from_package(opcode):
    """Decode each recorded payload with the packaged Protobuf runtime."""
    packet = PACKETS[opcode]
    cls = message_type(packet["message"])
    for case in packet["cases"]:
        message = cls.FromString(example_body(opcode, case))
        assert cls.FromString(message.SerializeToString()) == message


@pytest.mark.parametrize("tail", [integer(1, 1), integer(6, 2), bytes.fromhex("0a 00"), b"\x80"])
def test_selected_stack_rejects_invalid_fields(tail):
    """Unknown, duplicate and truncated fields must not change the selected stack."""
    assert bag.stack_request_guid(integer(1, 2) + tail) is None


def test_use_preserves_field_order_and_rejects_overflow():
    """Reject quantities that would silently narrow to one in an int32."""
    prefix = integer(2, 44) + integer(1, bag.BACKPACK)
    assert bag.item_use_arguments(prefix + integer(3, 1)) == (44, 1)
    assert bag.item_use_arguments(prefix + integer(3, 2**32 + 1)) is None


@pytest.mark.parametrize("value", [2, 255, 2**32 + 1])
def test_auto_sale_switch_rejects_non_boolean_values(value):
    """Protobuf normally converts arbitrary nonzero integers to true."""
    from pwm.game import global_auto_sell

    payload = integer(1, 0) + integer(2, value)
    assert global_auto_sell.update(None, 1, global_auto_sell.SELECT, payload) is None


def test_server_transport_does_not_export_fixture_codecs():
    """Keep independent wire fixtures out of the shipped transport."""
    helpers = {"varint", "read_varint", "scalar_fields", "integer", "blob", "real"}
    assert helpers.isdisjoint(vars(global_wire))
