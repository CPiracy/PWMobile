"""Quest-gated Pneuma collections, formations and derived bonuses."""

from collections import Counter

from pwm.db import pneuma as store
from pwm.db import roles
from pwm.db.pneuma import SCHEMA as SCHEMA
from pwm.db.pneuma import UNIVERSAL_SCHEMA as UNIVERSAL_SCHEMA
from pwm.db.pneuma import create_schema as create_schema
from pwm.db.query import table_exists
from pwm.game.global_missions import mission_is_turned_in
from pwm.protocol.catalog import command_type, single_values

MISSION = 1938
CARD_LESSON = 1939
FUNCTION = 108
MIN_LEVEL = 40
SNOWFOX_ITEM = 13000
SNOWFOX = 1
OPEN_PNEUMA = 1445
REQUEST_OPERATION = 12445
SYNC_PNEUMA = 11109
SYNC_COMBINATIONS = 10769
EQUIP, UNEQUIP = 0, 1
STAR_UP = 3
STARS_CHANGED = 2
EQUIPPED, UNEQUIPPED = 6, 7
STAR_COSTS = {2: (5, 10), 3: (20, 25, 30, 35, 40), 4: (20, 25, 30, 35, 40)}
INITIAL, ACTIVATED, SHARDS_CHANGED = 0, 3, 4
UNIVERSAL_CHANGED = 15
DUPLICATE_SHARDS = 50
DUST_PER_A_SHARD = 4
VIEW_EVASION = 102
VIEW_EVASION_MAX = 2**31 - 128
VIEW_BONUS_FIELDS = {"evasion": VIEW_EVASION, "magical_critical_resistance": 72}


def enabled(missions, bag):
    """Recognize the introduction only in a profile with its reward and unlock."""
    quest = missions.get(MISSION)
    if (
        quest is not None
        and quest.unlock_function == FUNCTION
        and quest.unlock_function_min_level == MIN_LEVEL
        and (SNOWFOX_ITEM, 1) in quest.items
        and bag is not None
        and SNOWFOX_ITEM in bag.items
    ):
        return True
    lesson = missions.get(CARD_LESSON)
    if (
        bag is None
        or lesson is None
        or lesson.item_operation is None
        or lesson.item_operation.kind != "pneuma_use"
        or lesson.pickup_prerequisite is None
        or lesson.pickup_prerequisite.pickup_mission_id != MISSION
        or lesson.unlock_function != FUNCTION
        or lesson.unlock_function_min_level != MIN_LEVEL
        or not lesson.entry_cost
    ):
        return False
    card = bag.items.get(lesson.item_operation.item_id)
    return bool(
        card and card.restore_resource == "pneuma_scroll" and card.pneuma_card == lesson.item_operation.source_id
    )


def requested_star_up(payload, *, decoded=None):
    """Read the selected card only for the observed ordinary star-up operation."""
    values = single_values(REQUEST_OPERATION, payload, decoded=decoded)
    if not values:
        return None
    card = values.get(2, 0)
    if 0 < card < 2**31 and values == {1: STAR_UP, 2: card, 3: 0, 4: -1, 5: 0}:
        return card


def star_costs(bag, card_id):
    """Resolve the same per-star costs for validation and for the upgrade transaction.

    Args:
        bag: Profile using Global item data, with grade information when available.
        card_id: Activated Pneuma card template.

    Returns:
        Shard costs in rank order, or an empty tuple when upgrades are unavailable.
    """
    if card_id == SNOWFOX:
        return STAR_COSTS[2]
    color = next(
        (
            item.pneuma_color
            for item in bag.items.values()
            if item.pneuma_card == card_id and item.pneuma_color is not None
        ),
        None,
    )
    return STAR_COSTS.get(color, ())


