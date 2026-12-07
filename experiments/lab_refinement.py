"""Persist a single authored refinement by the item's existing GUID."""

from sqlite3 import IntegrityError

from global_inventory import MAX_BAG_GUID, consume_item_stack, load_bag
from local_rules import require


SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_item_refinements (
        guid INTEGER PRIMARY KEY CHECK (guid > 0)
    )
"""


def refinement_state(database, role, guid, rule, *, improve=False):
    """Read or raise the refinement of one owned item from zero to one.

    The saved marker belongs to the item GUID, so equipping or unequipping
    the item leaves its level intact. Commit the marker and all material
    consumption in the same caller-controlled write transaction.

    Args:
        database: SQLite connection in the caller's transaction.
        role: Current owned role record, including its level.
        guid: Identifier of the item in the backpack or equipment pack.
        rule: Authored target item, material cost and minimum level.
        improve: Whether to apply the upgrade instead of reading its state.

    Returns:
        The refinement state and changed backpack slots.

    Raises:
        local_rules.RuleError: The item or upgrade requirements are unavailable.
        IntegrityError: A material or refinement write was skipped.
    """
    require(0 < guid <= MAX_BAG_GUID, "invalid_refinement_guid", 400)
    role_id = role["id"]
    item = database.execute("""
        SELECT item_id, bound, quantity FROM global_bag WHERE character_id = ? AND guid = ?
        UNION ALL
        SELECT item_id, bound, quantity FROM global_equipment WHERE character_id = ? AND guid = ?
    """, (role_id, guid, role_id, guid)).fetchone()
    require(item is not None and tuple(item) == (rule.item_id, 1, 1), "refinement_item_unavailable", 404)
    saved = database.execute("SELECT 1 FROM lab_item_refinements WHERE guid = ?", (guid,)).fetchone()
    state = {"guid": guid, "item_id": rule.item_id, "level": int(saved is not None)}
    if saved is not None or not improve:
        return state, {}

    require(role["level"] >= rule.min_level, "refinement_level_required")
    materials = {slot: stack for slot, stack in load_bag(database, role_id).items()
                 if stack.item_id == rule.material_id}
    remaining = rule.material_quantity
    require(sum(stack.quantity for stack in materials.values()) >= remaining, "refinement_material_required")
    changes = {}
    for slot, stack in materials.items():
        consumed = min(stack.quantity, remaining)
        changes.update(consume_item_stack(database, role_id, slot, stack, consumed))
        remaining -= consumed
        if not remaining:
            break
    if database.execute("INSERT INTO lab_item_refinements (guid) VALUES (?)", (guid,)).rowcount != 1:
        raise IntegrityError("Could not save refinement")
    return state | {"level": 1}, changes
