"""Publish the authored competition standings to Global's ranking windows."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from zlib import crc32

from pwm.game import global_battle_standings as standings
from pwm.game import local_guild
from pwm.game.local_round import active_season
from pwm.protocol.global_wire import blob, integer, scalar_fields

REQUEST_RANKING = 12802
RANKING = 11156
REQUEST_RANK_HISTORY = 11600
RANK_HISTORY = 10378
REQUEST_BATTLE_HISTORY = 10361
BATTLE_HISTORY = 12666
COMMANDS = {REQUEST_RANKING, REQUEST_RANK_HISTORY, REQUEST_BATTLE_HISTORY}
OPEN_RANK_FIELD = 8
GUILD_CREATE_LEVEL_FIELD = 215
GUILD_LEVEL_REQUIREMENT = 17
GUILD_WAR_OPEN_TYPE_FIELD = 300
NORMAL_GUILD_WAR = 1
GUILD_RANK = 16
SUPREME_WEEK = 120
SUPREME_SEASON = 121
SUPREME_REFERENCE_FIELDS = (1095, 1097)
SUPREME_CYCLE_FIELDS = (1096, 1098)
SUPREME_SEASON_DAYS = 56
LOCAL_CLIENT_WORLD_ID = 9999
LOCAL_CLIENT_UTC_OFFSET = 8 * 3600
PAGE_SIZE = 10


def supreme_calendar(seasons, world_id):
    """Encode the contiguous calendar supported by the Global Supreme League panel.

    Args:
        seasons: Authored UTC windows, already ordered and validated.
        world_id: Selected game's client world ID.

    Returns:
        Start, exclusive end and 12035 fields, or None for an unsupported calendar.
    """
    if world_id != LOCAL_CLIENT_WORLD_ID or not seasons:
        return None
    start = seasons[0].starts_at
    cycle_seconds = SUPREME_SEASON_DAYS * 86_400
    if (start + LOCAL_CLIENT_UTC_OFFSET) % 86_400 or any(
        window.starts_at != start + index * cycle_seconds or window.ends_at != window.starts_at + cycle_seconds
        for index, window in enumerate(seasons)
    ):
        return None
    try:
        reference = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=start + LOCAL_CLIENT_UTC_OFFSET)
    except OverflowError:
        return None
    date = int(reference.strftime("%Y%m%d000000"))
    date_fields = b"".join(integer(field, date) for field in SUPREME_REFERENCE_FIELDS)
    cycle_fields = b"".join(integer(field, SUPREME_SEASON_DAYS) for field in SUPREME_CYCLE_FIELDS)
    return start, seasons[-1].ends_at, date_fields + cycle_fields


def clear_supreme_calendar():
    """Disable the client's season and round calculations after the last window."""
    return b"".join(integer(field, 0) for field in SUPREME_CYCLE_FIELDS)


def publish(handler, message, body):
    """Reply with a table or history visible to the active role."""
    server, role_id = handler.server, handler.role_id
    if not handler.scene_acknowledged or handler.role_selection_pending:
        return
    if server.active_handler(handler.account, role_id) is not handler:
        return
    ranking = message == REQUEST_RANKING
    try:
        fields = dict(scalar_fields(body, wire_types={1: 0, 2: 0} if ranking else {1: 0}))
    except (ValueError, IndexError):
        return
    kind, page = fields.get(1), fields.get(2, 0)
    if ranking and (kind not in (GUILD_RANK, SUPREME_WEEK, SUPREME_SEASON) or page >= 2**31):
        return
    world = server.world
    with closing(world.connect()) as database, database:
        database.execute("BEGIN")
        now = int(world.clock())
        season = active_season(world.round_seasons, now)
        if ranking:
            response = RANKING, ranking_packet(database, season, now, kind, page, server.world_id)
        else:
            guild = local_guild.membership(database, role_id)
            response = history_packet(database, world.round_seasons, season, now, guild, message)
    handler.reply(*response)


