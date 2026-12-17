"""Persist party membership, invitations, recruitment settings and leader actions."""

from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, delete, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_index, create_table, execute, named, run_ddl, table_columns, table_exists
from pwm.db.roles import Role, Stats
from pwm.db.schema import migration


class Party(Base):
    """Party identity and leadership revision shared by campaign and Global."""

    __tablename__ = "parties"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    leader_id: Mapped[int] = mapped_column(ForeignKey(Character.id))
    match_destination: Mapped[str | None] = mapped_column(Text)
    leadership_revision: Mapped[int] = mapped_column(server_default="0")
    is_group: Mapped[int] = mapped_column(server_default="0")


class Member(Base):
    """A fresh membership ID invalidates actions from a previous stay."""

    __tablename__ = "party_members"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    party_id: Mapped[int] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"))
    membership_id: Mapped[str] = mapped_column(Text)


class Invitation(Base):
    """Leader invitation to an unaffiliated character."""

    __tablename__ = "party_invites"
    __table_args__ = (UniqueConstraint("invitee_id", "party_id"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    party_id: Mapped[int] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"))
    invitee_id: Mapped[int] = mapped_column(ForeignKey(Character.id))
    expires_at: Mapped[int]


class Application(Base):
    """Membership request retained through changes of leadership."""

    __tablename__ = "party_join_requests"
    __table_args__ = (UniqueConstraint("party_id", "applicant_id"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    party_id: Mapped[int] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"))
    applicant_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    expires_at: Mapped[int]


class Rally(Base):
    """Current leader's time-limited map position."""

    __tablename__ = "party_rallies"

    party_id: Mapped[int] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"), primary_key=True)
    leader_membership_id: Mapped[str] = mapped_column(Text)
    scene: Mapped[str] = mapped_column(Text)
    instance_id: Mapped[str | None] = mapped_column(Text)
    x: Mapped[int]
    z: Mapped[int]
    expires_at: Mapped[int]


class Target(Base):
    """Recruitment preferences for an ordinary Global party."""

    __tablename__ = "global_party_targets"

    party_id: Mapped[int] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"), primary_key=True)
    target_id: Mapped[int]
    min_level: Mapped[int] = mapped_column(CheckConstraint("min_level > 0"))
    max_level: Mapped[int] = mapped_column(CheckConstraint("max_level >= min_level"))


_SCHEMA = (
    create_table(Party),
    create_table(Member),
    create_index(Index("members_by_party", Member.party_id, Member.character_id)),
    create_table(Invitation),
    create_table(Application),
    create_index(Index("party_join_requests_by_applicant", Application.applicant_id)),
    create_table(Rally),
)
MEMBERSHIP_INDEX = create_index(Index("memberships_by_id", Member.membership_id, unique=True))
TARGET_SCHEMA = create_table(Target)


def initialize(database):
    """Create party, admission, and rally tables and discard old queue data.

    Args:
        database: World session or standalone SQLite connection.
    """
    with migration(database):
        for statement in _SCHEMA:
            run_ddl(database, statement)
        columns = table_columns(database, Member.__tablename__)
        if "membership_id" not in columns:
            run_ddl(database, "ALTER TABLE party_members ADD COLUMN membership_id TEXT NOT NULL DEFAULT ''")
            execute(database, update(Member).values(membership_id=func.lower(func.hex(func.randomblob(16)))))
        run_ddl(database, MEMBERSHIP_INDEX)
        run_ddl(database, "DROP TABLE IF EXISTS main.party_match_queue")
        party_columns = table_columns(database, Party.__tablename__)
        if "match_destination" not in party_columns:
            run_ddl(database, "ALTER TABLE parties ADD COLUMN match_destination TEXT")
        if "leadership_revision" not in party_columns:
            run_ddl(database, "ALTER TABLE parties ADD COLUMN leadership_revision INTEGER NOT NULL DEFAULT 0")
        if "is_group" not in party_columns:
            run_ddl(database, "ALTER TABLE parties ADD COLUMN is_group INTEGER NOT NULL DEFAULT 0")


def party_for(database, character_id):
    """Read the character's current membership and party leadership revision."""
    query = (
        select(
            Party.id,
            Party.leader_id,
            Member.membership_id,
            Party.match_destination,
            Party.leadership_revision,
            Party.is_group,
        )
        .join(Member, Member.party_id == Party.id)
        .where(Member.character_id == character_id)
    )
    return named(database, query).fetchone()


def members(database, party_id):
    """List member IDs and names in stable character order."""
    query = (
        select(Character.id, Character.name)
        .join(Member, Character.id == Member.character_id)
        .where(Member.party_id == party_id)
        .order_by(Character.id)
    )
    return named(database, query).fetchall()


def member_ids(database, party_id):
    """Read the current character and membership pairs for chat and signals."""
    return execute(database, select(Member.character_id, Member.membership_id).where(Member.party_id == party_id))


def create(database, leader_id, destination):
    """Return a new party ID before recording membership in the same transaction."""
    statement = insert(Party).values(leader_id=leader_id, match_destination=destination)
    return change_one(database, statement, "Could not create party").lastrowid


def exists(database, party_id):
    """Check that the requested party still exists."""
    return execute(database, select(Party.id).where(Party.id == party_id)).fetchone() is not None


def join(database, character_id, party_id, membership_id):
    """Admit one member and close outstanding applications."""
    statement = insert(Member).values(character_id=character_id, party_id=party_id, membership_id=membership_id)
    change_one(database, statement, "Could not save party membership")
    execute(database, delete(Application).where(Application.applicant_id == character_id))


def remove_member(database, character_id):
    """Require the current membership to be removed."""
    statement = delete(Member).where(Member.character_id == character_id)
    change_one(database, statement, "Could not remove the current party membership")


def disband(database, party_id):
    """Remove a party after its last member leaves."""
    change_one(database, delete(Party).where(Party.id == party_id), "Could not disband the empty party")


def change_leader(database, party_id, leader_id):
    """Revoke invites and rallies along with updating leadership."""
    statement = (
        update(Party)
        .where(Party.id == party_id)
        .values(leader_id=leader_id, leadership_revision=Party.leadership_revision + 1)
    )
    change_one(database, statement, "Party leadership transfer did not update its party row")
    execute(database, delete(Invitation).where(Invitation.party_id == party_id))
    execute(database, delete(Rally).where(Rally.party_id == party_id))
    pending = (
        select(Invitation.party_id)
        .where(Invitation.party_id == party_id)
        .union_all(select(Rally.party_id).where(Rally.party_id == party_id))
        .limit(1)
    )
    if execute(database, pending).fetchone():
        raise IntegrityError("Could not revoke the previous leader's invitations and rally")


def incoming(database, character_id, now):
    """Read active invitations and the current leader of each party."""
    query = (
        select(Invitation.id, Invitation.party_id, Party.leader_id, Invitation.expires_at)
        .join(Party, Party.id == Invitation.party_id)
        .where(Invitation.invitee_id == character_id, Invitation.expires_at > now)
        .order_by(Invitation.id)
    )
    return named(database, query)


def outgoing(database, party_id, now):
    """Show the leader only active invitations."""
    query = (
        select(Invitation.id, Invitation.invitee_id, Invitation.expires_at)
        .where(Invitation.party_id == party_id, Invitation.expires_at > now)
        .order_by(Invitation.id)
    )
    return named(database, query)


def invite(database, party_id, invitee, now, lifetime):
    """Expire stale invitations and preserve a duplicate's original deadline."""
    execute(database, delete(Invitation).where(Invitation.invitee_id == invitee, Invitation.expires_at <= now))
    statement = insert(Invitation).values(party_id=party_id, invitee_id=invitee, expires_at=now + lifetime)
    execute(database, statement.on_conflict_do_nothing(index_elements=[Invitation.invitee_id, Invitation.party_id]))


def invitation(database, invite_id, recipient, now):
    """Read only the caller's pending invitation."""
    query = select(Invitation.party_id).where(
        Invitation.id == invite_id, Invitation.invitee_id == recipient, Invitation.expires_at > now
    )
    return named(database, query).fetchone()


def clear_invitations(database, invitee):
    """Drop all outstanding invitations when membership begins."""
    execute(database, delete(Invitation).where(Invitation.invitee_id == invitee))
    if execute(database, select(Invitation.id).where(Invitation.invitee_id == invitee)).fetchone():
        raise IntegrityError("Could not remove the recipient's party invitations")


def decline(database, invite_id):
    """Decline one invitation after validating its recipient."""
    execute(database, delete(Invitation).where(Invitation.id == invite_id))


def cancel(database, invite_id, party_id, now):
    """Revoke a live invitation only in its original party."""
    statement = delete(Invitation).where(
        Invitation.id == invite_id, Invitation.party_id == party_id, Invitation.expires_at > now
    )
    return execute(database, statement).rowcount == 1


def applicants(database, role, led_party, now):
    """Read requests created by a role or addressed to a party it leads."""
    visible = or_(Application.applicant_id == role, Application.party_id == led_party)
    query = select(Application.__table__).where(visible, Application.expires_at > now).order_by(Application.id)
    return named(database, query)


def apply(database, party_id, applicant, now, lifetime):
    """Create one request while preserving existing live requests."""
    execute(database, delete(Application).where(Application.applicant_id == applicant, Application.expires_at <= now))
    statement = insert(Application).values(party_id=party_id, applicant_id=applicant, expires_at=now + lifetime)
    execute(database, statement.on_conflict_do_nothing(index_elements=[Application.party_id, Application.applicant_id]))


def application(database, request_id, party_id, now):
    """Look up one pending application on behalf of the current leader."""
    query = select(Application.applicant_id).where(
        Application.id == request_id, Application.party_id == party_id, Application.expires_at > now
    )
    return named(database, query).fetchone()


def reject(database, request_id):
    """Reject one application after checking its party and deadline."""
    execute(database, delete(Application).where(Application.id == request_id))


def publish(database, party_id, membership_id, scene, instance_id, x, z, expires_at):
    """Replace the party's rally with the current leader's position."""
    values = dict(
        leader_membership_id=membership_id, scene=scene, instance_id=instance_id, x=x, z=z, expires_at=expires_at
    )
    statement = insert(Rally).values(party_id=party_id, **values)
    statement = statement.on_conflict_do_update(index_elements=[Rally.party_id], set_=values)
    change_one(database, statement, "Could not save the party rally")


def active_rally(database, party_id, now):
    """Keep the rally visible only to the same party under the same leadership."""
    query = (
        select(Party.leader_id, Rally.scene, Rally.instance_id, Rally.x, Rally.z, Rally.expires_at)
        .join(Party, Party.id == Rally.party_id)
        .join(Member, (Member.party_id == Rally.party_id) & (Member.character_id == Party.leader_id))
        .where(Rally.party_id == party_id, Member.membership_id == Rally.leader_membership_id, Rally.expires_at > now)
    )
    return named(database, query).fetchone()


def professions(database, roles):
    """Look up professions for matching when native roles are available."""
    if not table_exists(database, Role.__tablename__):
        return {}
    return dict(
        execute(database, select(Role.character_id, Role.profession).where(Role.character_id.in_(roles))).fetchall()
    )


def group(database, party_id):
    """Mark the team as a group without changing existing membership IDs."""
    execute(database, update(Party).where(Party.id == party_id).values(is_group=1))


def present(database, party_id, scene, instance):
    """Read surviving party members in the requested copy."""
    query = (
        select(Member.character_id, Member.membership_id)
        .join(Role, Role.character_id == Member.character_id)
        .outerjoin(Stats, Stats.character_id == Member.character_id)
        .where(
            Member.party_id == party_id,
            Role.scene_class == scene,
            Role.scene_instance == instance,
            func.coalesce(Stats.hp, 1) > 0,
        )
    )
    return execute(database, query)


def change_target(database, team_id, target, low, high):
    """Set one party's recruitment criteria."""
    values = dict(target_id=target, min_level=low, max_level=high)
    statement = insert(Target).values(party_id=team_id, **values)
    return (
        execute(database, statement.on_conflict_do_update(index_elements=[Target.party_id], set_=values)).rowcount == 1
    )


def applicant(database, role):
    """Load the joining character's native profile with a default level."""
    query = (
        select(Character.name, func.coalesce(Stats.level, 1).label("level"), Role.profession)
        .join(Role, Role.character_id == Character.id)
        .outerjoin(Stats, Stats.character_id == Character.id)
        .where(Character.id == role)
    )
    return named(database, query).fetchone()


def roster(database, team_id, no_target, max_level):
    """List native members leader-first, ignoring group recruitment targets."""
    query = (
        select(
            Party.is_group,
            Member.membership_id,
            Character.id,
            Character.name,
            Role.sex,
            Role.profession,
            Role.scene_class,
            Role.x,
            Role.y,
            Role.z,
            func.coalesce(Target.target_id, no_target).label("target_id"),
            func.coalesce(Target.min_level, 1).label("min_level"),
            func.coalesce(Target.max_level, max_level).label("max_level"),
            func.coalesce(Stats.level, 1).label("level"),
            func.coalesce(Stats.hp, 1).label("hp"),
            func.coalesce(Stats.max_hp, 1).label("max_hp"),
        )
        .select_from(Member)
        .join(Party, Party.id == Member.party_id)
        .join(Character, Character.id == Member.character_id)
        .join(Role, Role.character_id == Character.id)
        .outerjoin(Stats, Stats.character_id == Character.id)
        .outerjoin(Target, (Party.id == Target.party_id) & (Party.is_group == 0))
        .where(Member.party_id == team_id)
        .order_by(Character.id != Party.leader_id, Character.id)
    )
    return named(database, query).fetchall()


def match_roster(database, team_id, leader):
    """Bind queue admission to the current membership, health and level."""
    query = (
        select(Member.character_id, Member.membership_id, Stats.hp, func.coalesce(Stats.level, 1))
        .outerjoin(Stats, Stats.character_id == Member.character_id)
        .where(Member.party_id == team_id)
        .order_by(Member.character_id != leader, Member.character_id)
    )
    return execute(database, query).fetchall()
