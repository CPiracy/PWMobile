"""Publish the authored competition standings to Global's ranking windows."""

from datetime import UTC, datetime, timedelta
from zlib import crc32

from pwm.db import guild as guild_store
from pwm.game import global_battle_standings as standings
from pwm.game import local_guild
from pwm.game.global_battle_standings import guild_league_history as guild_weeks
from pwm.game.local_round import active_season
from pwm.protocol.catalog import command_type, field_values
from pwm.protocol.global_wire import GAME_CONFIG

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
    config = command_type(GAME_CONFIG)
    date_fields = config(f1095=date, f1097=date).SerializeToString()
    cycle_fields = config(f1096=SUPREME_SEASON_DAYS, f1098=SUPREME_SEASON_DAYS).SerializeToString()
    return start, seasons[-1].ends_at, date_fields + cycle_fields


def clear_supreme_calendar():
    """Disable the client's season and round calculations after the last window."""
    return command_type(GAME_CONFIG)(f1096=0, f1098=0).SerializeToString()


def publish(handler, message, body, *, decoded=None):
    """Reply with a table or history visible to the active role.

    The legacy table reader kept the last kind and page when a query
    contained more than one selector for the same field.

    Args:
        handler: Current game connection.
        message: Command identifying the requested table or history.
        body: Original query bytes without transport framing.
        decoded: Query already parsed by the dispatcher, when available.
    """
    server, role_id = handler.server, handler.role_id
    if not handler.scene_acknowledged or handler.role_selection_pending:
        return
    if server.active_handler(handler.account, role_id) is not handler:
        return
    ranking = message == REQUEST_RANKING
    fields = field_values(message, body, decoded=decoded, last_scalar_wins=True)
    if fields is None:
        return
    kind, page = fields.get(1), fields.get(2, 0)
    if ranking and (kind not in (GUILD_RANK, SUPREME_WEEK, SUPREME_SEASON) or page < 0):
        return
    world = server.world
    with world.transaction() as database:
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
    guild_names = guild_store.guild_names(database)
    rows = [row for row in rows if row["guild_id"] in guild_names]
    pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
    ranking = command_type(RANKING)
    body = ranking(f1=kind, f2=page, f3=pages).SerializeToString()
    for row in rows[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        guild_id = row["guild_id"]
        body += ranking(
            f102=[guild_id], f103=[guild_names[guild_id]], f106=[row["wins"]], f117=[row["rank"]], f118=[world_id]
        ).SerializeToString()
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
    packet = command_type(reply)
    data = b"".join([packet(f1=score).SerializeToString(), *rows])
    checksum = crc32(data) & 0x7FFFFFFF
    trailer = packet(f5=checksum) if battles else packet(f4=checksum)
    return reply, data + trailer.SerializeToString()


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
            entries.append(command_type(RANK_HISTORY)(f2=[row["rank"] - 1], f3=[week["starts_at"]]).SerializeToString())
    return entries


def battle_fields(database, matches, guild_id):
    """Encode names, chronological round numbers, outcomes and points."""
    names = guild_store.leader_names(database)
    rows = []
    for index, match in enumerate(reversed(matches), 1):
        enemy = match["second_guild"] if match["first_guild"] == guild_id else match["first_guild"]
        winner = match["winner_guild"]
        result = 1 if winner is None else 0 if winner == guild_id else 2
        rows.append(
            command_type(BATTLE_HISTORY)(
                f2=[names.get(enemy, str(enemy))], f3=[index], f4=[result], f6=[int(winner == guild_id)]
            ).SerializeToString()
        )
    return rows[::-1]
