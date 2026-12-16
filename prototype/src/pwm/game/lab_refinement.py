"""Persist the authored refinement rank by the item's existing GUID."""

import json
from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_equipment import EQUIPMENT_PACK
from pwm.game.global_inventory import BACKPACK, MAX_BAG_GUID, Stack, consume_item_stack, load_bag, positive_item_integer
from pwm.game.local_rules import RuleError, require
from pwm.protocol.global_wire import scalar_fields

REFINE_EQUIPMENT = 10180
REFINE_RESULT = 10171
INHERIT_REFINEMENT = 12392
UNSPECIFIED_SELECTION = 2**64 - 1
SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_item_refinements (
        guid INTEGER PRIMARY KEY CHECK (guid > 0),
        level INTEGER NOT NULL DEFAULT 1 CHECK (level > 0)
    )
"""


@dataclass(frozen=True)
class RefineRequest:
    pack: int
    guid: int
    material_guid: int
    npc_id: int | None


def create_refinement_schema(database):
    """Initialize persistence and migrate existing GUID markers to rank one.

    Args:
        database: SQLite connection in the caller's write transaction.
    """
    database.execute(SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(lab_item_refinements)")}
    if "level" not in columns:
        database.execute(
            "ALTER TABLE lab_item_refinements ADD COLUMN level INTEGER NOT NULL DEFAULT 1 CHECK (level > 0)"
        )


def refine_request(payload):
    """Decode a basic refinement request and its optional NPC selection.

    The authored rule covers a player refining their own item with a selected
    material stack. The Bag route sends -1 for the NPC. Auto Refine also
    uses -1 for an empty blessing selection. A selected blessing or
    delegated operation is outside this route.

    Args:
        payload: Protobuf fields from the client request.

    Returns:
        The requested item, material and NPC, or None for an unsupported form.
    """
    try:
        fields = list(scalar_fields(payload, wire_types=dict.fromkeys(range(1, 8), 0)))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    npc_id = values.get(7)
    if (
        len(values) != len(fields)
        or values.get(1) not in (BACKPACK, EQUIPMENT_PACK)
        or not all(0 < values.get(tag, 0) <= MAX_BAG_GUID for tag in (2, 3))
        or values.get(4, 0) not in (0, UNSPECIFIED_SELECTION)
        or any(values.get(tag, 0) for tag in (5, 6))
        or (npc_id != UNSPECIFIED_SELECTION and not positive_item_integer(npc_id))
    ):
        return None
    return RefineRequest(values[1], values[2], values[3], None if npc_id == UNSPECIFIED_SELECTION else npc_id)


def refinement_levels(database, role_id, item_id):
    """Find refined instances of the configured item in the role's two packs.

    Args:
        database: Connection with the refinement table enabled.
        role_id: Owner of the items being published.
        item_id: Configured refinement target item ID.

    Returns:
        The saved rank by GUID for each owned, bound single item.
    """
    return dict(
        database.execute(
            """
        SELECT guid, level FROM global_bag JOIN lab_item_refinements USING (guid)
        WHERE character_id = :role_id AND item_id = :item_id AND bound = 1 AND quantity = 1
        UNION ALL
        SELECT guid, level FROM global_equipment JOIN lab_item_refinements USING (guid)
        WHERE character_id = :role_id AND item_id = :item_id AND bound = 1 AND quantity = 1
    """,
            {"role_id": role_id, "item_id": item_id},
        )
    )


def inherit_request(payload):
    """Read the supported backpack-to-backpack inheritance request.

    The wire form identifies the destination first. The local profile only
    supports the basic route without a request to cover a material shortfall.

    Args:
        payload: Protobuf fields from the client request.
    Returns:
        Source and destination GUIDs, or None for an unsupported form.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    destination, source = values.get(2, 0), values.get(3, 0)
    if (
        len(fields) == len(values)
        and values.get(1) == BACKPACK
        and values.get(4, 0) == 0
        and 0 < source <= MAX_BAG_GUID
        and 0 < destination <= MAX_BAG_GUID
        and source != destination
    ):
        return source, destination