def star_up(database, role_id, card, costs, *, profile=None):
    """Spend the next star's dedicated shards within the caller's write transaction.

    Args:
        database: Transaction holding the role's collection and shard balance.
        role_id: Selected character who owns the card.
        card: Card template to upgrade.
        costs: Consecutive upgrade costs from the initial rank.
        profile: Optional formation profile used to preserve the card's position.

    Returns:
        Serialized rank update, or None if ownership, level, rank or funds prevent the upgrade.
    """
    if not costs or not mission_is_turned_in(database, role_id, MISSION):
        return None
    current = store.card(database, role_id, card, minimum_level=MIN_LEVEL)
    if current is None or current[1] > len(costs):
        return None
    shards, stars = current
    cost = costs[stars - 1]
    if store.star_up(database, role_id, card, stars, cost):
        return sync_cards(database, role_id, [(card, shards - cost, stars + 1)], STARS_CHANGED, profile=profile)


def can_dismantle(database, role, card):
    """Require the unlocked collection and a fully starred A card for automatic conversion."""
    return (
        role["level"] >= MIN_LEVEL
        and mission_is_turned_in(database, role["id"], MISSION)
        and (saved := store.card(database, role["id"], card)) is not None
        and saved[1] == 6
    )


def available(database, role):
    """Require both Global introduction conditions for this character."""
    return role["level"] >= MIN_LEVEL and mission_is_turned_in(database, role["id"], MISSION)


def requested_deployment(payload, *, decoded=None):
    """Read an equip or unequip request with the position fields sent by Global.

    Args:
        payload: Original command body, including explicitly supplied zero fields.
        decoded: Optional command model checked by the dispatcher.

    Returns:
        Operation, card ID, formation and slot, or None for another action or invalid fields.
    """
    values = single_values(REQUEST_OPERATION, payload, decoded=decoded)
    if not values or values.keys() not in ({1, 2, 3, 4}, {1, 2, 3, 4, 5}) or values.get(5, 0) != 0:
        return None
    operation, card, slot, formation = (values[tag] for tag in range(1, 5))
    if operation in (EQUIP, UNEQUIP) and card >= 0 and slot in range(5) and formation in range(10):
        return operation, card, formation, slot


def active_deployments(database, role_id, profile):
    """Read positions that still belong to the current formation profile.

    Args:
        database: Transaction holding the role's collection and assignments.
        role_id: Character who owns the cards.
        profile: Current open positions and card rules.

    Returns:
        The active positions keyed by formation and slot, with card ID and stars as values.
    """
    return {
        (formation, slot): (card, stars)
        for formation, slot, card, stars in store.deployments(database, role_id)
        if slot in profile.slots.get(str(formation), ()) and str(card) in profile.cards
    }


def combinations(profile, deployed, formation):
    """Resolve the complete combinations in one formation from its current members.

    Args:
        profile: Configured combination membership and bonuses.
        deployed: Card IDs and ranks indexed by their active positions.
        formation: Formation index whose members may contribute.

    Returns:
        Sorted IDs of combinations completed by cards in that formation.
    """
    members = {card for (group, _), (card, _) in deployed.items() if group == formation}
    return sorted(int(key) for key, rule in profile.combinations.items() if members.issuperset(rule.cards))


def combination_update(formation, active, added=()):
    """Encode the complete set of active combinations, including an explicit empty set.

    Args:
        formation: Address of the formation in the client.
        active: All combinations now active in the formation.
        added: Combinations newly activated by the current action.

    Returns:
        Serialized combination update for this formation.
    """
    return command_type(SYNC_COMBINATIONS)(f1=active, f2=added, f3=formation).SerializeToString()


def formation_bonuses(database, role, profile):
    """Sum rank and set effects from owned, deployed cards.

    Args:
        database: Transaction holding the role's unlock, assignments and collection.
        role: Saved character snapshot with ID and level.
        profile: Validated formation profile, or None when disabled.

    Returns:
        Bonus amounts by attribute, or None if the formation is unavailable to the role.
    """
    if profile is None or not available(database, role):
        return None
    deployed = active_deployments(database, role["id"], profile)
    bonuses = Counter()
    for card, stars in deployed.values():
        for name, ranks in profile.cards[str(card)].items():
            bonuses[name] += ranks[stars - 1]
    for formation in profile.slots:
        for combination in combinations(profile, deployed, int(formation)):
            bonuses.update(profile.combinations[str(combination)].bonuses)
    return bonuses