def ranking_packet(database, season, now, kind, page, world_id):
    """Encode the requested page with the original parallel ranking fields."""
    rows = []
    if season is not None:
        start = standings.week_start(season, now) if kind != SUPREME_SEASON else season.starts_at
        by_scene = standings.guilds_between(database, start, now)
        rows = (
            by_scene.get(str(standings.GUILD_LEAGUE_SCENE), ())
            if kind == GUILD_RANK
            else standings.supreme_ranking(by_scene)
        )
    guild_names = dict(database.execute("SELECT id, name FROM local_guilds"))
    rows = [row for row in rows if row["guild_id"] in guild_names]
    pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
    body = integer(1, kind) + integer(2, page) + integer(3, pages)
    for row in rows[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        guild_id = row["guild_id"]
        body += (
            integer(102, guild_id)
            + blob(103, guild_names[guild_id].encode())
            + integer(106, row["wins"])
            + integer(117, row["rank"])
            + integer(118, world_id)
        )
    return body


def history_packet(database, seasons, season, now, guild, message):
    """Encode the requesting guild's weekly standings or latest week's battles."""
    rows = []
    battles = message == REQUEST_BATTLE_HISTORY
    reply = BATTLE_HISTORY if battles else RANK_HISTORY
    score = 0
    if guild is not None:
        past = next((window for window in reversed(seasons) if window.ends_at <= now), None)
        earliest = season or past
        week = () if earliest is None else guild_weeks(database, earliest, min(now, earliest.ends_at - 1))
        if week:
            current_at = min(now, earliest.ends_at - 1)
            current_start = standings.week_start(earliest, current_at)
            current = next((period for period in week if period["starts_at"] == current_start), None)
            if current is not None:
                matches = guild_matches(current, guild["id"])
                score = sum(match["winner_guild"] == guild["id"] for match in matches)
                if battles:
                    rows = battle_fields(database, matches, guild["id"])
        if not battles and earliest is not None:
            rows = rank_history_fields(database, week, guild["id"])
            if past is not None and past != earliest:
                rows.extend(rank_history_fields(database, guild_weeks(database, past, past.ends_at - 1), guild["id"]))
    data = b"".join([integer(1, score), *rows])
    return reply, data + integer(5 if battles else 4, crc32(data) & 0x7FFFFFFF)


def guild_weeks(database, season, at):
    """Read match weeks only when the persisted guild table exists."""
    if not database.execute("SELECT 1 FROM sqlite_schema WHERE name = 'global_battle_guilds'").fetchone():
        return ()
    return standings.guild_league_history(database, season, at)


def guild_matches(week, guild_id):
    """Return only the requesting guild's own match results in that week."""
    return [match for match in week["matches"] if guild_id in (match["first_guild"], match["second_guild"])]


def rank_history_fields(database, weeks, guild_id):
    """Encode each week's zero-based place and start time for the Guild History tab."""
    entries = []
    for week in weeks:
        if guild_matches(week, guild_id):
            last_start = week["matches"][0]["start_at"]
            board = standings.guilds_between(database, week["starts_at"], last_start)[str(standings.GUILD_LEAGUE_SCENE)]
            row = next(row for row in board if row["guild_id"] == guild_id)
            entries.append(integer(2, row["rank"] - 1) + integer(3, week["starts_at"]))
    return entries


def battle_fields(database, matches, guild_id):
    """Encode names, chronological round numbers, outcomes and points."""
    names = dict(database.execute("SELECT g.id, c.name FROM local_guilds g JOIN characters c ON c.id = g.leader_id"))
    rows = []
    for index, match in enumerate(reversed(matches), 1):
        enemy = match["second_guild"] if match["first_guild"] == guild_id else match["first_guild"]
        winner = match["winner_guild"]
        result = 1 if winner is None else 0 if winner == guild_id else 2
        rows.append(
            blob(2, names.get(enemy, str(enemy)).encode())
            + integer(3, index)
            + integer(4, result)
            + integer(6, int(winner == guild_id))
        )
    return rows[::-1]
