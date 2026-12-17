"""Exercise required fields of reviewed models independently of the numeric catalog."""

import pytest
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

from pwm.protocol.catalog import request
from pwm.protocol.messages import message_type, varint_request


def test_incomplete_reviewed_request_is_not_a_valid_message():
    """Reject a missing child or missing required quantity in both modes while accepting explicit zero."""
    file = descriptor_pb2.FileDescriptorProto(name="sample.proto", syntax="proto2")
    inner = file.message_type.add(name="RequiredDetail")
    inner.field.add(name="quantity", number=1, type=5, label=2)
    outer = file.message_type.add(name="CG_101")
    outer.field.add(name="detail", number=1, type=11, type_name=".RequiredDetail", label=2)
    descriptor = descriptor_pool.DescriptorPool().Add(file).message_types_by_name["CG_101"]
    cls = message_factory.GetMessageClass(descriptor)
    for strict in (True, False):
        for body in (b"", cls(detail={}).SerializePartialToString()):
            assert request(101, body, registry={101: cls}, strict=strict) is None
        complete = cls(detail={"quantity": 0})
        assert request(101, complete.SerializeToString(), registry={101: cls}, strict=strict) == complete


@pytest.mark.parametrize("missing", ["operation", "card_id", "param0", "param1"])
def test_missing_required_operation_value_returns_failure(missing):
    """Reject a partial operation after clearing any required value, including a zero parameter.

    Args:
        missing: Required field removed from the otherwise valid operation.
    """
    cls = message_type("PneumaOperation")
    model = cls(operation=3, card_id=12, param0=0, param1=-1)
    assert varint_request(cls, model.SerializeToString()) == model
    model.ClearField(missing)
    assert varint_request(cls, model.SerializePartialToString()) is None
