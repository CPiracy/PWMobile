"""Record practice battle results and report competition standings."""

from sqlite3 import IntegrityError

from pwm.game.local_round import active_season

GUILD_LEAGUE_SCENE = 147
SUPREME_LEAGUE_SCENES = ("516", "3542")
WEEK_SECONDS = 7 * 24 * 60 * 60

SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_battle_standings (
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        start_at INTEGER NOT NULL,
        first_army INTEGER NOT NULL,
        second_army INTEGER NOT NULL,
        winner INTEGER,
        PRIMARY KEY (scene_class, scene_instance, start_at),
        CHECK (first_army < second_army),
        CHECK (winner IS NULL OR winner IN (first_army, second_army))
    )
"""


GUILD_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_battle_guilds (
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        start_at INTEGER NOT NULL,
        first_guild INTEGER NOT NULL,
        second_guild INTEGER NOT NULL,
        PRIMARY KEY (scene_class, scene_instance, start_at),
        FOREIGN KEY (scene_class, scene_instance, start_at)
            REFERENCES global_battle_standings (scene_class, scene_instance, start_at),
        CHECK (first_guild > 0 AND second_guild > 0 AND first_guild != second_guild)
    )
"""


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
    existing = database.execute(
        """
        SELECT first_army, second_army, winner FROM global_battle_standings
        WHERE scene_class = ? AND scene_instance = ? AND start_at = ?
    """,
        key,
    ).fetchone()
    if existing is not None:
        if tuple(existing) != result:
            raise IntegrityError("Conflicting final army result")
        if guilds is not None:
            saved = database.execute(
                """
                SELECT first_guild, second_guild FROM global_battle_guilds
                WHERE scene_class = ? AND scene_instance = ? AND start_at = ?
            """,
                key,
            ).fetchone()
            if saved is None or tuple(saved) != guilds:
                raise IntegrityError("Conflicting final guild assignment")
        return False
    if (
        database.execute(
            """
        INSERT INTO global_battle_standings
            (scene_class, scene_instance, start_at, first_army, second_army, winner)
        VALUES (?, ?, ?, ?, ?, ?)
    """,
            (*key, *result),
        ).rowcount
        != 1
    ):
        raise IntegrityError("Missing army result")
    if (
        guilds is not None
        and database.execute(
            """
        INSERT INTO global_battle_guilds (scene_class, scene_instance, start_at, first_guild, second_guild)
        VALUES (?, ?, ?, ?, ?)
    """,
            (*key, *guilds),
        ).rowcount
        != 1
    ):
        raise IntegrityError("Missing guild assignment")
    return True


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
    return [
        dict(row)
        for row in database.execute(
            """
        WITH matches AS (
            SELECT first_army, second_army, winner FROM global_battle_standings
            WHERE scene_class = ?1 AND (?2 IS NULL OR start_at BETWEEN ?2 AND ?3)
        ), sides(army_id, winner) AS (
            SELECT first_army, winner FROM matches
            UNION ALL
            SELECT second_army, winner FROM matches
        )
        SELECT army_id, DENSE_RANK() OVER (ORDER BY COUNT(*) FILTER (WHERE winner = army_id) DESC) AS rank,
               COUNT(*) FILTER (WHERE winner = army_id) AS wins,
               COUNT(*) FILTER (WHERE winner != army_id) AS losses,
               COUNT(*) FILTER (WHERE winner IS NULL) AS draws
        FROM sides GROUP BY army_id ORDER BY rank, army_id
    """,
            (scene_class, start, end),
        )
    ]


def season_armies(database, seasons, at):
    """Report each active mode separately, without creating tables on a read."""
    if not database.execute("SELECT 1 FROM sqlite_schema WHERE name = 'global_battle_standings'").fetchone():
        return {}
    season = active_season(seasons, at)
    if season is None:
        return {}
    modes = database.execute(
        """
        SELECT DISTINCT scene_class FROM global_battle_standings
        WHERE start_at BETWEEN ? AND ? ORDER BY scene_class
    """,
        (season.starts_at, at),
    )
    return {str(mode): leaders(database, scene_class=mode, seasons=seasons, at=at) for (mode,) in modes}


def season_guilds(database, seasons, at):
    """Rank the guilds recorded at settlement, ignoring matches without a known pair."""
    season = active_season(seasons, at)
    return {} if season is None else guilds_between(database, season.starts_at, at)


def guilds_between(database, start, at):
    """Rank recorded guilds by scene between two inclusive start times."""
    if not database.execute("SELECT 1 FROM sqlite_schema WHERE name = 'global_battle_guilds'").fetchone():
        return {}
    boards = {}
    for row in database.execute(
        """
        WITH matches AS (
            SELECT scene_class, first_guild, second_guild, first_army, second_army, winner
            FROM global_battle_standings JOIN global_battle_guilds USING (scene_class, scene_instance, start_at)
            WHERE start_at BETWEEN ? AND ?
        ), sides(mode, guild_id, army, winner) AS (
            SELECT scene_class, first_guild, first_army, winner FROM matches
            UNION ALL
            SELECT scene_class, second_guild, second_army, winner FROM matches
        )
        SELECT mode, guild_id,
               DENSE_RANK() OVER (PARTITION BY mode ORDER BY COUNT(*) FILTER (WHERE winner = army) DESC) AS rank,
               COUNT(*) FILTER (WHERE winner = army) AS wins,
               COUNT(*) FILTER (WHERE winner != army) AS losses,
               COUNT(*) FILTER (WHERE winner IS NULL) AS draws
        FROM sides GROUP BY mode, guild_id ORDER BY mode, rank, guild_id
    """,
        (start, at),
    ):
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
    for match in database.execute(
        """
        SELECT scene_instance, start_at, first_guild, second_guild,
               CASE winner WHEN first_army THEN first_guild WHEN second_army THEN second_guild END AS winner_guild
        FROM global_battle_standings JOIN global_battle_guilds USING (scene_class, scene_instance, start_at)
        WHERE scene_class = ? AND start_at >= ? AND start_at < ? AND start_at <= ?
        ORDER BY start_at DESC, scene_instance
        """,
        (GUILD_LEAGUE_SCENE, season.starts_at, season.ends_at, at),
    ):
        start = week_start(season, match["start_at"])
        week = weeks.setdefault(
            start, {"starts_at": start, "ends_at": min(start + WEEK_SECONDS, season.ends_at), "matches": []}
        )
        week["matches"].append(dict(match))
    return list(weeks.values())
