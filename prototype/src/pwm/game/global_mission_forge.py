"""Parse native accessory and elixir training requests."""

from pwm.game.global_inventory import positive_item_integer
from pwm.protocol.catalog import field_values, single_values

CRAFTSMAN_FORGE = 12221
EQUIP_ELIXIR = 11242
ELIXIR_RESULT = 12511


def forge_request(payload, *, decoded=None):
    """Read one ordinary formula, allowing the client to opt into bound materials.

    Args:
        payload: Original message with formula, enhancements, binding and cycle count.
        decoded: Request model if already decoded by the game dispatcher.

    Returns:
        Formula ID and binding permission, or None for a different forge mode.
    """
    values = single_values(CRAFTSMAN_FORGE, payload, decoded=decoded)
    if (
        values is None
        or not positive_item_integer(values.get(1))
        or values.get(2, 0)
        or values.get(4, 0)
        or values.get(5, 0)
        or values.get(6, 1) != 1
    ):
        return None
    return values[1], bool(values.get(3, False))


def elixir_request(payload, *, decoded=None):
    """Read one selected elixir ID, permitting unused slots in the request.

    Args:
        payload: Native request containing the complete proposed set of elixir slots.
        decoded: Model from the dispatcher if already available.

    Returns:
        The selected item ID, or None for a different loadout shape.
    """
    values = field_values(EQUIP_ELIXIR, payload, decoded=decoded)
    if values is None or values.keys() != {1}:
        return None
    slots = values[1]
    if not isinstance(slots, tuple) or not 1 <= len(slots) <= 5 or any(key < -1 for key in slots):
        return None
    equipped = tuple(key for key in slots if key > 0)
    return equipped[0] if len(equipped) == 1 else None


def quest_elixir_receipt(quest, item_id):
    """Identify a saved elixir training selection.

    Args:
        quest: Configured mission that teaches this elixir.
        item_id: Inventory item selected for the quest's training slot.

    Returns:
        A stable operation ID shared by equipment, reconnect and replay.
    """
    return f"equip-elixir:{quest.mission_id}:{item_id}"
