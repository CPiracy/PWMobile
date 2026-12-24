"""Store ground items and rank damage contributions by target generation."""

from sqlalchemy import (
    REAL,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    case,
    column,
    delete,
    func,
    insert,
    literal_column,
    select,
    table,
)
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import Grouping
from sqlalchemy.sql.functions import coalesce

from pwm.db.accounts import Base
from pwm.db.combat import SharedSpawn
from pwm.db.party import Member, Party
from pwm.db.query import (
    add_column,
    change_one,
    create_index,
    create_table,
    execute,
    partial_index,
    run_ddl,
    table_columns,
    upsert,
)
from pwm.db.roles import Role, Stats


class Drop(Base):
    """Keep the original owner for private and party object cleanup."""

    __tablename__ = "global_ground_drops"
    __table_args__ = {"sqlite_autoincrement": True}

    obj_id: Mapped[int] = mapped_column(CheckConstraint("obj_id BETWEEN 1 AND 2147483647"), primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    party_id: Mapped[int | None] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"))
    scene_class: Mapped[int]
    scene_instance: Mapped[int]
    item_id: Mapped[int] = mapped_column(CheckConstraint("item_id BETWEEN 1 AND 2147483647"))
    bound: Mapped[int] = mapped_column(CheckConstraint("bound IN (0, 1)"))
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))
    x: Mapped[float] = mapped_column(REAL)
    y: Mapped[float] = mapped_column(REAL)
    z: Mapped[float] = mapped_column(REAL)
    expires_at: Mapped[float | None] = mapped_column(REAL)
    public_at: Mapped[float | None] = mapped_column(REAL)
    source_guid: Mapped[int | None]
    source_npc_data_id: Mapped[int | None]


class Contribution(Base):
    """Track hits under the party membership held when dealing damage."""

    __tablename__ = "global_drop_contributions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_class", "scene_instance", "actor_id"],
            [SharedSpawn.scene_class, SharedSpawn.scene_instance, SharedSpawn.actor_id],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scene_class: Mapped[int]
    scene_instance: Mapped[int]
    actor_id: Mapped[int]
    generation: Mapped[int]
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    party_id: Mapped[int | None] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"))
    amount: Mapped[int] = mapped_column(CheckConstraint("amount > 0"))
    opening_bonus: Mapped[int] = mapped_column(server_default="0")


GROUND_DROP_SCHEMA = create_table(Drop)
_DEADLINES = create_index(partial_index("global_ground_deadlines", Drop.expires_at, where=Drop.expires_at.is_not(None)))
_PUBLIC = create_index(partial_index("global_ground_public", Drop.public_at, where=Drop.public_at.is_not(None)))
_SOURCES = create_index(
    partial_index("global_ground_source", Drop.source_guid, unique=True, where=Drop.source_guid.is_not(None))
)
_CONTRIBUTION_SCHEMA = create_table(Contribution)


class _PartyKey(coalesce):
    """Match the legacy SQLite expression index for ungrouped players."""

    name = "coalesce"
    inherit_cache = True
    _register = False


@compiles(_PartyKey, "sqlite")
def _sqlite_party_key(element, compiler, **kwargs):
    """Keep the original IFNULL spelling required for SQLite index inference."""
    return compiler.process(func.ifnull(*element.clauses), **kwargs)


_CONTRIBUTOR_KEY = (
    Contribution.scene_class,
    Contribution.scene_instance,
    Contribution.actor_id,
    Contribution.generation,
    Contribution.character_id,
    Grouping(_PartyKey(Contribution.party_id, literal_column("0"))),
)
_CONTRIBUTOR = create_index(Index("global_drop_contributor", *_CONTRIBUTOR_KEY, unique=True))
_SEQUENCE = table("sqlite_sequence", column("name"), column("seq"))


def initialize_ground_drops(database):
    """Upgrade prior ground drops while preserving any unknown source.

    Args:
        database: Connection used to initialize the world's ground storage.
    """
    run_ddl(database, GROUND_DROP_SCHEMA)
    columns = table_columns(database, Drop.__tablename__)
    if "party_id" not in columns:
        add_column(database, Drop.party_id)
    if "expires_at" not in columns:
        add_column(database, Drop.expires_at)
    if "public_at" not in columns:
        add_column(database, Drop.public_at)
    if "source_guid" not in columns:
        add_column(database, Drop.source_guid)
    if "source_npc_data_id" not in columns:
        add_column(database, Drop.source_npc_data_id)
    run_ddl(database, _DEADLINES)
    run_ddl(database, _PUBLIC)
    run_ddl(database, _SOURCES)


def initialize_contributions(database):
    """Allow existing shared targets to keep their previous score."""
    run_ddl(database, _CONTRIBUTION_SCHEMA)
    if "opening_bonus" not in table_columns(database, Contribution.__tablename__):
        add_column(database, Contribution.opening_bonus)
    run_ddl(database, _CONTRIBUTOR)


def has_expiration(database):
    """Keep expiry processing active for timed objects across restarts."""
    return execute(database, select(Drop.obj_id).where(Drop.expires_at.is_not(None)).limit(1)).fetchone() is not None


def expire_ground_drops(database, now):
    """Remove expired objects and report their visible recipients."""
    if execute(database, select(Drop.obj_id).where(Drop.expires_at <= now).limit(1)).fetchone() is None:
        return []
    statement = (
        delete(Drop.__table__)
        .where(Drop.expires_at <= now)
        .returning(Drop.obj_id, Drop.character_id, Drop.party_id, Drop.scene_class, Drop.scene_instance)
    )
    return execute(database, statement).fetchall()


