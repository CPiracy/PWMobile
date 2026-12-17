"""Persist admission, private targets and once-only practice match results."""

from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, ForeignKey, Text, delete, select, union, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.combat import PrivateTarget
from pwm.db.query import change_one, create_table, execute, execute_many, run_ddl, table_columns
from pwm.db.roles import Role
from pwm.db.standings import BattleResult


class MatchEntry(Base):
    """Last match entered by a role and the lobby to restore on departure."""

    __tablename__ = "global_practice_match_entries"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    scene_class: Mapped[int]
    match_key: Mapped[str] = mapped_column(Text)
    lobby_class: Mapped[int]
    is_observer: Mapped[int | None] = mapped_column(CheckConstraint("is_observer IN (0, 1)"))


class _Match:
    scene_class: Mapped[int] = mapped_column(primary_key=True, sort_order=-3)
    scene_instance: Mapped[int] = mapped_column(primary_key=True, sort_order=-2)
    start_at: Mapped[int] = mapped_column(primary_key=True, sort_order=-1)


class Match(_Match, Base):
    """The original definition used when play or settlement began."""

    __tablename__ = "global_practice_battle_matches"

    match_key: Mapped[str] = mapped_column(Text)


class Reward(_Match, Base):
    """At most one item award per scheduled match."""

    __tablename__ = "global_practice_battle_reward_receipts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    item_id: Mapped[int]
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity > 0"))


class Result(_Match, Base):
    """The first participant to finish the scoring target."""

    __tablename__ = "global_practice_battle_results"

    winner_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))


class Target(_Match, Base):
    """Health isolated by match, participant and target actor."""

    __tablename__ = "global_practice_battle_targets"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    server_id: Mapped[int] = mapped_column(primary_key=True)
    hp: Mapped[int] = mapped_column(CheckConstraint("hp BETWEEN 0 AND 2147483647"))


class Upgrade(Base):
    """One migration decision per legacy room."""

    __tablename__ = "global_practice_battle_upgrades"

    scene_class: Mapped[int] = mapped_column(primary_key=True)
    scene_instance: Mapped[int] = mapped_column(primary_key=True)


PRACTICE_MATCH_ENTRY_SCHEMA = create_table(MatchEntry)
PRACTICE_BATTLE_REWARD_SCHEMA = create_table(Reward)
PRACTICE_BATTLE_RESULT_SCHEMA = create_table(Result)
MATCH_SCHEMA = create_table(Match)
TARGET_SCHEMA = create_table(Target)
UPGRADE_SCHEMA = create_table(Upgrade)


def ensure_observer_column(database):
    """Leave legacy entries unclassified until the matching roster is known."""
    if "is_observer" not in table_columns(database, MatchEntry.__tablename__):
        run_ddl(
            database,
            "ALTER TABLE global_practice_match_entries ADD COLUMN is_observer INTEGER CHECK (is_observer IN (0, 1))",
        )


def pending_entries(database, mode, key):
    """List unclassified entries before mutating them."""
    rows = select(MatchEntry.character_id).where(
        MatchEntry.scene_class == mode, MatchEntry.match_key == key, MatchEntry.is_observer.is_(None)
    )
    return execute(database, rows).fetchall()


def mark_observer(database, role_id, observer):
    """Persist the classification for one previously unclassified entry."""
    change = (
        update(MatchEntry.__table__)
        .where(MatchEntry.character_id == role_id, MatchEntry.is_observer.is_(None))
        .values(is_observer=int(observer))
    )
    change_one(database, change, "Could not classify practice match entry")


def started(database, mode, key):
    """Return whether a non-observer entered this exact match."""
    query = select(MatchEntry.character_id).where(
        MatchEntry.scene_class == mode, MatchEntry.match_key == key, MatchEntry.is_observer == 0
    )
    return execute(database, query.limit(1)).fetchone() is not None


def in_lobby(database, role_id, lobby):
    """Check both the lobby type and instance for a late arrival."""
    query = select(Role.character_id).where(
        Role.character_id == role_id, Role.scene_class == lobby.class_id, Role.scene_instance == lobby.instance
    )
    return execute(database, query).fetchone() is not None


def entry(database, role_id, mode):
    """Read match identity, originating lobby and observer status in one snapshot."""
    query = select(MatchEntry.match_key, MatchEntry.lobby_class, MatchEntry.is_observer).where(
        MatchEntry.character_id == role_id, MatchEntry.scene_class == mode
    )
    return execute(database, query).fetchone()


