import pytest

from pwm.game import global_homestead as home
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import blob, integer, real


@pytest.mark.parametrize("extra", [b"", integer(1, 4), integer(8, 2), integer(3, 2)])
def test_building_save_checks_nested_fields_in_any_order(extra):
    """Preserve building coordinates when both outer and nested fields arrive out of order.

    Args:
        extra: Empty for the valid case, otherwise a duplicate or unsupported building field.
    """
    child = (
        integer(2, 14)
        + integer(1, 4)
        + integer(3, 2)
        + integer(4, 0)
        + real(5, 1.25)
        + real(6, 9.5)
        + real(7, 0)
        + extra
    )
    body = integer(2, 12) + integer(1, 5) + integer(3, 2) + blob(4, child)
    decoded = command_type(home.OPERATE_SCENE_BUILDING).FromString(body)
    result = home.requested_home_building(body, 5, 12, decoded=decoded)
    if extra:
        assert result is None
    else:
        item, position = result
        assert item[2] == 14
        assert position == (1.25, 9.5, 0.0)


def test_decoration_toggle_rejects_narrowed_flags():
    """Reject a decoration flag that would appear enabled after narrowing to 32 bits."""
    body = integer(1, 7) + integer(2, 2**32 + 1) + integer(3, 9)
    decoded = command_type(home.OPEN_DECORATION).FromString(body)
    assert home.requested_decoration_home(body, 9, decoded=decoded) is None