def _party(role_id):
    """Find the current party within the same SQL statement as the action."""
    return select(Member.party_id).where(Member.character_id == role_id).scalar_subquery()


def add_contribution(database, role_id, key, amount, bonus):
    """Preserve the bonus from the opening hit only."""
    scene, instance, actor, generation = key
    row = upsert(database, Contribution).values(
        scene_class=scene,
        scene_instance=instance,
        actor_id=actor,
        generation=generation,
        character_id=role_id,
        party_id=_party(role_id),
        amount=amount,
        opening_bonus=bonus,
    )
    statement = row.on_conflict_do_update(
        index_elements=_CONTRIBUTOR_KEY, set_={"amount": Contribution.amount + row.excluded.amount}
    )
    change_one(database, statement, "Could not save the contribution")


def finish_contributions(database, key, contributions):
    """Consume one generation and break equal scores by first effective hit."""
    scene, instance, actor, generation = key
    c = Contribution
    scope = (c.scene_class == scene, c.scene_instance == instance, c.actor_id == actor, c.generation == generation)
    if contributions is not None:
        rows = select(c.character_id, c.party_id, c.amount).where(*scope)
        contributions.extend(execute(database, rows))
    solo = c.party_id.is_(None)
    score = func.sum(c.amount) + case((solo, func.max(c.opening_bonus)), else_=0)
    winners = (
        select(func.min(c.character_id), c.party_id)
        .where(*scope)
        .group_by(c.party_id, case((solo, c.character_id)))
        .order_by(score.desc(), func.min(c.id))
        .limit(1)
    )
    winner = execute(database, winners).fetchone()
    execute(database, delete(c.__table__).where(*scope))
    return tuple(winner)


def newly_public_rooms(database, previous, now):
    """Refresh rooms whose reserved items became available since the last tick."""
    rooms = select(Drop.scene_class, Drop.scene_instance).distinct().where(Drop.public_at <= now)
    if previous is not None:
        rooms = rooms.where(Drop.public_at > previous)
    return {tuple(row) for row in execute(database, rooms)}


def visible(database, role_id, scene, obj_id, party, now, public):
    """Read accessible unexpired objects with their stored origin.

    Args:
        database: Connection used to read the current drops.
        role_id: Character viewing or claiming the drops.
        scene: Scene and instance containing the objects.
        obj_id: Specific drop object ID, or None to list all eligible drops.
        party: Select party drops associated with current party membership.
        now: World clock used to check expiry and public release.
        public: Include transferable drops released for public pickup.

    Returns:
        Query result containing the visible objects in ID order.
    """
    rows = select(
        Drop.obj_id,
        Drop.item_id,
        Drop.bound,
        Drop.quantity,
        Drop.x,
        Drop.y,
        Drop.z,
        Drop.party_id,
        Drop.expires_at,
        Drop.source_guid,
        Drop.public_at,
        Drop.source_npc_data_id,
        Drop.character_id,
    ).where(
        Drop.scene_class == scene.class_id,
        Drop.scene_instance == scene.instance,
        Drop.expires_at.is_(None) | (Drop.expires_at > now),
    )
    if obj_id is not None:
        rows = rows.where(Drop.obj_id == obj_id)
    if party:
        rows = rows.where(Drop.party_id == _party(role_id))
    else:
        eligible = Drop.character_id == role_id
        if public:
            eligible |= (Drop.public_at <= now) & (Drop.bound == 0)
        rows = rows.where(Drop.party_id.is_(None), eligible)
    return execute(database, rows.order_by(Drop.obj_id))


def next_id(database, floor):
    """Keep object IDs above prior drops, the owner and scene actors."""
    sequence = select(_SEQUENCE.c.seq).where(_SEQUENCE.c.name == Drop.__tablename__).scalar_subquery()
    return execute(database, select(func.max(floor, func.coalesce(sequence, 0)) + 1)).fetchone()[0]


def save_drop(database, scene, drop):
    """Store one validated ground drop and its origin in the grant transaction.

    Args:
        database: Connection in the transaction placing the drop.
        scene: Scene and instance containing the drop.
        drop: Ground object to save.

    Raises:
        IntegrityError: The drop could not be inserted.
    """
    x, y, z = drop.position
    row = insert(Drop).values(
        obj_id=drop.obj_id,
        character_id=drop.role_id,
        party_id=drop.party_id,
        scene_class=scene.class_id,
        scene_instance=scene.instance,
        item_id=drop.item_id,
        bound=drop.bound,
        quantity=drop.quantity,
        x=x,
        y=y,
        z=z,
        expires_at=drop.expires_at,
        public_at=drop.public_at,
        source_guid=drop.source_guid,
        source_npc_data_id=drop.source_npc_data_id,
    )
    change_one(database, row, "Could not save the ground drop")


def living_members(database, party_id):
    """Read eligible roles from the party handling the draw."""
    members = (
        select(Member.character_id)
        .join(Stats, Stats.character_id == Member.character_id)
        .where(Member.party_id == party_id, Stats.hp > 0)
    )
    return execute(database, members)


def remove_drop(database, obj_id):
    """Require the original object to disappear before granting a pickup."""
    change_one(
        database, delete(Drop.__table__).where(Drop.obj_id == obj_id), "Could not remove the picked-up ground item"
    )
