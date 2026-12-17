"""Persist the original guild and the unbound stacks that it owns."""

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    and_,
    case,
    delete,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.auction import BidLot, EventReward
from pwm.db.party import Member
from pwm.db.query import change_one, create_index, create_table, execute, named, run_ddl, table_columns, table_exists
from pwm.db.roles import Role, Stats
from pwm.db.schema import migration


class Guild(Base):
    """One named guild per founding character."""

    __tablename__ = "local_guilds"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    leader_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), unique=True)


class GuildStack(Base):
    """A stored stack prevents removal of its owning guild."""

    __tablename__ = "global_guild_storage"
    __table_args__ = (UniqueConstraint("guild_id", "slot"),)

    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"), primary_key=True)
    guild_id: Mapped[int] = mapped_column(ForeignKey(Guild.id, ondelete="RESTRICT"))
    slot: Mapped[int] = mapped_column(CheckConstraint("slot >= 0"))
    item_id: Mapped[int] = mapped_column(CheckConstraint("item_id BETWEEN 1 AND 2147483647"))
    bound: Mapped[int] = mapped_column(CheckConstraint("bound = 0"))
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))


GUILD_SCHEMA = create_table(Guild)
GUILD_STORAGE_SCHEMA = create_table(GuildStack)


def guild_exists(database, guild_id):
    """Check that the guild receiving an award has not disbanded."""
    return execute(database, select(Guild.id).where(Guild.id == guild_id)).fetchone() is not None