def role_view_bonuses(database, role, profile):
    """Project game attributes that are derived only for the private Stats view.

    Args:
        database: Transaction holding the saved assignments and ranks.
        role: Character receiving their private attributes.
        profile: Validated formation profile.

    Returns:
        Evasion and magical critical resistance bonuses indexed by their wire field.
    """
    bonuses = formation_bonuses(database, role, profile)
    return {field: bonuses[name] for name, field in VIEW_BONUS_FIELDS.items()} if bonuses is not None else {}


def update_health(database, role, profile):
    """Apply the change in maximum health while preserving all other modifiers.

    Args:
        database: Transaction holding the role's saved health and formation.
        role: Current saved role before applying the new contribution.
        profile: Enabled formation rules, or None to remove the previous contribution.

    Returns:
        Updated role attributes for live synchronization, or None when health did not change.
    """
    if role["max_hp"] is None:
        return None
    role_id = role["id"]
    previous = store.health_bonus(database, role_id)
    bonuses = formation_bonuses(database, role, profile)
    desired = bonuses["max_hp"] if bonuses is not None else 0
    base = role["max_hp"] - previous
    applied = min(desired, 2**31 - 1 - base)
    if applied != previous:
        roles.adjust_max_hp(database, role_id, applied - previous, "Could not save Pneuma maximum health")
        store.save_health_bonus(database, role_id, applied)
        maximum = base + applied
        return dict(role, hp=min(role["hp"], maximum), max_hp=maximum)


def restore_formations(database, profile, bag):
    """Validate configured ranks and restore health under the current startup profile.

    Args:
        database: Startup transaction after collection storage has been initialized.
        profile: Current formation profile, or None to remove earlier health contributions.
        bag: Active inventory profile used to resolve each card's upgrade limit.

    Raises:
        ValueError: A configured attribute lacks a reachable or already earned rank.
        sqlite3.IntegrityError: A required health update was rejected by storage.
    """
    if profile is not None:
        highest = store.highest_stars(database, [int(key) for key in profile.cards])
        for key, attributes in profile.cards.items():
            card = int(key)
            required = max(highest.get(card, 1), len(star_costs(bag, card)) + 1)
            for name, ranks in attributes.items():
                if len(ranks) < required:
                    raise ValueError(f"Pneuma card {card} requires {name} through star {required}")
        store.create_formation_schema(database)
    elif not table_exists(database, store.HealthBonus):
        return
    for role in list(store.health_roles(database, include_deployments=profile is not None)):
        update_health(database, role, profile)


def change_deployment(database, role, profile, change):
    """Store a valid placement and derive both client updates in the caller's transaction.

    Args:
        database: Write transaction for assignments and owned cards.
        role: Selected, authenticated character.
        profile: Open positions, card rules and combination membership.
        change: Operation, card ID, formation and slot validated by the request decoder.

    Returns:
        Opcode and body pairs for the collection and combination, or None for a refused change.

    Raises:
        sqlite3.IntegrityError: Storage refused an assignment change.
    """
    operation, card, formation, slot = change
    if slot not in profile.slots.get(str(formation), ()) or not available(database, role):
        return None
    role_id = role["id"]
    deployed = active_deployments(database, role_id, profile)
    current = deployed.get((formation, slot), (None, None))[0]
    if operation == EQUIP:
        if str(card) not in profile.cards or not store.card(database, role_id, card):
            return None
        saved = next(
            ((group, index) for group, index, item, _ in store.deployments(database, role_id) if item == card), None
        )
        if saved is not None:
            if saved in deployed:
                return None
            store.save_deployment(database, role_id, *saved, card_id=None)
        replacement = card
    else:
        if current is None or card not in (0, current):
            return None
        replacement = None
    previous = set(combinations(profile, deployed, formation))
    store.save_deployment(database, role_id, formation, slot, replacement)
    deployed = active_deployments(database, role_id, profile)
    active = combinations(profile, deployed, formation)
    records = [row for row in store.cards(database, role_id) if row[0] in (current, replacement)]
    return (
        (
            SYNC_PNEUMA,
            sync_cards(
                database, role_id, records, EQUIPPED if replacement else UNEQUIPPED, profile=profile, deployed=deployed
            ),
        ),
        (SYNC_COMBINATIONS, combination_update(formation, active, [key for key in active if key not in previous])),
    )


