"""Preserve slot sentinels and the ordering of paired charm materials."""

from pwm.game import global_fate_charms as charms
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import integer


def test_charm_auto_slot_uses_signed_minus_one():
    message = command_type(charms.CHANGE_SLOT)(f1=0, f2=123, f3=1, f4=-1)
    packet = message.SerializeToString()
    action = charms.native_action(charms.CHANGE_SLOT, packet, decoded=message)
    assert action == charms.NativeAction("equip", 123, 1)
    assert charms.native_action(charms.CHANGE_SLOT, packet + integer(4, -1)) is None


def test_charm_materials_keep_order_when_fields_are_interleaved():
    packet = integer(1, 11) + integer(2, 7) + integer(3, 3) + integer(2, 4) + integer(3, 6)
    message = command_type(charms.UPGRADE_ITEM).FromString(packet)
    action = charms.native_action(charms.UPGRADE_ITEM, packet, decoded=message)
    assert action.materials == ((7, 3), (4, 6))
    assert charms.native_action(charms.UPGRADE_ITEM, packet + integer(3, 4)) is None
    assert charms.native_action(charms.UPGRADE_ITEM, packet + integer(1, 11)) is None