def move_refinement(database, role_id, source_guid, destination_guid, rule):
    """Move a rank between two eligible backpack items of the same role.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Authorized owner of the source and destination.
        source_guid: GUID of the ranked item.
        destination_guid: GUID of the distinct unranked item.
        rule: Authored refinement profile supplying the eligible item ID.
    Returns:
        The rank saved on the destination item.
    Raises:
        local_rules.RuleError: The items or ranks are ineligible.
        IntegrityError: The rank write was skipped.
    """
    ranks = dict(
        database.execute(
            """
        SELECT guid, level FROM global_bag LEFT JOIN lab_item_refinements USING (guid)
        WHERE character_id = ? AND item_id = ? AND bound = 1 AND quantity = 1 AND guid IN (?, ?)
    """,
            (role_id, rule.item_id, source_guid, destination_guid),
        )
    )
    require(ranks.keys() == {source_guid, destination_guid}, "refinement_item_unavailable", 404)
    level = ranks[source_guid]
    require(level is not None, "refinement_source_unranked")
    require(ranks[destination_guid] is None, "refinement_destination_ranked")

    moved = database.execute(
        "UPDATE lab_item_refinements SET guid = ? WHERE guid = ?",
        (destination_guid, source_guid),
    )
    if moved.rowcount != 1:
        raise IntegrityError("Could not move refinement")
    return level


def transfer_refinement(database, role_id, source_guid, destination_guid, rule, request_id):
    """Move a saved rank and record the result in the caller's write transaction.

    Prefix the key with a separator outside the public request ID alphabet so
    the existing backpack receipt table can also replay transfers independently
    of moves and splits.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Authorized owner of the source and destination.
        source_guid: Validated GUID of the ranked backpack item.
        destination_guid: Validated GUID of the distinct unranked backpack item.
        rule: Authored refinement rule supplying the eligible item ID.
        request_id: Client key used to replay the outcome for this role.

    Returns:
        The original receipt, including both item GUIDs and the moved rank.
    Raises:
        local_rules.RuleError: The items, ranks, or replay request are invalid.
        IntegrityError: A rank or receipt write was skipped.
    """
    key = f"refinement:{request_id}"
    command = json.dumps([source_guid, destination_guid])
    receipt = database.execute(
        """
        SELECT command, response FROM global_bag_split_receipts WHERE character_id = ? AND request_id = ?
    """,
        (role_id, key),
    ).fetchone()
    if receipt is not None:
        require(receipt[0] == command, "request_id_reused")
        return json.loads(receipt[1])

    level = move_refinement(database, role_id, source_guid, destination_guid, rule)
    result = {"source_guid": source_guid, "destination_guid": destination_guid, "item_id": rule.item_id, "level": level}
    recorded = database.execute(
        """
        INSERT INTO global_bag_split_receipts (character_id, request_id, command, response)
        VALUES (?, ?, ?, ?)
    """,
        (role_id, key, command, json.dumps(result)),
    )
    if recorded.rowcount != 1:
        raise IntegrityError("Could not save refinement transfer receipt")
    return result


