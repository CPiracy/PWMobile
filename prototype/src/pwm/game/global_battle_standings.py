"""Record practice battle results and report competition standings."""

from pwm.db import standings as store
from pwm.db.query import table_exists
from pwm.db.standings import GUILD_SCHEMA as GUILD_SCHEMA
from pwm.db.standings import SCHEMA as SCHEMA
from pwm.game.local_round import active_season

GUILD_LEAGUE_SCENE = 147
SUPREME_LEAGUE_SCENES = ("516", "3542")
WEEK_SECONDS = 7 * 24 * 60 * 60


def record(database, scene, battle, winner, *, guild_ids=None):
    """Record a final result exactly once in the settlement transaction.

    Args:
        database: Connection holding the settlement write lock.
        scene: Match scene and instance.
        battle: Authored schedule and army pair.
        winner: Winning army, or None for a draw.
        guild_ids: Guild pair in the same order as the scheduled armies, if known.

    Returns:
        True only when this transaction first records the match result.

    Raises:
        IntegrityError: A previous settlement conflicts or a write was ignored.
    """
    key = scene.class_id, scene.instance, battle.start_at
    first, second = sorted(army.id for army in battle.armies)
    result = first, second, winner.id if winner is not None else None
    guilds = None
    if guild_ids is not None:
        guilds = tuple(guild_ids)
        if battle.armies[0].id != first:
            guilds = guilds[::-1]
    return store.record(database, key, result, guilds)


def leaders(database, *, scene_class, seasons=None, at=None):
    """Rank recorded matches by start time in the selected season or across all time."""
    if (seasons is None) != (at is None):
        raise ValueError("Supply both a season calendar and a timestamp")
    start, end = None, None
    if seasons is not None:
        season = active_season(seasons, at)
        if season is None:
            return []
        start, end = season.starts_at, at
    return [dict(row) for row in store.rankings(database, start, end, scene_class=scene_class)]


def season_armies(database, seasons, at):
    """Report each active mode separately, without creating tables on a read."""
    if not table_exists(database, store.BattleResult.__tablename__):
        return {}
    season = active_season(seasons, at)
    if season is None:
        return {}
    modes = store.modes(database, season.starts_at, at)
    return {str(mode): leaders(database, scene_class=mode, seasons=seasons, at=at) for (mode,) in modes}


def season_guilds(database, seasons, at):
    """Rank the guilds recorded at settlement, ignoring matches without a known pair."""
    season = active_season(seasons, at)
    return {} if season is None else guilds_between(database, season.starts_at, at)


def guilds_between(database, start, at):
    """Rank recorded guilds by scene between two inclusive start times."""
    if not table_exists(database, store.BattleGuilds.__tablename__):
        return {}
    boards = {}
    for row in store.rankings(database, start, at):
        entry = dict(row)
        boards.setdefault(str(entry.pop("mode")), []).append(entry)
    return boards


def competition_boards(database, season, at, guilds_by_scene):
    """Build the Guild League history and the Supreme League season table."""
    boards = {}
    guild_ranking = guilds_by_scene.get(str(GUILD_LEAGUE_SCENE))
    if guild_ranking:
        boards["guild_league"] = {
            "ranking": guild_ranking,
            "weekly_history": guild_league_history(database, season, at),
        }

    ranking = supreme_ranking(guilds_by_scene)
    if ranking:
        boards["supreme_league"] = {"season_ranking": ranking}
    return boards


def supreme_ranking(guilds_by_scene):
    """Combine results from both Supreme League arenas into one ranking."""
    totals = {}
    for mode in SUPREME_LEAGUE_SCENES:
        for entry in guilds_by_scene.get(mode, ()):
            guild_id = entry["guild_id"]
            total = totals.setdefault(guild_id, {"guild_id": guild_id, "wins": 0, "losses": 0, "draws": 0})
            for result in ("wins", "losses", "draws"):
                total[result] += entry[result]
    ranking = sorted(totals.values(), key=lambda row: (-row["wins"], row["guild_id"]))
    ranks = {wins: rank for rank, wins in enumerate(sorted({row["wins"] for row in ranking}, reverse=True), 1)}
    return [row | {"rank": ranks[row["wins"]]} for row in ranking]


def week_start(season, at):
    """Return the start of the week containing at within the authored season."""
    return season.starts_at + (at - season.starts_at) // WEEK_SECONDS * WEEK_SECONDS


def guild_league_history(database, season, at):
    """Group final Guild League matches by seven-day windows from the season start."""
    weeks = {}
    for match in store.guild_history(database, GUILD_LEAGUE_SCENE, season, at):
        start = week_start(season, match["start_at"])
        week = weeks.setdefault(
            start, {"starts_at": start, "ends_at": min(start + WEEK_SECONDS, season.ends_at), "matches": []}
        )
        week["matches"].append(dict(match))
    return list(weeks.values())
