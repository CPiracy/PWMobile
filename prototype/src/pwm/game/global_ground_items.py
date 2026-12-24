"""Persistent ground items and the Global pickup wire format."""

from dataclasses import dataclass
from math import dist
from random import choice
from time import time

from pwm.db import ground_items
from pwm.db.errors import IntegrityError
from pwm.db.ground_items import GROUND_DROP_SCHEMA as GROUND_DROP_SCHEMA
from pwm.db.ground_items import expire_ground_drops as expire_ground_drops
from pwm.db.ground_items import initialize_contributions as initialize_contributions
from pwm.db.ground_items import initialize_ground_drops as initialize_ground_drops
from pwm.game.global_inventory import add_items, load_bag, positive_item_integer, restore_stack, store_items
from pwm.protocol.catalog import command_type, single_values

PICKUP_ITEM = 10483
DROP_ITEM_INFO = 11292
PICKUP_RESULT = 12749
ITEM_DROP_TYPE = 1
PICKUP_RADIUS = 4.0
GROUND_OBJECT_FLOOR = 1 << 30


@dataclass(frozen=True)
class GroundDrop:
    obj_id: int
    role_id: int
    item_id: int
    bound: bool
    quantity: int
    position: tuple[float, float, float]
    party_id: int | None = None
    expires_at: float | None = None
    source_guid: int | None = None
    public_at: float | None = None
    source_npc_data_id: int | None = None

    def packet(self):
        """Place a dropped stack at its current scene position.

        Returns:
            Serialized drop notification for nearby players.
        """
        x, y, z = self.position
        return command_type(DROP_ITEM_INFO)(
            f1=self.obj_id,
            f2=self.role_id,
            f3=self.item_id,
            f4=x,
            f5=y,
            f6=z,
            f7=ITEM_DROP_TYPE,
            f8=self.quantity,
            f9=x,
            f10=y,
            f11=z,
        ).SerializeToString()


def pickup_object_id(payload, *, decoded=None):
    """Read the scene object ID from a single pickup request."""
    values = single_values(PICKUP_ITEM, payload, decoded=decoded)
    if values and values.keys() == {1} and positive_item_integer(values[1]):
        return values[1]
    return None


