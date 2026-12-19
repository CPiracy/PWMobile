"""Persist stacks and their global identity across the backpack and Knapsack."""

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    UniqueConstraint,
    bindparam,
    column,
    delete,
    func,
    insert,
    select,
    table,
    update,
)
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import (
    change_one,
    create_table,
    execute,
    execute_many,
    insert_key,
    run_ddl,
    table_exists,
    table_names,
    upsert,
)
from pwm.db.roles import Role

KITBAG_SLOTS = 40
MAX_BAG_GUID = 2**63 - 1


class StackColumns:
    """Shared slot layout for item stacks in a personal pack."""

    guid: Mapped[int] = mapped_column(primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    slot: Mapped[int]
    item_id: Mapped[int] = mapped_column(CheckConstraint("item_id BETWEEN 1 AND 2147483647"))
    bound: Mapped[int] = mapped_column(CheckConstraint("bound IN (0, 1)"))
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))


class BagStack(StackColumns, Base):
    """SQLite allocates identities for ordinary backpack grants."""

    __tablename__ = "global_bag"
    __table_args__ = (
        UniqueConstraint("character_id", "slot"),
        CheckConstraint("slot >= 0"),
        {"sqlite_autoincrement": True},
    )


class KitbagStack(StackColumns, Base):
    """Knapsack entries use previously reserved backpack IDs."""

    __tablename__ = "global_kitbag"
    __table_args__ = (
        UniqueConstraint("character_id", "slot"),
        CheckConstraint("guid > 0"),
        CheckConstraint(f"slot >= 0 AND slot < {KITBAG_SLOTS}"),
    )


class Cooldown(Base):
    """Per-character deadline for a shared item cooldown group."""

    __tablename__ = "global_bag_cooldowns"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    cooldown_id: Mapped[int] = mapped_column(primary_key=True)
    expires_at: Mapped[int]


class BagReceipt(Base):
    """Preserve the exact command and response for each character's inventory operation."""

    __tablename__ = "global_bag_split_receipts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    request_id: Mapped[str] = mapped_column(primary_key=True)
    command: Mapped[str]
    response: Mapped[str]


class FestivalExchange(Base):
    """Count exchanges separately for each run of an event."""

    __tablename__ = "global_festival_exchanges"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    run_id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(primary_key=True)
    count: Mapped[int] = mapped_column(CheckConstraint("count > 0"))


BAG_SCHEMA = create_table(BagStack)
KITBAG_SCHEMA = create_table(KitbagStack)
COOLDOWN_SCHEMA = create_table(Cooldown)
FESTIVAL_SCHEMA = create_table(FestivalExchange)
BAG_SPLIT_RECEIPTS_SCHEMA = create_table(BagReceipt)


def initialize_kitbag(database, capacity, allowed):
    """Validate persisted backpack and Knapsack rows before sharing the GUID sequence.

    Args:
        database: World startup transaction.
        capacity: First slot reserved for the Knapsack on the wire.
        allowed: Templates supported by both the Knapsack and the backpack profile.

    Raises:
        ValueError: A slot, template or GUID cannot be restored without conflict.
    """
    oversized = select(BagStack.guid).where(BagStack.slot >= capacity).limit(1)
    if execute(database, oversized).fetchone() is not None:
        raise ValueError("Knapsack cannot represent a saved backpack slot together with its own slots")
    run_ddl(database, KITBAG_SCHEMA)
    staged_ids = {item_id for (item_id,) in execute(database, select(KitbagStack.item_id).distinct())}
    if not staged_ids <= allowed:
        raise ValueError("A prepared Knapsack item is missing from its catalogue or backpack profile")
    duplicate = select(KitbagStack.guid).join(BagStack, KitbagStack.guid == BagStack.guid).limit(1)
    if execute(database, duplicate).fetchone() is not None:
        raise ValueError("A prepared Knapsack GUID still exists in the regular backpack")
    reserve_bag_guids(database)