def save_entry(database, role_id, mode, key, lobby, observer):
    """Replace only the selected role's previous match."""
    values = dict(scene_class=mode, match_key=key, lobby_class=lobby, is_observer=int(observer))
    row = insert(MatchEntry.__table__).values(character_id=role_id, **values)
    change_one(
        database,
        row.on_conflict_do_update(index_elements=["character_id"], set_=values),
        "Could not save practice match entry",
    )


def clear_entry(database, role_id, mode):
    """Retain a newer entry when leaving a different scene."""
    execute(
        database, delete(MatchEntry.__table__).where(MatchEntry.character_id == role_id, MatchEntry.scene_class == mode)
    )


def _identity(match):
    """Expand a practice battle key for repository lookups.

    Args:
        match: Tuple identifying a single run of the scene.

    Returns:
        Scene, instance and start time keyed by mapped column name.
    """
    mode, instance, start = match
    return dict(scene_class=mode, scene_instance=instance, start_at=start)


def registered_key(database, match):
    """Read the recorded key, including an empty marker for an ambiguous upgrade."""
    row = execute(database, select(Match.match_key).filter_by(**_identity(match))).fetchone()
    return row[0] if row is not None else None


def remember(database, match, key):
    """Keep the original match definition once combat or settlement begins."""
    row = insert(Match.__table__).values(**_identity(match), match_key=key)
    execute(database, row.on_conflict_do_nothing())
    if registered_key(database, match) != key:
        raise IntegrityError("Conflicting practice battle definition")


def previous_starts(database, room):
    """Read every earlier settlement, including incomplete legacy settlements."""
    mode, instance = room
    query = union(
        *(
            select(model.start_at).where(model.scene_class == mode, model.scene_instance == instance)
            for model in (Result, Reward, BattleResult)
        )
    )
    return {start for (start,) in execute(database, query)}


def begin_upgrade(database, room):
    """Claim the one-time transfer of attributable target health."""
    mode, instance = room
    row = insert(Upgrade.__table__).values(scene_class=mode, scene_instance=instance)
    return execute(database, row.on_conflict_do_nothing()).rowcount == 1


def old_targets(database, room, actor_id):
    """Read private health stored before practice matches had isolated scores."""
    mode, instance = room
    actor = PrivateTarget
    query = select(actor.character_id, actor.hp).where(
        actor.scene_class == mode, actor.scene_instance == instance, actor.server_id == actor_id
    )
    return dict(execute(database, query).fetchall())


def scene_entries(database, mode):
    """Read historical participant IDs and their original configuration."""
    return execute(
        database, select(MatchEntry.character_id, MatchEntry.match_key).where(MatchEntry.scene_class == mode)
    )


def import_health(database, match, target, carried):
    """Require the full migration batch to persist before the room is marked upgraded."""
    rows = [dict(**_identity(match), character_id=role, server_id=target, hp=hp) for role, hp in carried]
    if execute_many(database, insert(Target.__table__), rows) != len(rows):
        raise IntegrityError("Could not migrate all practice battle targets")


def health(database, match, role_id, target):
    """Read the participant's target HP for the selected match."""
    query = select(Target.hp).filter_by(**_identity(match), character_id=role_id, server_id=target)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def save_health(database, match, role_id, target, hp):
    """Store the final HP after an attack in the caller's transaction."""
    row = insert(Target.__table__).values(**_identity(match), character_id=role_id, server_id=target, hp=hp)
    change_one(
        database,
        row.on_conflict_do_update(index_elements=list(Target.__table__.primary_key), set_={"hp": row.excluded.hp}),
        "Could not save practice battle target",
    )


def scorers(database, match, target):
    """Read participants who defeated this particular objective."""
    rows = select(Target.character_id).filter_by(**_identity(match), server_id=target, hp=0)
    return {role for (role,) in execute(database, rows)}


def winner(database, match):
    """Read an early victory, or None for a match without a saved winner."""
    row = execute(database, select(Result.winner_id).filter_by(**_identity(match))).fetchone()
    return row[0] if row is not None else None


def finish(database, match, role_id):
    """Record the first claimant in the target-health transaction."""
    row = insert(Result.__table__).values(**_identity(match), winner_id=role_id)
    change_one(database, row, "Could not save practice target result")


def rewarded(database, match):
    """Check for a settled reward before changing the backpack."""
    return execute(database, select(Reward.character_id).filter_by(**_identity(match))).fetchone() is not None


def save_receipt(database, match, winner_role, item_id, quantity):
    """Require the once-only receipt to commit with the backpack credit."""
    row = insert(Reward.__table__).values(
        **_identity(match), character_id=winner_role, item_id=item_id, quantity=quantity
    )
    change_one(database, row, "Could not save the practice battle reward receipt")