def record_contribution(
    database, role_id, scene, actor_id, generation, amount, *, final, contributions=None, opening_hp=0
):
    """Credit effective damage to the membership held at the time of the hit.

    On defeat, combine party members and rank solo contributors separately.
    Break ties by the first effective hit. Consume the ledger in the same
    transaction as the reward so a failed grant restores the previous scores.

    Args:
        database: World connection in the combat transaction.
        role_id: Attacking character.
        scene: Active scene and instance.
        actor_id: Stable target identifier.
        generation: Current lifetime of the target.
        amount: Damage limited to remaining health.
        final: Whether this hit ended the encounter.
        contributions: Optional list for the completed damage ledger before removal.
        opening_hp: Full health on the first hit only. Solo loot receives a quarter as a bonus.

    Returns:
        Winning character and optional party on defeat, otherwise None.
    """
    key = scene.class_id, scene.instance, actor_id, generation
    ground_items.add_contribution(database, role_id, key, amount, opening_hp // 4)
    if final:
        return ground_items.finish_contributions(database, key, contributions)
    return None


def transferable(profile, item_id):
    """Require explicit unbound pickup metadata and exclude per-instance equipment."""
    item = profile.items.get(item_id)
    return bool(item and item.pickup_bound is False and not item.bound and item_id not in profile.equipment)


def load_ground_drops(database, role_id, scene, *, obj_id=None, party=False, now=None, public_profile=None):
    """Read unexpired objects available to this recipient.

    Args:
        database: World connection.
        role_id: Current role.
        scene: Active scene.
        obj_id: Optional object filter.
        party: Select party drops instead of personal drops.
        public_profile: Current catalog if room-wide pickup is enabled.
        now: World clock, defaulting to Unix time.

    Returns:
        Visible objects ordered by object ID.
    """
    now = time() if now is None else now
    rows = ground_items.visible(database, role_id, scene, obj_id, party, now, public_profile is not None)
    return [
        GroundDrop(obj, role_id, item, bool(bound), quantity, (x, y, z), party_id, expires, source, public_at, npc)
        for obj, item, bound, quantity, x, y, z, party_id, expires, source, public_at, npc, owner in rows
        if party or owner == role_id or (public_profile and transferable(public_profile, item))
    ]


def place_ground_drop(
    database,
    role_id,
    scene,
    item_id,
    bound,
    quantity,
    position,
    *,
    party_id=None,
    expires_at=None,
    source_guid=None,
    public_at=None,
    source_npc_data_id=None,
):
    """Persist one personal or party drop in the caller's transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character that owns or places the drop.
        scene: Scene and instance where the drop is placed.
        item_id: Configured bag item.
        bound: Binding to apply on pickup.
        quantity: Number of items in the drop.
        position: Drop coordinates in the scene.
        party_id: Party whose current members can claim the shared drop.
        expires_at: Optional absolute deadline in world time.
        source_guid: Original stack identifier when dropped from the backpack.
        public_at: Optional start of open pickup for a transferable solo item.
        source_npc_data_id: Data ID of the defeated creature that dropped the item.

    Returns:
        The saved drop, or None if no positive object ID is available.

    Raises:
        IntegrityError: The drop could not be inserted.
    """
    floor = max(GROUND_OBJECT_FLOOR, role_id, max((npc.server_id for npc in scene.npcs), default=0))
    obj_id = ground_items.next_id(database, floor)
    if not positive_item_integer(obj_id):
        return None
    if bound or party_id is not None:
        public_at = None
    drop = GroundDrop(
        obj_id,
        role_id,
        item_id,
        bound,
        quantity,
        position,
        party_id=party_id,
        expires_at=expires_at,
        source_guid=source_guid,
        public_at=public_at,
        source_npc_data_id=source_npc_data_id,
    )
    ground_items.save_drop(database, scene, drop)
    return drop


def select_recipient(database, drop, positions):
    """Choose one living member of the owning party near the shared item.

    Args:
        database: Connection holding the pickup transaction.
        drop: Shared ground object.
        positions: Online role positions in the same scene instance.

    Returns:
        Selected role ID or None when no member qualifies.
    """
    members = ground_items.living_members(database, drop.party_id)
    eligible = [role for (role,) in members if role in positions and dist(positions[role], drop.position) < 100]
    return choice(eligible) if eligible else None


def claim_ground_drop(
    database, role_id, scene, position, profile, obj_id, *, kitbag_items=None, positions=None, now=None, public=False
):
    """Move a nearby eligible drop into the selected recipient's inventory.

    Assign a complete drop to Knapsack when it fits, then try the Bag.
    Only a shared grant can leave a private remainder. The original source
    must be removed in the same transaction so a retry cannot grant it twice.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character that requested the pickup.
        scene: Scene and instance currently assigned to the character.
        position: Character position used to check pickup distance.
        profile: Bag capacity and item data for the current client profile.
        obj_id: Scene object identifier of the drop.
        kitbag_items: Optional set of item IDs eligible for Knapsack.
        positions: Current room positions for a party draw, or None for free pickup.
        now: World clock at pickup, defaulting to Unix time.
        public: Whether this room supports timed sharing.

    Returns:
        The recipient, changed slots, whether they belong to Knapsack, the
        original drop and any private remainder, or None if pickup failed.

    Raises:
        IntegrityError: A stack, remainder or source change failed.
    """
    drops = load_ground_drops(
        database, role_id, scene, obj_id=obj_id, now=now, public_profile=profile if public else None
    )
    if not drops and scene.party_ground_loot:
        drops = load_ground_drops(database, role_id, scene, obj_id=obj_id, party=True, now=now)
    if not drops:
        return None
    drop = drops[0]
    if drop.item_id not in profile.items or dist(position, drop.position) > PICKUP_RADIUS:
        return None
    if drop.source_guid is not None:
        if drop.party_id is not None or not transferable(profile, drop.item_id):
            return None
        slots = restore_stack(
            database, role_id, profile, drop.item_id, drop.source_guid, drop.quantity, bound=drop.bound
        )
        if slots is None:
            return None
        ground_items.remove_drop(database, obj_id)
        return role_id, slots, False, drop, None
    picker = role_id
    if drop.party_id is not None and scene.random_party_loot:
        if not positions or picker not in positions:
            return None
        bag = load_bag(database, picker)
        limit = profile.items[drop.item_id].max_stack
        if not any(
            (stack := bag.get(slot)) is None
            or (stack.item_id == drop.item_id and stack.bound == drop.bound and stack.quantity < limit)
            for slot in range(profile.slots)
        ):
            return None
        recipient = select_recipient(database, drop, positions)
        if recipient is None:
            return None
        role_id, position = recipient, positions[recipient]
    slots = None
    if kitbag_items is not None and drop.item_id in kitbag_items:
        slots = add_items(database, role_id, profile, drop.item_id, drop.quantity, bound=drop.bound, kitbag=True)
    in_kitbag = slots is not None
    remainder = None
    if not in_kitbag:
        result = store_items(
            database, role_id, profile, drop.item_id, drop.quantity, bound=drop.bound, partial=drop.party_id is not None
        )
        if result is None and role_id == picker:
            return None
        slots, excess = result if result is not None else ({}, drop.quantity)
        if excess:
            remainder = place_ground_drop(
                database,
                role_id,
                scene,
                drop.item_id,
                drop.bound,
                excess,
                position,
                expires_at=drop.expires_at,
                source_npc_data_id=drop.source_npc_data_id,
            )
            if remainder is None:
                raise IntegrityError("Could not reserve the undelivered quantity")
    ground_items.remove_drop(database, obj_id)
    return role_id, slots, in_kitbag, drop, remainder