def refinement_state(database, role, guid, rule, *, improve=False, request=None):
    """Read or raise the refinement of one owned item by one authored rank.

    The saved rank belongs to the item GUID, so equipping or unequipping
    the item leaves its level intact. Commit the rank and all material
    consumption in the same caller-controlled write transaction.

    Args:
        database: SQLite connection in the caller's transaction.
        role: Current owned role record, including its level.
        guid: Identifier of the item in the backpack or equipment pack.
        rule: Authored target item, material and requirements by rank.
        improve: Whether to apply the upgrade instead of reading its state.
        request: Optional native request identifying the pack and material stack.

    Returns:
        The refinement state, changed material slots, and newly upgraded item
        as a pack ID, slot, and stack tuple, or None if no upgrade was made.

    Raises:
        local_rules.RuleError: The item or upgrade requirements are unavailable.
        IntegrityError: A material or refinement write was skipped.
    """
    require(0 < guid <= MAX_BAG_GUID, "invalid_refinement_guid", 400)
    role_id = role["id"]
    item = database.execute(
        """
        SELECT ?, slot, item_id, bound, quantity FROM global_bag WHERE character_id = ? AND guid = ?
        UNION ALL
        SELECT ?, slot, item_id, bound, quantity FROM global_equipment WHERE character_id = ? AND guid = ?
    """,
        (BACKPACK, role_id, guid, EQUIPMENT_PACK, role_id, guid),
    ).fetchone()
    require(item is not None and tuple(item)[2:] == (rule.item_id, 1, 1), "refinement_item_unavailable", 404)
    if request is not None:
        require(item[0] == request.pack, "refinement_item_unavailable", 404)
    saved = database.execute("SELECT level FROM lab_item_refinements WHERE guid = ?", (guid,)).fetchone()
    level = saved[0] if saved is not None else 0
    state = {"guid": guid, "item_id": rule.item_id, "level": level}
    if not improve or level >= 1 + len(rule.ladder):
        return state, {}, None

    step = rule.ladder[level - 1] if level else rule
    require(role["level"] >= step.min_level, "refinement_level_required")
    materials = {
        slot: stack
        for slot, stack in load_bag(database, role_id).items()
        if stack.item_id == rule.material_id and (request is None or stack.guid == request.material_guid)
    }
    remaining = step.material_quantity
    require(sum(stack.quantity for stack in materials.values()) >= remaining, "refinement_material_required")
    changes = {}
    for slot, stack in materials.items():
        consumed = min(stack.quantity, remaining)
        changes.update(consume_item_stack(database, role_id, slot, stack, consumed))
        remaining -= consumed
        if not remaining:
            break
    if level:
        write = database.execute("UPDATE lab_item_refinements SET level = ? WHERE guid = ?", (level + 1, guid))
    else:
        write = database.execute("INSERT INTO lab_item_refinements (guid, level) VALUES (?, 1)", (guid,))
    if write.rowcount != 1:
        raise IntegrityError("Could not save refinement")
    pack, slot, item_id, bound, quantity = item
    return state | {"level": level + 1}, changes, (pack, slot, Stack(item_id, guid, bool(bound), quantity))


def refine_automatically(database, role, guid, rule, target_level, request_id):
    """Apply consecutive eligible ranks and save one receipt in the write transaction.

    Eligibility checks precede each rank's writes. A role level or material
    refusal ends the order, while a storage failure rolls back the entire order.

    Args:
        database: SQLite connection in the caller's write transaction.
        role: Current owned role record, including its level.
        guid: Identifier of the item to refine.
        rule: Authored refinement rule with its auto opt-in and ladder.
        target_level: Maximum item rank requested by the caller.
        request_id: Role-scoped key for replaying this order.

    Returns:
        The receipt, changed material slots, and the final upgraded item if any.

    Raises:
        RuleError: The order, item, or replay request is invalid.
        IntegrityError: A rank, material, or receipt write was skipped.
    """
    role_id = role["id"]
    key = f"refinement-auto:{request_id}"
    command = json.dumps([guid, target_level])
    receipt = database.execute(
        """
        SELECT command, response FROM global_bag_split_receipts WHERE character_id = ? AND request_id = ?
    """,
        (role_id, key),
    ).fetchone()
    if receipt is not None:
        require(receipt[0] == command, "request_id_reused")
        return json.loads(receipt[1]), {}, None

    require(rule.allow_auto, "refinement_auto_unavailable", 404)
    require(1 <= target_level <= 1 + len(rule.ladder), "invalid_refinement_target_level", 400)
    state, changes, upgraded = refinement_state(database, role, guid, rule)
    reason = "target_reached"
    while state["level"] < target_level:
        try:
            state, consumed, upgraded = refinement_state(database, role, guid, rule, improve=True)
        except RuleError as error:
            reason = str(error)
            if reason not in ("refinement_level_required", "refinement_material_required"):
                raise
            break
        changes.update(consumed)

    result = state | {"target_level": target_level, "stop_reason": reason}
    recorded = database.execute(
        """
        INSERT INTO global_bag_split_receipts (character_id, request_id, command, response)
        VALUES (?, ?, ?, ?)
    """,
        (role_id, key, command, json.dumps(result)),
    )
    if recorded.rowcount != 1:
        raise IntegrityError("Could not save auto refinement receipt")
    return result, changes, upgraded