def sync_cards(database, role_id, records, kind, *, profile=None, counts=(), deployed=None):
    """Encode collection rows without clearing unrelated slots on an ordinary card update.

    Args:
        database: Transaction holding the role's latest formation.
        role_id: Character who owns the collection.
        records: Card ID, shard count and rank of each row to publish.
        kind: Native synchronization type.
        profile: Optional formation profile for open positions.
        counts: Optional balance vector for grade-wide shards.
        deployed: Optional position snapshot already read in the current transaction.

    Returns:
        Serialized collection update with each published card's current position.
    """
    fields = {"f3": kind, "f9": counts}
    positions = {}
    if profile is not None:
        fields["f2"] = sorted(
            int(formation) * 100 + slot for formation, slots in profile.slots.items() for slot in slots
        )
        fields["f4"] = sorted(map(int, profile.slots))
        active = active_deployments(database, role_id, profile) if deployed is None else deployed
        positions = {card: position for position, (card, _) in active.items()}
    fields["f1"] = [card_record(card, shards, stars, positions.get(card, (-1, -1))) for card, shards, stars in records]
    return command_type(SYNC_PNEUMA)(**fields).SerializeToString()


def card_record(card_id, shards, stars, position=(-1, -1)):
    """Encode a card's collection rank and optional formation position."""
    formation, slot = position
    return {"f1": card_id, "f2": stars, "f3": 1, "f4": shards, "f5": 0, "f6": slot, "f7": True, "f9": formation}


def snapshot(database, role, profile):
    """Restore the collection and each configured formation after scene entry.

    Args:
        database: Read transaction holding the saved collection and positions.
        role: Selected character entering a scene.
        profile: Optional formation profile.

    Yields:
        Opcode and body pairs for the collection and each formation's active combinations.
    """
    if update := card_update(database, role, profile=profile):
        yield SYNC_PNEUMA, update
        if profile is not None:
            deployed = active_deployments(database, role["id"], profile)
            for formation in sorted(map(int, profile.slots)):
                yield SYNC_COMBINATIONS, combination_update(formation, combinations(profile, deployed, formation))


def universal_counts(database, role_id):
    """Encode the balance vector in grade order, including empty grades."""
    counts = store.universal(database, role_id)
    return [counts.get(grade, 0) for grade in range(5)] if counts else []


def card_update(database, role, card_id=None, *, acquire=False, add_shards=0, grade=None, profile=None):
    """Restore the collection or update one owned card in the caller's transaction."""
    role_id = role["id"]
    if not available(database, role):
        return None
    if grade is not None:
        if grade not in (2, 3) or card_id is not None or acquire or add_shards <= 0:
            return None
        store.deposit(database, role_id, grade, add_shards)
        return command_type(SYNC_PNEUMA)(
            f3=UNIVERSAL_CHANGED, f9=universal_counts(database, role_id)
        ).SerializeToString()
    if card_id is None:
        if acquire or add_shards:
            return None
        records = list(store.cards(database, role_id))
        counts = universal_counts(database, role_id)
        return (
            sync_cards(database, role_id, records, INITIAL, counts=counts, profile=profile)
            if records or counts or profile is not None
            else None
        )
    row = store.card(database, role_id, card_id)
    if row is None:
        if not acquire:
            return None
        store.activate(database, role_id, card_id)
        kind, shards, stars = ACTIVATED, 0, 1
    else:
        stars = row[1]
        shards = row[0] + (DUPLICATE_SHARDS if acquire else add_shards)
        store.save_shards(database, role_id, card_id, shards)
        kind = SHARDS_CHANGED
    return sync_cards(database, role_id, [(card_id, shards, stars)], kind, profile=profile)
