"""Exercise distinct signed and unsigned sentinels in refinement orders."""

from pwm.game.global_inventory import BACKPACK
from pwm.game.lab_refinement import REFINE_EQUIPMENT, RefineRequest, refine_request
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import integer


def test_empty_blessing_and_no_npc_have_different_signed_types():
    """Distinguish the maximum unsigned blessing ID from the signed no-NPC sentinel."""
    order = command_type(REFINE_EQUIPMENT)(f1=BACKPACK, f2=123, f3=456, f4=2**64 - 1, f5=0, f6=0, f7=-1)
    packet = order.SerializeToString()
    assert refine_request(packet, decoded=order) == RefineRequest(BACKPACK, 123, 456, None)
    assert refine_request(packet + integer(7, -1)) is None
    order.ClearField("f7")
    assert refine_request(order.SerializeToString() + integer(7, 2**32 - 1)) is None