def stack_count(database, role_id):
    """Count ordinary backpack stacks before sorting into a size-limited pack."""
    query = select(func.count()).select_from(BagStack).where(BagStack.character_id == role_id)
    return execute(database, query).fetchone()[0]


def load_receipt(database, role_id, request_id):
    """Read the recorded command and response for a request or return None."""
    statement = select(BagReceipt.command, BagReceipt.response).where(
        BagReceipt.character_id == role_id, BagReceipt.request_id == request_id
    )
    return execute(database, statement).fetchone()


def save_receipt(database, role_id, request_id, command, response):
    """Record a replay result in the transaction that performed the inventory operation."""
    statement = insert(BagReceipt).values(
        character_id=role_id, request_id=request_id, command=command, response=response
    )
    change_one(database, statement, "Could not save backpack operation receipt")


def redeem(database, role_id, run_id, item_id, limit):
    """Reserve one use of a festival offer unless the run limit was reached."""
    row = upsert(database, FestivalExchange).values(character_id=role_id, run_id=run_id, item_id=item_id, count=1)
    query = row.on_conflict_do_update(
        index_elements=[FestivalExchange.character_id, FestivalExchange.run_id, FestivalExchange.item_id],
        set_={"count": FestivalExchange.count + 1},
        where=FestivalExchange.count < limit,
    )
    return execute(database, query).rowcount == 1


def stacks(database, role_id, *, kitbag=False):
    """Read one pack in slot order for inventory planning."""
    pack = KitbagStack if kitbag else BagStack
    query = select(pack.slot, pack.item_id, pack.guid, pack.bound, pack.quantity)
    return execute(database, query.where(pack.character_id == role_id).order_by(pack.slot))


def owned_stack(database, role_id, guid):
    """Look up a backpack stack without exposing another owner's items."""
    query = select(BagStack.slot, BagStack.item_id, BagStack.bound, BagStack.quantity)
    return execute(database, query.where(BagStack.character_id == role_id, BagStack.guid == guid)).fetchone()


def occupied(database, role_id, slot):
    """Check that the destination of a backpack move is empty before writing."""
    query = select(BagStack.guid).where(BagStack.character_id == role_id, BagStack.slot == slot)
    return execute(database, query).fetchone() is not None


def move_stack(database, role_id, guid, slot):
    """Move a single stack and reject a stale identity."""
    query = update(BagStack).where(BagStack.character_id == role_id, BagStack.guid == guid).values(slot=slot)
    change_one(database, query, "Could not save the backpack stack position")


def sort_slots(database, role_id, moves, temporary_slot):
    """Stage rows above all occupied positions so the unique slot constraint always holds.

    Args:
        database: Current write transaction.
        role_id: Owner of all stacks.
        moves: Ordered destination slots and stack IDs.
        temporary_slot: First unused slot above the current pack.

    Raises:
        IntegrityError: A trigger or stale stack prevented the complete move.
    """
    query = (
        update(BagStack.__table__)
        .where(BagStack.character_id == role_id, BagStack.guid == bindparam("stack"))
        .values(slot=bindparam("target"))
    )
    stage = [{"target": temporary_slot + index, "stack": guid} for index, (_, guid) in enumerate(moves)]
    final = [{"target": slot, "stack": guid} for slot, guid in moves]
    for batch in (stage, final):
        if execute_many(database, query, batch) != len(batch):
            raise IntegrityError("Could not move all backpack stacks for sorting")


def set_quantity(database, role_id, guid, quantity, *, kitbag=False):
    """Remove a depleted stack or update its remaining count in the same pack."""
    pack = KitbagStack if kitbag else BagStack
    query = update(pack).values(quantity=quantity) if quantity else delete(pack)
    query = query.where(pack.character_id == role_id, pack.guid == guid)
    change_one(database, query, "Could not change the owned stack")


