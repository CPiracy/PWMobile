"""Manage the selected tutorial character's four skill slots."""

from pwm.game.local_rules import require


SLOT_COUNT = 4
EDIT_ACTIONS = {"skill_assign", "skill_move", "skill_remove"}
ACTIONS = EDIT_ACTIONS | {"skill_use"}


def view(data):
    """Return the saved slots, or an empty panel for an older campaign.

    Args:
        data: Selected character's campaign data.

    Returns:
        The skill identifier or None in each slot, in panel order.
    """
    return data.get("skill_bar", [None] * SLOT_COUNT)


def slot_index(value):
    """Convert a client-facing slot number to the array index.

    Args:
        value: Slot number from the request.

    Returns:
        The zero-based slot index.

    Raises:
        local_rules.RuleError: The slot number is outside the panel.
    """
    require(type(value) is int and 1 <= value <= SLOT_COUNT, "invalid_skill_slot", 400)
    return value - 1


def parse_target(action, target):
    """Normalize panel arguments for campaign action receipts.

    Args:
        action: Validated action supported by the panel.
        target: JSON object with the input fields for that action.

    Returns:
        A slot index and its optional action-specific argument.

    Raises:
        local_rules.RuleError: A field is missing or invalid.
    """
    require(isinstance(target, dict), "invalid_target", 400)
    slot = slot_index(target.get("slot"))
    if action == "skill_remove":
        require(target.keys() == {"slot"}, "invalid_target", 400)
        return slot, None
    if action == "skill_move":
        require(target.keys() == {"slot", "destination"}, "invalid_target", 400)
        destination = slot_index(target["destination"])
        require(slot != destination, "invalid_skill_move", 400)
        return slot, destination
    field = "skill" if action == "skill_assign" else "monster"
    argument = target.get(field)
    require(target.keys() == {"slot", field} and isinstance(argument, str) and argument, "invalid_target", 400)
    return slot, argument


def bound_skill(data, slot):
    """Return the skill currently assigned to a populated slot.

    Args:
        data: Selected character's campaign data.
        slot: Validated zero-based slot index.

    Returns:
        The bound skill identifier.

    Raises:
        local_rules.RuleError: The slot is empty.
    """
    skill = view(data)[slot]
    require(skill is not None, "skill_slot_empty")
    return skill


def edit(data, catalogue, action, target):
    """Assign, move or remove one binding after validating the edit.

    Args:
        data: Selected character's campaign data.
        catalogue: Skills supported by this tutorial campaign.
        action: Validated panel edit action.
        target: Slot index and action-specific argument.

    Raises:
        local_rules.RuleError: The skill or slot conflicts with the current bindings.
    """
    slot, argument = target
    slots = list(view(data))
    if action == "skill_assign":
        require(argument in catalogue, "skill_not_found", 404)
        require(slots[slot] is None, "skill_slot_occupied")
        require(argument not in slots, "skill_already_bound")
        slots[slot] = argument
    else:
        skill = bound_skill(data, slot)
        if action == "skill_move":
            require(slots[argument] is None, "skill_slot_occupied")
            slots[argument] = skill
        slots[slot] = None
    data["skill_bar"] = slots
