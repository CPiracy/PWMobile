"""Persist the authored refinement rank by the item's existing GUID."""

import json
from dataclasses import dataclass

from pwm.db import refinement
from pwm.db.inventory import load_receipt, save_receipt
from pwm.db.refinement import SCHEMA as SCHEMA
from pwm.db.refinement import create_refinement_schema as create_refinement_schema
from pwm.db.refinement import refinement_levels as refinement_levels
from pwm.game.global_equipment import EQUIPMENT_PACK
from pwm.game.global_inventory import BACKPACK, MAX_BAG_GUID, Stack, consume_item_stack, load_bag, positive_item_integer
from pwm.game.local_rules import RuleError, require
from pwm.protocol.catalog import single_values

REFINE_EQUIPMENT = 10180
REFINE_RESULT = 10171
INHERIT_REFINEMENT = 12392
UNSPECIFIED_SELECTION = 2**64 - 1


@dataclass(frozen=True)
class RefineRequest:
    pack: int
    guid: int
    material_guid: int
    npc_id: int | None


def refine_request(payload, *, decoded=None):
    """Decode a basic refinement request and its optional NPC selection.

    The authored rule covers a player refining their own item with a selected
    material stack. The Bag route sends -1 for the NPC. Auto Refine also
    uses -1 for an empty blessing selection. A selected blessing or
    delegated operation is outside this route.

    Args:
        payload: Protobuf fields from the client request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested item, material and NPC, or None for an unsupported form.
    """
    values = single_values(REFINE_EQUIPMENT, payload, decoded=decoded)
    if not values:
        return None
    npc_id = values.get(7)
    if (
        values.get(1) not in (BACKPACK, EQUIPMENT_PACK)
        or not all(0 < values.get(tag, 0) <= MAX_BAG_GUID for tag in (2, 3))
        or values.get(4, 0) not in (0, UNSPECIFIED_SELECTION)
        or any(values.get(tag, 0) for tag in (5, 6))
        or (npc_id != -1 and not positive_item_integer(npc_id))
    ):
        return None
    return RefineRequest(values[1], values[2], values[3], None if npc_id == -1 else npc_id)


def inherit_request(payload, *, decoded=None):
    """Read the supported backpack-to-backpack inheritance request.

    The wire form identifies the destination first. The local profile only
    supports the basic route without a request to cover a material shortfall.

    Args:
        payload: Protobuf fields from the client request.
        decoded: Optional request model from the dispatcher.
    Returns:
        Source and destination GUIDs, or None for an unsupported form.
    """
    values = single_values(INHERIT_REFINEMENT, payload, decoded=decoded)
    if not values:
        return None
    destination, source = values.get(2, 0), values.get(3, 0)
    if (
        values.get(1) == BACKPACK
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
        The catalog item ID and rank saved on the destination item.
    Raises:
        local_rules.RuleError: The items or ranks are ineligible.
        IntegrityError: The rank write was skipped.
    """
    item = refinement.owned_item(database, role_id, destination_guid, BACKPACK, EQUIPMENT_PACK)
    require(item is not None and item[2] in rule.eligible_item_ids, "refinement_item_unavailable", 404)
    item_id = item[2]
    ranks = refinement.transfer_candidates(database, role_id, item_id, source_guid, destination_guid)
    require(ranks.keys() == {source_guid, destination_guid}, "refinement_item_unavailable", 404)
    level = ranks[source_guid]
    require(level is not None, "refinement_source_unranked")
    require(ranks[destination_guid] is None, "refinement_destination_ranked")

    refinement.move_rank(database, source_guid, destination_guid)
    return item_id, level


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
    receipt = load_receipt(database, role_id, key)
    if receipt is not None:
        require(receipt[0] == command, "request_id_reused")
        return json.loads(receipt[1])

    item_id, level = move_refinement(database, role_id, source_guid, destination_guid, rule)
    result = {"source_guid": source_guid, "destination_guid": destination_guid, "item_id": item_id, "level": level}
    save_receipt(database, role_id, key, command, json.dumps(result))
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
        as a pack ID, slot, stack and prior rank, or None if no upgrade was made.

    Raises:
        local_rules.RuleError: The item or upgrade requirements are unavailable.
        IntegrityError: A material or refinement write was skipped.
    """
    require(0 < guid <= MAX_BAG_GUID, "invalid_refinement_guid", 400)
    role_id = role["id"]
    item = refinement.owned_item(database, role_id, guid, BACKPACK, EQUIPMENT_PACK)
    require(
        item is not None and item[2] in rule.eligible_item_ids and tuple(item)[3:5] == (1, 1),
        "refinement_item_unavailable",
        404,
    )
    pack, target_slot, item_id, bound, quantity, rank = item
    if request is not None:
        require(pack == request.pack, "refinement_item_unavailable", 404)
    level = rank or 0
    state = {"guid": guid, "item_id": item_id, "level": level}
    steps = rule.steps_for(item_id)
    if not improve or level >= len(steps):
        return state, {}, None

    step = steps[level]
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
    refinement.save_next_level(database, guid, level)
    return (
        state | {"level": level + 1},
        changes,
        (pack, target_slot, Stack(item_id, guid, bool(bound), quantity), level),
    )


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
    receipt = load_receipt(database, role_id, key)
    if receipt is not None:
        require(receipt[0] == command, "request_id_reused")
        return json.loads(receipt[1]), {}, None

    require(rule.allow_auto, "refinement_auto_unavailable", 404)
    require(
        1 <= target_level <= max(len(rule.steps_for(key)) for key in rule.eligible_item_ids),
        "invalid_refinement_target_level",
        400,
    )
    state, changes, upgraded = refinement_state(database, role, guid, rule)
    require(target_level <= len(rule.steps_for(state["item_id"])), "invalid_refinement_target_level", 400)
    previous_level = state["level"]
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
    if upgraded is not None:
        upgraded = (*upgraded[:3], previous_level)
    save_receipt(database, role_id, key, command, json.dumps(result))
    return result, changes, upgraded
