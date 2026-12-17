"""Persist private rounds, team rosters, ball state and seasonal receipts."""

from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_index, create_table, execute, named, run_ddl, table_columns
from pwm.db.roles import Role
from pwm.db.schema import migration

MAX_PREPARATION_SECONDS = 30
BALL_EDGE = 3
_POSITION = f"ball_position BETWEEN {1 - BALL_EDGE} AND {BALL_EDGE - 1}"
BALL_POSITION_SQL = f"INTEGER NOT NULL DEFAULT 0 CHECK ({_POSITION})"


class Round(Base):
    """Invitation, timed contest or completed result for two opposing sides."""

    __tablename__ = "local_rounds"
    __table_args__ = (
        CheckConstraint("first_id <> second_id"),
        CheckConstraint("deadline IS NOT NULL OR (first_score = 0 AND second_score = 0 AND finished = 0)"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    first_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    second_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    deadline: Mapped[int | None]
    preparation_seconds: Mapped[int] = mapped_column(
        CheckConstraint(f"preparation_seconds BETWEEN 0 AND {MAX_PREPARATION_SECONDS}"), server_default="0"
    )
    starts_at: Mapped[int | None]
    first_score: Mapped[int] = mapped_column(CheckConstraint("first_score IN (0, 1)"), server_default="0")
    second_score: Mapped[int] = mapped_column(CheckConstraint("second_score IN (0, 1)"), server_default="0")
    finished: Mapped[int] = mapped_column(CheckConstraint("finished IN (0, 1)"), server_default="0")
    finish_on_marker: Mapped[int] = mapped_column(CheckConstraint("finish_on_marker IN (0, 1)"), server_default="0")
    left_by: Mapped[int | None] = mapped_column(
        CheckConstraint("left_by IS NULL OR (finished = 1 AND left_by IN (first_id, second_id))")
    )
    season_id: Mapped[str | None] = mapped_column(Text)
    ball_version: Mapped[int | None] = mapped_column(CheckConstraint("ball_version >= 0"))
    ball_holder_id: Mapped[int | None]
    ball_position: Mapped[int] = mapped_column(CheckConstraint(_POSITION), server_default="0")
    ball_protected_until: Mapped[int | None]
    ball_goals: Mapped[str | None] = mapped_column(Text)
    match_profile: Mapped[str | None] = mapped_column(Text)


class Member(Base):
    """A player's side and personal result, retained even after leaving."""

    __tablename__ = "local_round_members"

    round_id: Mapped[int] = mapped_column(ForeignKey(Round.id, ondelete="CASCADE"), primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    side: Mapped[int] = mapped_column(CheckConstraint("side IN (1, 2)"))
    goals: Mapped[int] = mapped_column(CheckConstraint("goals >= 0"), server_default="0")
    departed: Mapped[int] = mapped_column(CheckConstraint("departed IN (0, 1)"), server_default="0")


class BallCast(Base):
    """A separate cooldown for each participant, round and action."""

    __tablename__ = "local_round_ball_casts"

    round_id: Mapped[int] = mapped_column(ForeignKey(Round.id, ondelete="CASCADE"), primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    action: Mapped[str] = mapped_column(Text, primary_key=True)
    ready_at: Mapped[int]


class Receipt(Base):
    """A season's reward already delivered to one participant."""

    __tablename__ = "local_round_season_receipts"

    season_id: Mapped[str] = mapped_column(Text, primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    item: Mapped[str] = mapped_column(Text)
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity > 0"))


class CujuEntry(Base):
    """Bind reconnection to the exact round and source lobby."""

    __tablename__ = "global_cuju_entries"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey(Round.id, ondelete="CASCADE"))
    lobby_class: Mapped[int]


CUJU_ENTRY_SCHEMA = create_table(CujuEntry)
_SCHEMA = (
    create_table(Round),
    create_index(Index("local_rounds_by_first", Round.first_id)),
    create_index(Index("local_rounds_by_second", Round.second_id)),
    create_table(Member),
    create_index(Index("local_round_members_by_character", Member.character_id)),
    create_table(BallCast),
    create_table(Receipt),
)


def initialize(database):
    """Create the durable records for tutorial rounds.

    Existing rounds retain their mode and outcomes and start with no ball
    protection. Only seasonal rounds count toward season totals.
    Reward receipts are independent of round history and unique for each season and character.
    Native cast deadlines are scoped to a round, participant, and action.

    Args:
        database: World session or standalone SQLite connection.
    """
    with migration(database):
        for statement in _SCHEMA:
            run_ddl(database, statement)
        columns = table_columns(database, Round.__tablename__)
        if "finish_on_marker" not in columns:
            run_ddl(
                database,
                """
                ALTER TABLE local_rounds ADD COLUMN finish_on_marker INTEGER NOT NULL DEFAULT 0
                CHECK (finish_on_marker IN (0, 1))
            """,
            )
        if "left_by" not in columns:
            run_ddl(
                database,
                """
                ALTER TABLE local_rounds ADD COLUMN left_by INTEGER
                CHECK (left_by IS NULL OR (finished = 1 AND left_by IN (first_id, second_id)))
            """,
            )
        if "season_id" not in columns:
            run_ddl(database, "ALTER TABLE local_rounds ADD COLUMN season_id TEXT")
        if "ball_version" not in columns:
            run_ddl(database, "ALTER TABLE local_rounds ADD COLUMN ball_version INTEGER CHECK (ball_version >= 0)")
        if "ball_holder_id" not in columns:
            run_ddl(database, "ALTER TABLE local_rounds ADD COLUMN ball_holder_id INTEGER")
        if "ball_position" not in columns:
            run_ddl(database, f"ALTER TABLE local_rounds ADD COLUMN ball_position {BALL_POSITION_SQL}")
        if "ball_protected_until" not in columns:
            run_ddl(database, "ALTER TABLE local_rounds ADD COLUMN ball_protected_until INTEGER")
        if "ball_goals" not in columns:
            run_ddl(database, "ALTER TABLE local_rounds ADD COLUMN ball_goals TEXT")
        if "match_profile" not in columns:
            run_ddl(database, "ALTER TABLE local_rounds ADD COLUMN match_profile TEXT")
        if "preparation_seconds" not in columns:
            run_ddl(
                database,
                f"""
                ALTER TABLE local_rounds ADD COLUMN preparation_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (preparation_seconds BETWEEN 0 AND {MAX_PREPARATION_SECONDS})
            """,
            )
        if "starts_at" not in columns:
            run_ddl(database, "ALTER TABLE local_rounds ADD COLUMN starts_at INTEGER")


def _leader(roles):
    """Match a round involving one of the selected leaders.

    Args:
        roles: Character IDs to match against the round.

    Returns:
        Predicate on either leader column.
    """
    return or_(Round.first_id.in_(roles), Round.second_id.in_(roles))


def _member(roles, *criteria):
    """Correlate a participant lookup with the outer round query.

    Args:
        roles: Character IDs to match against the round.
        *criteria: Additional filters on the matching member.

    Returns:
        An existence condition for a matching participant.
    """
    return exists().where(Member.round_id == Round.id, Member.character_id.in_(roles), *criteria)


def _playing(roles):
    """Include a leader in a direct contest or a current team member.

    Args:
        roles: Character IDs to match against the round.

    Returns:
        Predicate for active participation in the round.
    """
    return or_(and_(Round.ball_holder_id.is_(None), _leader(roles)), _member(roles, Member.departed == 0))


def has_active_round(database, roles, now, *, team_only=False):
    """Identify active participants, including the preparation period."""
    roles = tuple(roles)
    playing = _member(roles, Member.departed == 0) if team_only else _playing(roles)
    query = select(Round.id).where(Round.finished == 0, Round.deadline > now, playing).limit(1)
    return execute(database, query).fetchone() is not None


def count_characters(database, roles):
    """Validate all requested participants before creating the round."""
    return execute(database, select(func.count()).select_from(Character).where(Character.id.in_(roles))).fetchone()[0]


def create_team(database, first, second, deadline, goals):
    """Record both teams and their leaders in the caller's write transaction."""
    statement = insert(Round).values(
        first_id=first[0],
        second_id=second[0],
        deadline=deadline,
        ball_version=0,
        ball_holder_id=first[0],
        ball_goals=goals,
    )
    key = change_one(database, statement, "Could not save team round").lastrowid
    members = [
        dict(round_id=key, character_id=role, side=side)
        for side, team in enumerate((first, second), 1)
        for role in team
    ]
    if execute(database, insert(Member).values(members)).rowcount != len(members):
        raise IntegrityError("Could not save team round roster")
    return key


def roster(database, row):
    """List each leader before their teammates, including departed players."""
    query = (
        select(Member.character_id, Member.side, Member.goals)
        .where(Member.round_id == row["id"])
        .order_by(Member.side, Member.character_id.not_in((row["first_id"], row["second_id"])), Member.character_id)
    )
    return [tuple(member) for member in execute(database, query)]


def side(database, round_id, character_id):
    """Return no side once the character has left this round."""
    query = select(Member.side).where(
        Member.round_id == round_id, Member.character_id == character_id, Member.departed == 0
    )
    member = execute(database, query).fetchone()
    return member[0] if member else None


def holders(database, round_id, side, leader):
    """List active teammates in possession order."""
    query = (
        select(Member.character_id)
        .where(Member.round_id == round_id, Member.side == side, Member.departed == 0)
        .order_by(Member.character_id != leader, Member.character_id)
    )
    return [character_id for (character_id,) in execute(database, query)]


def _finalize(database, now, scope):
    """Close only overdue rounds within the caller's selection.

    Args:
        database: Transaction owned by the calling operation.
        now: Current world time in seconds.
        scope: Participant or season predicate restricting the update.
    """
    statement = (
        update(Round)
        .where(Round.finished == 0, Round.deadline <= now, scope)
        .values(finished=1)
        .execution_options(synchronize_session=False)
    )
    execute(database, statement)


def history(database, character_id, now):
    """Close due rounds and show former members only finished contests."""
    roles = (character_id,)
    _finalize(database, now, or_(_leader(roles), _member(roles)))
    visible = or_(
        and_(Round.ball_holder_id.is_(None), _leader(roles)),
        _member(roles, or_(Member.departed == 0, Round.finished == 1)),
    )
    return named(database, select(Round.__table__).where(visible).order_by(Round.id))


def season_results(database, season_id, now):
    """Include due contests so callers can detect a skipped finalization."""
    season = Round.season_id == season_id
    _finalize(database, now, season)
    return named(database, select(Round.__table__).where(season, or_(Round.finished == 1, Round.deadline <= now)))


def find(database, round_id, *, participant=None):
    """Read one round, optionally requiring current participation."""
    query = select(Round.__table__).where(Round.id == round_id)
    if participant is not None:
        query = query.where(_playing((participant,)))
    return named(database, query).fetchone()


def active_ball_round(database, character_id, now):
    """Find a single started contest without guessing between multiple matches."""
    query = (
        select(Round.id)
        .where(
            Round.ball_version.is_not(None),
            Round.finished == 0,
            Round.deadline > now,
            or_(Round.starts_at.is_(None), Round.starts_at <= now),
            _playing((character_id,)),
        )
        .limit(2)
    )
    matches = execute(database, query).fetchall()
    return matches[0][0] if len(matches) == 1 else None


def finish(database, round_id, *, left_by=None):
    """Finalize an open contest, optionally recording a forfeiting leader."""
    statement = update(Round).where(Round.id == round_id, Round.finished == 0).values(finished=1)
    if left_by is not None:
        statement = statement.values(left_by=left_by)
    change_one(
        database, statement, "Could not save round departure" if left_by is not None else "Could not finalize due round"
    )


def add_goal(database, round_id, character_id):
    """Record the personal goal in the same transaction as the team score."""
    statement = (
        update(Member)
        .where(Member.round_id == round_id, Member.character_id == character_id)
        .values(goals=Member.goals + 1)
    )
    change_one(database, statement, "Could not save personal ball goal")


def save_ball(database, round_id, version, **changes):
    """Refuse to overwrite the result of a competing move or a finished round."""
    statement = (
        update(Round).where(Round.id == round_id, Round.ball_version == version, Round.finished == 0).values(**changes)
    )
    message = "Could not save ball move" if "ball_position" in changes else "Could not save ball control"
    change_one(database, statement, message)


def reserve_cast(database, round_id, character_id, action, now, ready_at):
    """Start an action cooldown once its previous deadline has passed."""
    statement = insert(BallCast).values(round_id=round_id, character_id=character_id, action=action, ready_at=ready_at)
    statement = statement.on_conflict_do_update(
        index_elements=[BallCast.round_id, BallCast.character_id, BallCast.action],
        set_={"ready_at": statement.excluded.ready_at},
        where=BallCast.ready_at <= now,
    )
    return execute(database, statement).rowcount == 1


def depart(database, round_id, character_id):
    """Record the departure once, keeping the player's historical result."""
    statement = (
        update(Member)
        .where(Member.round_id == round_id, Member.character_id == character_id, Member.departed == 0)
        .values(departed=1)
    )
    change_one(database, statement, "Could not save team round departure")


def reassign(database, round_id, holder):
    """Clear protection and advance the version when a ball holder leaves."""
    statement = (
        update(Round)
        .where(Round.id == round_id)
        .values(ball_holder_id=holder, ball_version=Round.ball_version + 1, ball_protected_until=None)
    )
    change_one(database, statement, "Could not save round state after team departure")


def score(database, round_id, first, second, finished):
    """Record marker scores and the associated completion state together."""
    statement = (
        update(Round).where(Round.id == round_id).values(first_score=first, second_score=second, finished=finished)
    )
    change_one(database, statement, "Could not save round score")


def receipt(database, season_id, character_id):
    """Return a previously delivered reward on repeated claims."""
    query = select(Receipt.item, Receipt.quantity).where(
        Receipt.season_id == season_id, Receipt.character_id == character_id
    )
    return named(database, query).fetchone()


def save_receipt(database, season_id, character_id, item):
    """Record a paid reward within the transaction that updates the inventory."""
    statement = insert(Receipt).values(season_id=season_id, character_id=character_id, item=item, quantity=1)
    change_one(database, statement, "Could not save round season receipt")


def invite(database, first_id, second_id, **settings):
    """Persist all rules at invitation time."""
    statement = insert(Round).values(first_id=first_id, second_id=second_id, **settings)
    return change_one(database, statement, "Could not save round invitation").lastrowid


def schedule(database, round_id, deadline, starts_at):
    """Apply the accepted deadline and optional preparation time."""
    statement = update(Round).where(Round.id == round_id).values(deadline=deadline, starts_at=starts_at)
    change_one(database, statement, "Could not save round timing")


def save_cuju_entry(database, role_id, round_id, lobby_class):
    """Bind the character's next reconnect to this exact round and source lobby."""
    statement = insert(CujuEntry).values(character_id=role_id, round_id=round_id, lobby_class=lobby_class)
    statement = statement.on_conflict_do_update(
        index_elements=[CujuEntry.character_id],
        set_={"round_id": statement.excluded.round_id, "lobby_class": statement.excluded.lobby_class},
    )
    change_one(database, statement, "Could not save Cuju entry")


def restore_cuju(database, role_id, lobby_class):
    """Restore a known contest only for a valid roster member or private player."""
    query = (
        select(Round.id)
        .select_from(CujuEntry)
        .join(Round, Round.id == CujuEntry.round_id)
        .outerjoin(Member, and_(Member.round_id == Round.id, Member.character_id == CujuEntry.character_id))
        .where(
            CujuEntry.character_id == role_id,
            CujuEntry.lobby_class == lobby_class,
            or_(Member.departed == 0, and_(Member.character_id.is_(None), _leader((role_id,)))),
            Round.ball_version.is_not(None),
            Round.deadline.is_not(None),
            Round.id.between(1, 2147483647),
        )
    )
    saved = execute(database, query).fetchone()
    return saved[0] if saved else None


def cuju_entry(database, role_id):
    """Find a saved round and origin lobby for an arena transition."""
    query = select(CujuEntry.round_id, CujuEntry.lobby_class).where(CujuEntry.character_id == role_id)
    return execute(database, query).fetchone()


def departed(database, round_id, role_id):
    """Check if the participant has already left the round explicitly."""
    query = select(Member.round_id).where(
        Member.round_id == round_id, Member.character_id == role_id, Member.departed == 1
    )
    return execute(database, query).fetchone() is not None


def clear_cuju(database, role_id):
    """Remove a reentry only after the scene transition succeeds."""
    change_one(database, delete(CujuEntry).where(CujuEntry.character_id == role_id), "Could not clear Cuju entry")