def insert_stack(database, role_id, slot, item_id, bound, quantity, *, guid=None, kitbag=False):
    """Insert a new stack or restore a previously reserved identity.

    Args:
        database: Active write transaction.
        role_id: Owner of the new stack.
        slot: Empty destination slot.
        item_id: Client catalog item identifier.
        bound: Binding state.
        quantity: Number of items.
        guid: Reserved stack ID or None to allocate one.
        kitbag: Whether to place the item in the Knapsack.

    Returns:
        The persistent stack ID.

    Raises:
        IntegrityError: The insert failed or was skipped.
    """
    pack = KitbagStack if kitbag else BagStack
    query = insert(pack).values(
        guid=guid, character_id=role_id, slot=slot, item_id=item_id, bound=bound, quantity=quantity
    )
    return insert_key(database, query, "Could not insert the owned stack")


def load_cooldowns(database, role_id, now_ms):
    """List active item cooldowns with remaining milliseconds."""
    query = (
        select(Cooldown.cooldown_id, Cooldown.expires_at - now_ms)
        .where(Cooldown.character_id == role_id, Cooldown.expires_at > now_ms)
        .order_by(Cooldown.cooldown_id)
    )
    return execute(database, query).fetchall()


def start_cooldown(database, role_id, cooldown_id, now_ms, duration):
    """Reserve the cooldown if the previous interval has already ended."""
    row = upsert(database, Cooldown).values(character_id=role_id, cooldown_id=cooldown_id, expires_at=now_ms + duration)
    query = row.on_conflict_do_update(
        index_elements=[Cooldown.character_id, Cooldown.cooldown_id],
        set_={"expires_at": row.excluded.expires_at},
        where=Cooldown.expires_at <= now_ms,
    )
    return execute(database, query).rowcount == 1


def stored_elsewhere(database, guid, *, excluding=None):
    """Check for a duplicate stack outside the source model or legacy table name."""
    excluding = getattr(excluding, "__tablename__", excluding)
    locations = {
        "global_bag",
        "global_equipment",
        "global_depot",
        "global_account_storage",
        "global_guild_storage",
        "global_kitbag",
        "global_equipped_container",
    }
    for name in (locations - {excluding}) & table_names(database):
        storage = table(name, column("guid"))
        if execute(database, select(storage.c.guid).where(storage.c.guid == guid)).fetchone():
            return True
    return False


_SEQUENCE = table("sqlite_sequence", column("name"), column("seq"))
_BAG_SEQUENCE = _SEQUENCE.c.name == BagStack.__tablename__


def reserve_bag_guids(database, count=0):
    """Reserve unique stack IDs in a write transaction, including optional Knapsack stacks."""
    last = select(_SEQUENCE.c.seq).where(_BAG_SEQUENCE).scalar_subquery()
    issued, largest = execute(database, select(last, func.max(BagStack.guid))).fetchone()
    high_water = max(issued or 0, largest or 0)
    if table_exists(database, KitbagStack.__tablename__):
        (largest,) = execute(database, select(func.max(KitbagStack.guid))).fetchone()
        high_water = max(high_water, largest or 0)
    reserved = high_water + count
    if reserved > MAX_BAG_GUID:
        return None
    if reserved:
        updated = execute(database, update(_SEQUENCE).where(_BAG_SEQUENCE).values(seq=reserved))
        if not updated.rowcount:
            execute(database, insert(_SEQUENCE).values(name=BagStack.__tablename__, seq=reserved))
    return iter(range(high_water + 1, reserved + 1))


def can_allocate_bag_guids(database, count):
    """Check whether the backpack sequence has enough identifiers left.

    Args:
        database: SQLite connection in the caller's write transaction.
        count: Number of new backpack stacks to allocate.

    Returns:
        Whether all requested identifiers fit the SQLite sequence.
    """
    query = select(_SEQUENCE.c.seq).where(_BAG_SEQUENCE, _SEQUENCE.c.seq > MAX_BAG_GUID - count)
    return execute(database, query).fetchone() is None
