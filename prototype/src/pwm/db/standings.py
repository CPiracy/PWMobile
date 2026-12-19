"""Persist final match scores and query army and guild leaderboards."""

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, case, func, insert, select, union_all
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import change_one, create_table, execute, named, table_exists


class BattleResult(Base):
    """One final result per scene instance and scheduled start."""

    __tablename__ = "global_battle_standings"
    __table_args__ = (
        CheckConstraint("first_army < second_army"),
        CheckConstraint("winner IS NULL OR winner IN (first_army, second_army)"),
    )

    scene_class: Mapped[int] = mapped_column(primary_key=True)
    scene_instance: Mapped[int] = mapped_column(primary_key=True)
    start_at: Mapped[int] = mapped_column(primary_key=True)
    first_army: Mapped[int]
    second_army: Mapped[int]
    winner: Mapped[int | None]


class BattleGuilds(Base):
    """Guild membership at settlement, in the same order as the armies."""

    __tablename__ = "global_battle_guilds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_class", "scene_instance", "start_at"],
            [BattleResult.scene_class, BattleResult.scene_instance, BattleResult.start_at],
        ),
        CheckConstraint("first_guild > 0 AND second_guild > 0 AND first_guild != second_guild"),
    )

    scene_class: Mapped[int] = mapped_column(primary_key=True)
    scene_instance: Mapped[int] = mapped_column(primary_key=True)
    start_at: Mapped[int] = mapped_column(primary_key=True)
    first_guild: Mapped[int]
    second_guild: Mapped[int]


SCHEMA = create_table(BattleResult)
GUILD_SCHEMA = create_table(BattleGuilds)


def saved_result(database, key):
    """Read both armies and the winner in the current transaction."""
    mode, instance, start = key
    result = BattleResult
    query = select(result.first_army, result.second_army, result.winner).where(
        result.scene_class == mode, result.scene_instance == instance, result.start_at == start
    )
    return execute(database, query).fetchone()


def record(database, key, result, guilds):
    """Reject conflicting replays and require both scheduled writes to persist."""
    mode, instance, start = key
    identity = dict(scene_class=mode, scene_instance=instance, start_at=start)
    existing = saved_result(database, key)
    if existing is not None:
        if tuple(existing) != result:
            raise IntegrityError("Conflicting final army result")
        if guilds is not None:
            query = select(BattleGuilds.first_guild, BattleGuilds.second_guild).filter_by(**identity)
            saved = execute(database, query).fetchone()
            if saved is None or tuple(saved) != guilds:
                raise IntegrityError("Conflicting final guild assignment")
        return False
    first, second, winner = result
    row = insert(BattleResult.__table__).values(**identity, first_army=first, second_army=second, winner=winner)
    change_one(database, row, "Missing army result")
    if guilds is not None:
        assignment = insert(BattleGuilds.__table__).values(**identity, first_guild=guilds[0], second_guild=guilds[1])
        change_one(database, assignment, "Missing guild assignment")
    return True


def modes(database, start, end):
    """List completed match modes, including an empty result before the first installation."""
    if not table_exists(database, BattleResult):
        return ()
    result = BattleResult
    return execute(
        database,
        select(result.scene_class).distinct().where(result.start_at.between(start, end)).order_by(result.scene_class),
    )


def rankings(database, start, end, *, scene_class=None):
    """Rank both sides by wins. Guild tables partition the results by scene."""
    result = BattleResult
    matches = select(result.scene_class, result.first_army, result.second_army, result.winner)
    guilds = scene_class is None
    if guilds:
        if not table_exists(database, BattleGuilds):
            return ()
        matches = matches.add_columns(BattleGuilds.first_guild, BattleGuilds.second_guild).join_from(
            result, BattleGuilds
        )
    else:
        matches = matches.where(result.scene_class == scene_class)
    if start is not None:
        matches = matches.where(result.start_at.between(start, end))
    rows = matches.cte("matches").c
    first = select(rows.first_army.label("army"), rows.winner)
    second = select(rows.second_army, rows.winner)
    if guilds:
        first = first.add_columns(rows.scene_class.label("mode"), rows.first_guild.label("guild_id"))
        second = second.add_columns(rows.scene_class, rows.second_guild)
    sides = union_all(first, second).cte("sides").c
    wins = func.count().filter(sides.winner == sides.army)
    rank = func.dense_rank().over(partition_by=sides.mode if guilds else None, order_by=wins.desc()).label("rank")
    keys = (sides.mode, sides.guild_id) if guilds else (sides.army.label("army_id"),)
    order = (sides.mode, rank, sides.guild_id) if guilds else (rank, sides.army)
    query = (
        select(
            *keys,
            rank,
            wins.label("wins"),
            func.count().filter(sides.winner != sides.army).label("losses"),
            func.count().filter(sides.winner.is_(None)).label("draws"),
        )
        .group_by(*keys)
        .order_by(*order)
    )
    return named(database, query)


def guild_history(database, scene, season, at):
    """Return guild results newest first, or no rows for an army-only world."""
    if not table_exists(database, BattleGuilds):
        return ()
    result, guilds = BattleResult, BattleGuilds
    winner = case(
        (result.winner == result.first_army, guilds.first_guild),
        (result.winner == result.second_army, guilds.second_guild),
    )
    query = (
        select(
            result.scene_instance,
            result.start_at,
            guilds.first_guild,
            guilds.second_guild,
            winner.label("winner_guild"),
        )
        .join_from(result, guilds)
        .where(
            result.scene_class == scene,
            result.start_at >= season.starts_at,
            result.start_at < season.ends_at,
            result.start_at <= at,
        )
        .order_by(result.start_at.desc(), result.scene_instance)
    )
    return named(database, query)