class Membership(Base):
    """Invitation or accepted membership, including delegated storage rights."""

    __tablename__ = "local_guild_relationships"

    guild_id: Mapped[int] = mapped_column(ForeignKey(Guild.id, ondelete="CASCADE"), primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    accepted: Mapped[int] = mapped_column(CheckConstraint("accepted IN (0, 1)"), server_default="0")
    can_invite: Mapped[int] = mapped_column(
        CheckConstraint("can_invite IN (0, 1) AND can_invite <= accepted"), server_default="0"
    )
    can_withdraw: Mapped[int] = mapped_column(
        CheckConstraint("can_withdraw IN (0, 1) AND can_withdraw <= accepted"), server_default="0"
    )
    storage_officer: Mapped[int] = mapped_column(
        CheckConstraint("storage_officer IN (0, 1) AND storage_officer <= accepted"), server_default="0"
    )
    membership_id: Mapped[str | None] = mapped_column(Text)
    accepted_at: Mapped[int | None]


class Supplies(Base):
    """The guild's shared supply count."""

    __tablename__ = "local_guild_storage"

    guild_id: Mapped[int] = mapped_column(ForeignKey(Guild.id, ondelete="CASCADE"), primary_key=True)
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity >= 0"))


class Pact(Base):
    """One alliance or conflict for an ordered pair of guilds."""

    __tablename__ = "local_guild_pacts"
    __table_args__ = (
        CheckConstraint("first_guild_id < second_guild_id"),
        UniqueConstraint("first_guild_id", "second_guild_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    first_guild_id: Mapped[int] = mapped_column(ForeignKey(Guild.id, ondelete="CASCADE"))
    second_guild_id: Mapped[int] = mapped_column(ForeignKey(Guild.id, ondelete="CASCADE"))
    proposed_by: Mapped[int] = mapped_column(CheckConstraint("proposed_by IN (first_guild_id, second_guild_id)"))
    status: Mapped[str] = mapped_column(
        Text, CheckConstraint("status IN ('pending', 'active')"), server_default="pending"
    )
    kind: Mapped[str] = mapped_column(
        Text, CheckConstraint("kind = 'pact' OR (kind = 'conflict' AND status = 'active')"), server_default="pact"
    )

    @classmethod
    def involving(cls, guild_id):
        """Match either side of a guild relation."""
        return or_(cls.first_guild_id == guild_id, cls.second_guild_id == guild_id)


_SCHEMA = (
    GUILD_SCHEMA,
    create_table(Membership),
    create_index(
        Index(
            "local_guild_members_one_guild",
            Membership.character_id,
            unique=True,
            sqlite_where=Membership.accepted == 1,
        )
    ),
    create_index(
        Index("local_guild_invitations_by_character", Membership.character_id, sqlite_where=Membership.accepted == 0)
    ),
    create_table(Supplies),
    GUILD_STORAGE_SCHEMA,
    create_table(Pact),
)

_WITHDRAW = or_(Membership.can_withdraw == 1, Membership.storage_officer == 1).label("can_withdraw")


def initialize(database):
    """Create guild, membership, storage, and pact tables for the local world.

    Existing memberships retain their invitation rights and start without a
    delegated withdrawal right. Their original acceptance time remains unknown.

    Args:
        database: World session or standalone SQLite connection.
    """
    with migration(database):
        for statement in _SCHEMA:
            run_ddl(database, statement)
        columns = table_columns(database, Membership.__tablename__)
        if "can_withdraw" not in columns:
            run_ddl(
                database,
                """
                ALTER TABLE local_guild_relationships ADD COLUMN can_withdraw INTEGER NOT NULL DEFAULT 0
                CHECK (can_withdraw IN (0, 1) AND can_withdraw <= accepted)
            """,
            )
        if "storage_officer" not in columns:
            run_ddl(
                database,
                """
                ALTER TABLE local_guild_relationships ADD COLUMN storage_officer INTEGER NOT NULL DEFAULT 0
                CHECK (storage_officer IN (0, 1) AND storage_officer <= accepted)
            """,
            )
        if "membership_id" not in columns:
            run_ddl(database, "ALTER TABLE local_guild_relationships ADD COLUMN membership_id TEXT")
            statement = (
                update(Membership)
                .where(Membership.accepted == 1)
                .values(membership_id=func.lower(func.hex(func.randomblob(16))))
            )
            execute(database, statement)
        if "accepted_at" not in columns:
            run_ddl(database, "ALTER TABLE local_guild_relationships ADD COLUMN accepted_at INTEGER")
        columns = table_columns(database, Pact.__tablename__)
        if "kind" not in columns:
            run_ddl(
                database,
                """
                ALTER TABLE local_guild_pacts ADD COLUMN kind TEXT NOT NULL DEFAULT 'pact'
                CHECK (kind = 'pact' OR (kind = 'conflict' AND status = 'active'))
            """,
            )


def membership(database, character_id):
    """Find a member's guild with effective permissions."""
    query = (
        select(
            Guild.id,
            Guild.name,
            Guild.leader_id,
            Membership.can_invite,
            _WITHDRAW,
            Membership.accepted_at,
            Membership.membership_id,
        )
        .join(Membership)
        .where(Membership.character_id == character_id, Membership.accepted == 1)
    )
    return named(database, query).fetchone()


def single_active_alliance(database, guild_id):
    """Return one ally only when the guild has exactly one active alliance."""
    ally = case((Pact.first_guild_id == guild_id, Pact.second_guild_id), else_=Pact.first_guild_id)
    query = (
        select(Guild.id, Guild.name)
        .select_from(Pact)
        .join(Guild, Guild.id == ally)
        .where(Pact.kind == "pact", Pact.status == "active", Pact.involving(guild_id))
        .limit(2)
    )
    allies = execute(database, query).fetchall()
    return tuple(allies[0]) if len(allies) == 1 else None


def storage_quantity(database, guild_id):
    """Return zero when the guild has yet to deposit supplies."""
    row = execute(database, select(Supplies.quantity).where(Supplies.guild_id == guild_id)).fetchone()
    return row[0] if row is not None else 0


def save_storage(database, guild_id, quantity):
    """Write stock within the transaction that changes the character's bag."""
    statement = insert(Supplies).values(guild_id=guild_id, quantity=quantity)
    statement = statement.on_conflict_do_update(
        index_elements=[Supplies.guild_id], set_={"quantity": statement.excluded.quantity}
    )
    change_one(database, statement, "Could not save guild storage")


def members(database, guild_id):
    """List accepted members in character order."""
    query = (
        select(
            Character.id,
            Character.name,
            Membership.can_invite,
            Membership.storage_officer,
            Membership.membership_id,
            _WITHDRAW,
        )
        .join(Membership)
        .where(Membership.guild_id == guild_id, Membership.accepted == 1)
        .order_by(Character.id)
    )
    return named(database, query)


def invitations(database, character_id):
    """List unanswered invitations in guild order."""
    query = (
        select(Guild.id, Guild.name)
        .join(Membership)
        .where(Membership.character_id == character_id, Membership.accepted == 0)
        .order_by(Guild.id)
    )
    return named(database, query)


def enroll_leader(database, name, leader, membership_id, accepted_at):
    """Record the new guild and its founding member together."""
    result = change_one(database, insert(Guild).values(name=name, leader_id=leader), "Could not create guild")
    statement = insert(Membership).values(
        guild_id=result.lastrowid,
        character_id=leader,
        accepted=1,
        can_invite=1,
        membership_id=membership_id,
        accepted_at=accepted_at,
    )
    change_one(database, statement, "Could not enroll guild leader")


def accept(database, guild_id, character_id, membership_id, accepted_at):
    """Replace a pending invitation with a distinct membership."""
    statement = (
        update(Membership)
        .where(Membership.guild_id == guild_id, Membership.character_id == character_id, Membership.accepted == 0)
        .values(accepted=1, membership_id=membership_id, accepted_at=accepted_at)
    )
    return execute(database, statement).rowcount == 1


def clear_invitations(database, character_id):
    """Cancel remaining invitations after joining a guild."""
    execute(database, delete(Membership).where(Membership.character_id == character_id, Membership.accepted == 0))


def invite(database, guild_id, target):
    """Record only the first invitation per candidate and guild."""
    statement = (
        insert(Membership)
        .values(guild_id=guild_id, character_id=target)
        .on_conflict_do_nothing(index_elements=[Membership.guild_id, Membership.character_id])
    )
    return execute(database, statement).rowcount == 1


def grant(database, guild_id, leader, target, column, allowed):
    """Change one delegated right of a current nonleader."""
    statement = (
        update(Membership)
        .where(
            Membership.guild_id == guild_id,
            Membership.character_id == target,
            Membership.accepted == 1,
            Membership.character_id != leader,
        )
        .values({column: allowed})
    )
    return execute(database, statement).rowcount == 1


def has_others(database, guild_id, character_id):
    """Check for other accepted members before dissolution."""
    query = (
        select(Membership.character_id)
        .where(Membership.guild_id == guild_id, Membership.accepted == 1, Membership.character_id != character_id)
        .limit(1)
    )
    return execute(database, query).fetchone() is not None


def has_auction(database, guild_id):
    """Check for unsettled event rewards if auction support is installed."""
    if not table_exists(database, EventReward.__tablename__):
        return False
    query = (
        select(EventReward.lot_id)
        .join(BidLot, BidLot.id == EventReward.lot_id)
        .where(EventReward.guild_id == guild_id, BidLot.closed_at.is_(None))
        .limit(1)
    )
    return execute(database, query).fetchone() is not None


def has_stacks(database, guild_id):
    """Check for remaining unbound stock before dissolution."""
    query = select(GuildStack.guid).where(GuildStack.guild_id == guild_id).limit(1)
    return execute(database, query).fetchone() is not None


def dissolve(database, guild_id):
    """Remove a guild together with its memberships and relations."""
    change_one(database, delete(Guild).where(Guild.id == guild_id), "Could not dissolve guild")


def leave(database, guild_id, character_id):
    """Remove the departing member."""
    statement = delete(Membership).where(Membership.guild_id == guild_id, Membership.character_id == character_id)
    change_one(database, statement, "Could not leave guild")


def relations(database, guild_id):
    """Read both sides of pacts and conflicts in creation order."""
    return named(database, select(Pact.__table__).where(Pact.involving(guild_id)).order_by(Pact.id))


def relation(database, pair):
    """Look up a pact or conflict by ordered guild IDs."""
    query = select(Pact.id, Pact.proposed_by, Pact.kind, Pact.status).where(
        Pact.first_guild_id == pair[0], Pact.second_guild_id == pair[1]
    )
    return named(database, query).fetchone()


def relation_for(database, guild_id, target, kind):
    """Require the caller to belong to one side of the requested relation."""
    query = select(Pact.proposed_by, Pact.status).where(Pact.id == target, Pact.kind == kind, Pact.involving(guild_id))
    return named(database, query).fetchone()


def propose(database, pair, guild_id, kind, status):
    """Store the proposer separately from pair ordering."""
    statement = insert(Pact).values(
        first_guild_id=pair[0], second_guild_id=pair[1], proposed_by=guild_id, kind=kind, status=status
    )
    change_one(database, statement, "Could not change the guild relation")


def activate(database, target):
    """Make a pending alliance effective for both guilds."""
    change_one(
        database, update(Pact).where(Pact.id == target).values(status="active"), "Could not change the guild relation"
    )


def end_relation(database, target):
    """Cancel, dissolve or end the selected relation."""
    change_one(database, delete(Pact).where(Pact.id == target), "Could not change the guild relation")


def signal_members(database, guild_id):
    """Identify active memberships for group signals."""
    query = select(Membership.character_id, Membership.membership_id).where(
        Membership.guild_id == guild_id, Membership.accepted == 1, Membership.membership_id.is_not(None)
    )
    return dict(execute(database, query).fetchall())


def directory(database):
    """List guilds with their leader's profession and accepted member count."""
    count = (
        select(func.count())
        .select_from(Membership)
        .where(Membership.guild_id == Guild.id, Membership.accepted == 1)
        .scalar_subquery()
    )
    query = (
        select(Guild.id, Guild.name, Character.name, Guild.leader_id, Role.profession, count)
        .select_from(Guild)
        .join(Character, Character.id == Guild.leader_id)
        .join(Role, Role.character_id == Guild.leader_id)
        .order_by(Guild.id)
    )
    return execute(database, query).fetchall()


def pending_alliances(database, guild_id):
    """List unanswered alliance requests in both directions."""
    query = (
        select(Pact.first_guild_id, Pact.second_guild_id, Pact.proposed_by)
        .where(Pact.involving(guild_id), Pact.kind == "pact", Pact.status == "pending")
        .order_by(Pact.id)
    )
    return execute(database, query).fetchall()


def leader(database, guild_id):
    """Look up the recipient of a pending alliance notice."""
    row = execute(database, select(Guild.leader_id).where(Guild.id == guild_id)).fetchone()
    return row[0] if row is not None else None


def in_lobby(database, guild_id, members, lobby):
    """Count accepted army members in this preparation scene."""
    query = (
        select(func.count())
        .select_from(Role)
        .join(Membership, Membership.character_id == Role.character_id)
        .where(
            Role.scene_class == lobby.class_id,
            Role.scene_instance == lobby.instance,
            Membership.guild_id == guild_id,
            Membership.accepted == 1,
            Role.character_id.in_(members),
        )
    )
    return execute(database, query).fetchone()[0]


def guild_names(database):
    """Resolve guild identifiers for the season ranking."""
    return dict(execute(database, select(Guild.id, Guild.name)).fetchall())


def leader_names(database):
    """Resolve leader names for the battle history."""
    query = select(Guild.id, Character.name).join(Character, Character.id == Guild.leader_id)
    return dict(execute(database, query).fetchall())


def signup_roster(database, party_id, leader_id):
    """Keep offline members and roles with missing guild membership or level."""
    query = (
        select(
            Member.character_id, Member.membership_id, Membership.guild_id, Membership.membership_id, Stats.level >= 55
        )
        .outerjoin(Membership, and_(Membership.character_id == Member.character_id, Membership.accepted == 1))
        .outerjoin(Stats, Stats.character_id == Member.character_id)
        .where(Member.party_id == party_id)
        .order_by(Member.character_id != leader_id, Member.character_id)
    )
    return tuple(execute(database, query))
