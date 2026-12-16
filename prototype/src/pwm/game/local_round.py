"""Run timed private and team rounds in the tutorial world."""

import json
from collections import defaultdict
from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game import local_campaign as campaign
from pwm.game.local_rules import require

ROUND_SECONDS = 30
TEAM_GOAL_TARGET = 3
MAX_PREPARATION_SECONDS = 30
BALL_EDGE = 3
BALL_PROTECTION_SECONDS = 5
BALL_CAST_COOLDOWN_SECONDS = 10
BALL_POSITION_SQL = f"INTEGER NOT NULL DEFAULT 0 CHECK (ball_position BETWEEN {1 - BALL_EDGE} AND {BALL_EDGE - 1})"


@dataclass(frozen=True)
class SeasonWindow:
    """One season open between two UTC Unix timestamps."""

    starts_at: int
    ends_at: int
    reward: str | None = None

    @property
    def id(self):
        """Return the stable identifier for these UTC bounds."""
        return f"{self.starts_at}:{self.ends_at}"


def configure_seasons(config):
    """Validate and sort the authored UTC windows for tutorial rounds.

    Each window may offer a tonic from the tutorial scenario.

    Args:
        config: JSON array of windows, or None to disable seasonal rounds.

    Returns:
        Season windows ordered by start time.

    Raises:
        ValueError: A provided profile is empty, malformed, or overlapping.
    """
    if config is None:
        return ()
    if not isinstance(config, list) or not config:
        raise ValueError("--round-seasons requires a nonempty JSON array")
    seasons = []
    bounds = {"starts_at", "ends_at"}
    for window in config:
        if not isinstance(window, dict) or window.keys() not in (bounds, bounds | {"reward"}):
            raise ValueError("A round season requires starts_at and ends_at, with an optional reward")
        start, end = window["starts_at"], window["ends_at"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end < 2**63:
            raise ValueError("Round season bounds must be increasing UTC Unix seconds")
        reward = window.get("reward")
        if "reward" in window and reward != "tonic":
            raise ValueError("A round season reward must be tonic")
        seasons.append(SeasonWindow(start, end, reward))
    seasons.sort(key=lambda season: season.starts_at)
    if any(first.ends_at > second.starts_at for first, second in zip(seasons, seasons[1:])):
        raise ValueError("Round season windows must not overlap")
    return tuple(seasons)


def active_season(seasons, now):
    """Find the window containing the current time, including its start.

    Args:
        seasons: Configured season windows.
        now: Current UTC Unix time in seconds.

    Returns:
        The active season window, or None outside the schedule.
    """
    return next((season for season in seasons if season.starts_at <= now < season.ends_at), None)


def season_tally(season, round_views, character_id):
    """Count the selected character's existing final results for one window.

    Args:
        season: Window to report, or None if no window applies.
        round_views: The selected character's authorized round snapshots.
        character_id: Character whose wins, losses, and draws are counted.

    Returns:
        Season bounds and tally, or None when the window is absent.
    """
    if season is None:
        return None
    season_id = season.id
    tally = {
        "id": season_id,
        "starts_at": season.starts_at,
        "ends_at": season.ends_at,
        "wins": 0,
        "losses": 0,
        "draws": 0,
    }
    for round_view in round_views:
        result = round_view["result"]
        if round_view.get("season_id") != season_id or result is None:
            continue
        if result["draw"]:
            tally["draws"] += 1
        elif result["winner_id"] == character_id:
            tally["wins"] += 1
        else:
            tally["losses"] += 1
    return tally


def initialize(database):
    """Create the durable records for tutorial rounds.

    Existing rounds retain their mode and outcomes and start with no ball
    protection. Only seasonal rounds count toward season totals.
    Reward receipts are independent of round history and unique for each season and character.
    Native cast deadlines are scoped to a round, participant, and action.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    database.executescript(f"""
        CREATE TABLE IF NOT EXISTS local_rounds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            second_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            deadline INTEGER,
            preparation_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (preparation_seconds BETWEEN 0 AND {MAX_PREPARATION_SECONDS}),
            starts_at INTEGER,
            first_score INTEGER NOT NULL DEFAULT 0 CHECK (first_score IN (0, 1)),
            second_score INTEGER NOT NULL DEFAULT 0 CHECK (second_score IN (0, 1)),
            finished INTEGER NOT NULL DEFAULT 0 CHECK (finished IN (0, 1)),
            finish_on_marker INTEGER NOT NULL DEFAULT 0 CHECK (finish_on_marker IN (0, 1)),
            left_by INTEGER CHECK (left_by IS NULL OR (finished = 1 AND left_by IN (first_id, second_id))),
            season_id TEXT,
            ball_version INTEGER CHECK (ball_version >= 0),
            ball_holder_id INTEGER,
            ball_position {BALL_POSITION_SQL},
            ball_protected_until INTEGER,
            ball_goals TEXT,
            match_profile TEXT,
            CHECK (first_id <> second_id),
            CHECK (deadline IS NOT NULL OR (first_score = 0 AND second_score = 0 AND finished = 0))
        );
        CREATE INDEX IF NOT EXISTS local_rounds_by_first ON local_rounds (first_id);
        CREATE INDEX IF NOT EXISTS local_rounds_by_second ON local_rounds (second_id);
        CREATE TABLE IF NOT EXISTS local_round_members (
            round_id INTEGER NOT NULL REFERENCES local_rounds (id) ON DELETE CASCADE,
            character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            side INTEGER NOT NULL CHECK (side IN (1, 2)),
            goals INTEGER NOT NULL DEFAULT 0 CHECK (goals >= 0),
            departed INTEGER NOT NULL DEFAULT 0 CHECK (departed IN (0, 1)),
            PRIMARY KEY (round_id, character_id)
        );
        CREATE INDEX IF NOT EXISTS local_round_members_by_character ON local_round_members (character_id);
        CREATE TABLE IF NOT EXISTS local_round_ball_casts (
            round_id INTEGER NOT NULL REFERENCES local_rounds (id) ON DELETE CASCADE,
            character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            action TEXT NOT NULL,
            ready_at INTEGER NOT NULL,
            PRIMARY KEY (round_id, character_id, action)
        );
        CREATE TABLE IF NOT EXISTS local_round_season_receipts (
            season_id TEXT NOT NULL,
            character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            item TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            PRIMARY KEY (season_id, character_id)
        );
    """)
    with database:
        database.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in database.execute("PRAGMA table_info(local_rounds)")}
        if "finish_on_marker" not in columns:
            database.execute("""
                ALTER TABLE local_rounds ADD COLUMN finish_on_marker INTEGER NOT NULL DEFAULT 0
                CHECK (finish_on_marker IN (0, 1))
            """)
        if "left_by" not in columns:
            database.execute("""
                ALTER TABLE local_rounds ADD COLUMN left_by INTEGER
                CHECK (left_by IS NULL OR (finished = 1 AND left_by IN (first_id, second_id)))
            """)
        if "season_id" not in columns:
            database.execute("ALTER TABLE local_rounds ADD COLUMN season_id TEXT")
        if "ball_version" not in columns:
            database.execute("ALTER TABLE local_rounds ADD COLUMN ball_version INTEGER CHECK (ball_version >= 0)")
        if "ball_holder_id" not in columns:
            database.execute("ALTER TABLE local_rounds ADD COLUMN ball_holder_id INTEGER")
        if "ball_position" not in columns:
            database.execute(f"ALTER TABLE local_rounds ADD COLUMN ball_position {BALL_POSITION_SQL}")
        if "ball_protected_until" not in columns:
            database.execute("ALTER TABLE local_rounds ADD COLUMN ball_protected_until INTEGER")
        if "ball_goals" not in columns:
            database.execute("ALTER TABLE local_rounds ADD COLUMN ball_goals TEXT")
        if "match_profile" not in columns:
            database.execute("ALTER TABLE local_rounds ADD COLUMN match_profile TEXT")
        if "preparation_seconds" not in columns:
            database.execute(f"""
                ALTER TABLE local_rounds ADD COLUMN preparation_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (preparation_seconds BETWEEN 0 AND {MAX_PREPARATION_SECONDS})
            """)
        if "starts_at" not in columns:
            database.execute("ALTER TABLE local_rounds ADD COLUMN starts_at INTEGER")


def has_active_round(database, roles, now):
    """Check whether any supplied role has a current or preparing round.

    Args:
        database: SQLite connection holding the admission transaction.
        roles: Character IDs to check across private and team rounds.
        now: Current server time in seconds.

    Returns:
        Whether at least one role still participates in an accepted round.
    """
    placeholders = ", ".join("?" for _ in roles)
    return (
        database.execute(
            f"""
        SELECT 1 FROM local_rounds
        WHERE finished = 0 AND deadline > ? AND (
            (ball_holder_id IS NULL AND (first_id IN ({placeholders}) OR second_id IN ({placeholders})))
            OR EXISTS (SELECT 1 FROM local_round_members
                       WHERE round_id = local_rounds.id AND departed = 0 AND character_id IN ({placeholders}))
        ) LIMIT 1
    """,
            (now, *roles, *roles, *roles),
        ).fetchone()
        is not None
    )


def start_team_round(database, first, second, now):
    """Start a timed local ball round with two three-player teams.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        first: Three distinct side-one character IDs, leader first.
        second: Three distinct side-two character IDs, leader first.
        now: Current server time in seconds.

    Returns:
        The new round ID.

    Raises:
        local_rules.RuleError: The roster is invalid or a member already has a round.
        IntegrityError: A round or member could not be saved.
    """
    roles = (*first, *second)
    require(
        len(first) == len(second) == 3
        and all(type(role) is int and 0 < role < 2**63 for role in roles)
        and len(set(roles)) == 6,
        "invalid_round_roster",
        400,
    )
    require(
        database.execute("SELECT count(*) FROM characters WHERE id IN (?, ?, ?, ?, ?, ?)", roles).fetchone()[0] == 6,
        "character_not_found",
        404,
    )
    require(not has_active_round(database, roles, now), "round_already_active")
    saved = database.execute(
        """
        INSERT INTO local_rounds (first_id, second_id, deadline, ball_version, ball_holder_id, ball_goals)
        VALUES (?, ?, ?, 0, ?, ?)
    """,
        (first[0], second[0], now + ROUND_SECONDS, first[0], json.dumps([TEAM_GOAL_TARGET, 0, 0])),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save team round")
    round_id = saved.lastrowid
    members = database.executemany(
        """
        INSERT INTO local_round_members (round_id, character_id, side) VALUES (?, ?, ?)
    """,
        ((round_id, role, side) for side, team in enumerate((first, second), 1) for role in team),
    )
    if members.rowcount != 6:
        raise IntegrityError("Could not save team round roster")
    return round_id


def ball_roster(database, row):
    """Return the match roster with personal goals and leaders first.

    Args:
        database: SQLite connection holding the round snapshot.
        row: Round record visible to the requesting character.

    Returns:
        List of (character ID, side, goals) triples, ordered by side, with each
        leader first and teammates in ID order. Departed members remain listed.
    """
    if row["ball_holder_id"] is None:
        _, first, second = ball_scores(row)
        return [(row["first_id"], 1, first), (row["second_id"], 2, second)]
    return [
        tuple(member)
        for member in database.execute(
            """
        SELECT character_id, side, goals FROM local_round_members
        WHERE round_id = ? ORDER BY side, character_id NOT IN (?, ?), character_id
    """,
            (row["id"], row["first_id"], row["second_id"]),
        )
    ]


def ball_side(database, row, character_id):
    """Return the participating character's side, rejecting inactive members.

    Args:
        database: SQLite connection holding the round snapshot.
        row: The round record.
        character_id: Local character requesting a ball action.

    Returns:
        One for the first side or two for the second.

    Raises:
        local_rules.RuleError: The character cannot act in this round.
    """
    if row["ball_holder_id"] is None:
        require(character_id in (row["first_id"], row["second_id"]), "round_not_found", 404)
        return 1 if character_id == row["first_id"] else 2
    member = database.execute(
        """
        SELECT side FROM local_round_members WHERE round_id = ? AND character_id = ? AND departed = 0
    """,
        (row["id"], character_id),
    ).fetchone()
    require(member is not None, "round_not_found", 404)
    return member["side"]


def team_holders(database, row, side):
    """List the available holders for a side, with its leader first.

    Args:
        database: SQLite connection holding the round snapshot.
        row: The team round record.
        side: One for the first team or two for the second.

    Returns:
        Active character IDs in leader-first order, then by ID.
    """
    leader = row["first_id"] if side == 1 else row["second_id"]
    return [
        member[0]
        for member in database.execute(
            """
        SELECT character_id FROM local_round_members WHERE round_id = ? AND side = ? AND departed = 0
        ORDER BY character_id <> ?, character_id
    """,
            (row["id"], side, leader),
        )
    ]


def ball_turn(row):
    """Return the participant allowed to move the ball at this version.

    Args:
        row: Round record with a ball version.

    Returns:
        The character ID for the current turn.
    """
    if row["ball_holder_id"] is not None:
        return row["ball_holder_id"]
    return row["second_id"] if row["ball_version"] % 2 else row["first_id"]


def ball_snapshot(row, status, now):
    """Include the shared ball state for the authored ball mode.

    Args:
        row: An authorized round record.
        status: Current lifecycle status.
        now: Current server time in seconds.

    Returns:
        Ball-mode fields with any active protection, or an empty mapping for a marker round.
    """
    if row["ball_version"] is None:
        return {}
    ball = {
        "position": row["ball_position"],
        "version": row["ball_version"],
        "turn_id": ball_turn(row) if status == "active" else None,
    }
    until = row["ball_protected_until"]
    if status == "active" and until is not None and now < until:
        ball["protected_until"] = until
    return {"mode": "ball", "ball": ball}


def ball_scores(row):
    """Return the optional target and both scores, including legacy rounds."""
    if row["ball_goals"] is not None:
        return json.loads(row["ball_goals"])
    return None, row["first_score"], row["second_score"]


def validate_ball_match_profile(profile, mode):
    """Validate the display details proposed with a private ball invitation.

    Args:
        profile: Optional location and two team names chosen for this match.
        mode: Round mode selected by the inviter.

    Raises:
        RuleError: The profile does not describe a valid ball match.
    """
    require(
        mode == "ball" and isinstance(profile, dict) and profile.keys() == {"location", "teams"},
        "invalid_round_mode",
        400,
    )
    location, teams = profile["location"], profile["teams"]
    require(
        isinstance(location, str)
        and location.strip()
        and len(location) <= 64
        and isinstance(teams, list)
        and len(teams) == 2,
        "invalid_round_mode",
        400,
    )
    require(
        all(isinstance(name, str) and name.strip() and len(name) <= 32 for name in teams) and teams[0] != teams[1],
        "invalid_round_mode",
        400,
    )


def view(database, row, now):
    """Report round timing, play state, scores, and the final outcome.

    The participants use the same stored start and deadline. The server
    publishes the marker only once play becomes available.

    Args:
        database: SQLite connection holding the round snapshot.
        row: An authorized round record.
        now: Current server time in seconds.

    Returns:
        A JSON-ready snapshot shared by the participants.
    """
    deadline = row["deadline"]
    starts_at = row["starts_at"]
    target_score, first, second = ball_scores(row)
    match = json.loads(row["match_profile"]) if row["match_profile"] is not None else None
    status = "pending" if deadline is None else "active"
    remaining = None if deadline is None else max(0, deadline - now)
    if starts_at is not None and now < starts_at:
        status, remaining = "preparing", starts_at - now
    result = None
    if row["finished"]:
        status, remaining = "finished", 0
        left_by = row["left_by"]
        if left_by is None:
            winner = row["first_id"] if first > second else row["second_id"]
            result = {"winner_id": None if first == second else winner, "draw": first == second}
        else:
            winner = row["second_id"] if left_by == row["first_id"] else row["first_id"]
            result = {"winner_id": winner, "draw": False, "left_by": left_by}
    players = [{"character_id": row["first_id"], "score": first}, {"character_id": row["second_id"], "score": second}]
    team_scores = {}
    if row["ball_holder_id"] is not None:
        players = [
            {"character_id": role, "side": side, "score": goals} for role, side, goals in ball_roster(database, row)
        ]
        team_scores = {"team_scores": [{"side": 1, "score": first}, {"side": 2, "score": second}]}
    return {
        "id": row["id"],
        "status": status,
        "deadline": deadline,
        "remaining": remaining,
        "players": players,
        **team_scores,
        "marker": f"marker-{row['id']}" if status == "active" and row["ball_version"] is None else None,
        "result": result,
        **ball_snapshot(row, status, now),
        **({"target_score": target_score} if target_score is not None else {}),
        **(
            {
                "match": {
                    "location": match["location"],
                    "teams": [
                        {"name": match["teams"][0], "score": first},
                        {"name": match["teams"][1], "score": second},
                    ],
                }
            }
            if match is not None
            else {}
        ),
        **({"finish_on_marker": True} if row["finish_on_marker"] else {}),
        **({"season_id": row["season_id"]} if row["season_id"] is not None else {}),
        **(
            {"preparation_seconds": row["preparation_seconds"], "starts_at": starts_at}
            if row["preparation_seconds"]
            else {}
        ),
    }


def snapshot(database, character_id, now, seasons=()):
    """Finalize due rounds and return the selected character's private list.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Local character requesting its rounds.
        now: Current server time in seconds.
        seasons: Optional authored UTC windows for seasonal rounds.

    Returns:
        Round snapshots and optional season tallies for this participant.

    Raises:
        IntegrityError: A due round was not saved as finished.
    """
    database.execute(
        """
        UPDATE local_rounds SET finished = 1
        WHERE finished = 0 AND deadline <= ? AND (
            ? IN (first_id, second_id) OR EXISTS (SELECT 1 FROM local_round_members
                                                  WHERE round_id = local_rounds.id AND character_id = ?)
        )
    """,
        (now, character_id, character_id),
    )
    rows = database.execute(
        """
        SELECT * FROM local_rounds WHERE (ball_holder_id IS NULL AND ? IN (first_id, second_id))
           OR EXISTS (SELECT 1 FROM local_round_members WHERE round_id = local_rounds.id AND character_id = ?
                      AND (departed = 0 OR local_rounds.finished = 1))
        ORDER BY id
    """,
        (character_id, character_id),
    )
    rounds = []
    for row in rows:
        if not row["finished"] and row["deadline"] is not None and row["deadline"] <= now:
            raise IntegrityError("Could not finalize due rounds")
        rounds.append(view(database, row, now))
    response = {"rounds": rounds}
    if seasons:
        last_finished = next((season for season in reversed(seasons) if season.ends_at <= now), None)
        response["season"] = {
            "current": season_tally(active_season(seasons, now), rounds, character_id),
            "last_finished": season_tally(last_finished, rounds, character_id),
        }
    return response


def season_standings(database, season, now):
    """Rank the authored season's participants by completed wins.

    Settle due rounds before reading the standings, including rounds whose
    participants have left. Tied players share a rank and appear in role ID order.

    Args:
        database: Connection holding the caller's write transaction.
        season: Authored window to show, or None if no window applies.
        now: Current server time in UTC Unix seconds.

    Returns:
        The window and standings, or None when the window is absent.

    Raises:
        IntegrityError: A due round was not saved as finished.
    """
    if season is None:
        return None
    database.execute(
        """
        UPDATE local_rounds SET finished = 1 WHERE season_id = ? AND finished = 0 AND deadline <= ?
    """,
        (season.id, now),
    )
    records = database.execute(
        """
        SELECT * FROM local_rounds WHERE season_id = ? AND (finished = 1 OR deadline <= ?)
    """,
        (season.id, now),
    )
    totals = defaultdict(lambda: {"wins": 0, "losses": 0, "draws": 0})
    for row in records:
        if not row["finished"]:
            raise IntegrityError("Could not finalize due seasonal rounds")
        result = view(database, row, now)["result"]
        for role_id in (row["first_id"], row["second_id"]):
            outcome = "draws" if result["draw"] else "wins" if result["winner_id"] == role_id else "losses"
            totals[role_id][outcome] += 1

    ranks = {
        wins: rank
        for rank, wins in enumerate(
            sorted({total["wins"] for total in totals.values()}, reverse=True),
            start=1,
        )
    }
    leaders = [
        {"character_id": role_id, "rank": ranks[total["wins"]], **total}
        for role_id, total in sorted(totals.items(), key=lambda entry: (-entry[1]["wins"], entry[0]))
    ]
    return {"id": season.id, "starts_at": season.starts_at, "ends_at": season.ends_at, "leaders": leaders}


def owned_round(database, character_id, round_id):
    """Load a round for a private participant or a current team member.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Acting character.
        round_id: Requested round identifier.

    Returns:
        The requested round row.

    Raises:
        local_rules.RuleError: The actor does not participate in this round.
    """
    row = database.execute(
        """
        SELECT * FROM local_rounds WHERE id = ? AND (
            (ball_holder_id IS NULL AND ? IN (first_id, second_id))
            OR EXISTS (SELECT 1 FROM local_round_members
                       WHERE round_id = local_rounds.id AND character_id = ? AND departed = 0)
        )
    """,
        (round_id, character_id, character_id),
    ).fetchone()
    require(row is not None, "round_not_found", 404)
    return row


def active_ball_round(database, character_id, now):
    """Find a single playable ball round without guessing between invitations.

    Args:
        database: Connection holding the admission snapshot.
        character_id: Character asking to enter the arena.
        now: World time in seconds.

    Returns:
        The unique active round ID or None when no unambiguous choice exists.
    """
    matches = database.execute(
        """
        SELECT id FROM local_rounds
        WHERE ball_version IS NOT NULL AND finished = 0 AND deadline > ? AND (starts_at IS NULL OR starts_at <= ?)
          AND ((ball_holder_id IS NULL AND ? IN (first_id, second_id))
               OR EXISTS (SELECT 1 FROM local_round_members
                          WHERE round_id = local_rounds.id AND character_id = ? AND departed = 0))
        LIMIT 2
    """,
        (now, now, character_id, character_id),
    ).fetchall()
    return matches[0][0] if len(matches) == 1 else None


def active(database, row, now):
    """Check whether play can continue and finalize the round if due.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        row: Round already verified for this actor.
        now: Current server time in seconds.

    Returns:
        True when the round has started and its deadline has yet to arrive.

    Raises:
        local_rules.RuleError: The round has not started.
        IntegrityError: A due round was not saved as finished.
    """
    require(row["deadline"] is not None, "round_not_started")
    if row["finished"]:
        return False
    require(row["starts_at"] is None or now >= row["starts_at"], "round_not_started")
    if now < row["deadline"]:
        return True
    updated = database.execute("UPDATE local_rounds SET finished = 1 WHERE id = ? AND finished = 0", (row["id"],))
    if updated.rowcount != 1:
        raise IntegrityError("Could not finalize due round")
    return False


def move_ball(database, row, character_id, now, body):
    """Move the ball one cell and reset it at each scored boundary.

    Clear protection when the move passes control to the other side. Team
    turns cycle through active members, and an own goal awards only a team point.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        row: Round already verified for this actor.
        character_id: Character submitting the move.
        now: Current server time in seconds.
        body: JSON object with the direction and expected move version.

    Returns:
        True for a recorded move, or False when play has finished.

    Raises:
        local_rules.RuleError: The move, participant, or expected version is ineligible.
        IntegrityError: The move or goal was not saved.
    """
    direction, version = body.get("direction"), body.get("version")
    require(
        body.keys() == {"action", "round_id", "direction", "version"}
        and type(direction) is int
        and direction in (-1, 1)
        and type(version) is int
        and 0 <= version < 2**63,
        "invalid_round_ball_event",
        400,
    )
    require(row["ball_version"] is not None, "round_ball_unavailable")
    if not active(database, row, now):
        return False
    require(version == row["ball_version"], "round_ball_stale")
    require(character_id == ball_turn(row), "round_ball_not_your_turn")
    position = row["ball_position"] + direction
    first_score, second_score = int(position == BALL_EDGE), int(position == -BALL_EDGE)
    goal = first_score or second_score
    holder = row["ball_holder_id"]
    if holder is not None:
        side = ball_side(database, row, character_id)
        available = team_holders(database, row, 3 - side)
        holder = available[((version + 1) // 2) % len(available)]
        if first_score and side == 1 or second_score and side == 2:
            scored = database.execute(
                """
                UPDATE local_round_members SET goals = goals + 1 WHERE round_id = ? AND character_id = ?
            """,
                (row["id"], character_id),
            )
            if scored.rowcount != 1:
                raise IntegrityError("Could not save personal ball goal")
    target_score, first, second = ball_scores(row)
    ball_goals, finished = None, goal
    if target_score is not None:
        first += first_score
        second += second_score
        ball_goals = json.dumps([target_score, first, second])
        finished = max(first, second) >= target_score
        first_score, second_score = 0, 0
    saved = database.execute(
        """
        UPDATE local_rounds
        SET ball_version = ?, ball_position = ?, ball_protected_until = NULL,
            first_score = ?, second_score = ?, finished = ?, ball_goals = ?, ball_holder_id = ?
        WHERE id = ? AND ball_version = ? AND finished = 0
    """,
        (
            version + 1,
            0 if goal else position,
            first_score,
            second_score,
            finished,
            ball_goals,
            holder,
            row["id"],
            version,
        ),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save ball move")
    return True


def reserve_ball_cast(database, row, character_id, action, now, seconds):
    """Reserve an independent cooldown in the same transaction as the action."""
    reserved = database.execute(
        """
        INSERT INTO local_round_ball_casts (round_id, character_id, action, ready_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (round_id, character_id, action) DO UPDATE SET ready_at = excluded.ready_at
        WHERE local_round_ball_casts.ready_at <= ?
    """,
        (row["id"], character_id, action, now + seconds, now),
    )
    require(reserved.rowcount == 1, "round_ball_cooldown")


def shoot_ball(database, row, character_id, now):
    """Aim one authored move toward the opposing goal for a target-free shot.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        row: Round already verified for this actor.
        character_id: Local participant requesting a shot.
        now: Current server time in seconds.

    Raises:
        local_rules.RuleError: The actor, turn, or shot cooldown is ineligible.
        IntegrityError: The shot or its goal was not saved.
    """
    direction = 1 if ball_side(database, row, character_id) == 1 else -1
    if move_ball(
        database,
        row,
        character_id,
        now,
        {
            "action": "move_ball",
            "round_id": row["id"],
            "version": row["ball_version"],
            "direction": direction,
        },
    ):
        reserve_ball_cast(database, row, character_id, "shoot_ball", now, 1)


def contest_ball(database, row, character_id, now, action, version, *, native_cooldown=False):
    """Protect the ball or transfer control to the opposing participant.

    An HTTP protection request can set the deadline once per ball version.
    Native casts can renew expired protection after their cooldown.
    An opposing participant who snatches takes possession without moving the ball.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        row: Round already verified for this actor.
        character_id: Local participant requesting protection or a snatch.
        now: Current server time in seconds.
        action: Validated action to protect or snatch the ball.
        version: Expected ball version, read from the round for a native cast.
        native_cooldown: Reserve a cooldown for each accepted state change.

    Returns:
        True for an accepted action, or False when play has finished.

    Raises:
        local_rules.RuleError: The action, role, or current ball state is ineligible.
        IntegrityError: A protection or control change was not saved.
    """
    require(row["ball_version"] is not None, "round_ball_unavailable")
    if not active(database, row, now):
        return False
    require(version == row["ball_version"], "round_ball_stale")
    side = ball_side(database, row, character_id)
    owns_ball = character_id == ball_turn(row)
    holder = row["ball_holder_id"]
    controls_side = owns_ball if holder is None else side == ball_side(database, row, holder)
    until = row["ball_protected_until"]
    protected = until is not None and now < until
    if action == "protect_ball":
        require(owns_ball, "round_ball_not_your_turn")
        if protected or (until is not None and not native_cooldown):
            return True
        next_version, next_until = version, now + BALL_PROTECTION_SECONDS
    else:
        require(not controls_side, "round_ball_already_controlled")
        require(not protected, "round_ball_protected")
        next_version, next_until = version + 1, None
        if holder is not None:
            holder = character_id
    if native_cooldown:
        reserve_ball_cast(database, row, character_id, action, now, BALL_CAST_COOLDOWN_SECONDS)
    saved = database.execute(
        """
        UPDATE local_rounds SET ball_version = ?, ball_protected_until = ?, ball_holder_id = ?
        WHERE id = ? AND ball_version = ? AND finished = 0
    """,
        (next_version, next_until, holder, row["id"], version),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save ball control")
    return True


def depart_team_round(database, row, character_id):
    """Remove a team member and forfeit only if their side becomes empty.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        row: Active team round already verified for this actor.
        character_id: Participant permanently leaving this round.

    Raises:
        local_rules.RuleError: The character cannot leave this round.
        IntegrityError: The departure or possession change was not saved.
    """
    side = ball_side(database, row, character_id)
    departed = database.execute(
        """
        UPDATE local_round_members SET departed = 1 WHERE round_id = ? AND character_id = ? AND departed = 0
    """,
        (row["id"], character_id),
    )
    if departed.rowcount != 1:
        raise IntegrityError("Could not save team round departure")
    remaining = team_holders(database, row, side)
    if not remaining:
        forfeiting_leader = row["first_id"] if side == 1 else row["second_id"]
        updated = database.execute(
            "UPDATE local_rounds SET finished = 1, left_by = ? WHERE id = ?", (forfeiting_leader, row["id"])
        )
    elif row["ball_holder_id"] == character_id:
        updated = database.execute(
            """
            UPDATE local_rounds SET ball_holder_id = ?, ball_version = ball_version + 1, ball_protected_until = NULL
            WHERE id = ?
        """,
            (remaining[0], row["id"]),
        )
    else:
        return
    if updated.rowcount != 1:
        raise IntegrityError("Could not save round state after team departure")


def score(database, row, character_id, now, body):
    """Award one point for the active round's marker or finalize a due round.

    In goal rounds, the first point and the final outcome are saved together.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        row: Round already verified for this actor.
        character_id: Character submitting the marker event.
        now: Current server time in seconds.
        body: JSON object with the marker event.

    Returns:
        True when a point was recorded, or False when play has finished.

    Raises:
        local_rules.RuleError: The marker event or the character's eligibility is invalid.
        IntegrityError: The point or the finished state was not saved.
    """
    require(
        body.keys() == {"action", "round_id", "marker"} and isinstance(body["marker"], str), "invalid_round_event", 400
    )
    require(row["ball_version"] is None, "round_marker_unavailable")
    if not active(database, row, now):
        return False
    require(body["marker"] == f"marker-{row['id']}", "round_marker_not_found", 404)
    is_first = character_id == row["first_id"]
    require(not row["first_score" if is_first else "second_score"], "round_already_scored")
    updated = database.execute(
        """
        UPDATE local_rounds SET first_score = ?, second_score = ?, finished = ? WHERE id = ?
    """,
        (
            1 if is_first else row["first_score"],
            row["second_score"] if is_first else 1,
            row["finish_on_marker"],
            row["id"],
        ),
    )
    if updated.rowcount != 1:
        raise IntegrityError("Could not save round score")
    return True


def claim_season_reward(database, character_id, now, season_id, seasons):
    """Grant a tonic for a completed win or replay the saved receipt.

    An issued receipt remains available after the season or reward is removed
    from the profile. For new claims the caller's immediate transaction covers
    round finalization, the campaign update, and the receipt. An ineligible
    claim still commits the due outcomes used to decide eligibility.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Selected character receiving the reward.
        now: Current server time in UTC Unix seconds.
        season_id: Identifier of the requested reward season.
        seasons: Configured UTC windows for seasonal rounds.

    Returns:
        HTTP 201 and a new receipt, HTTP 200 and the existing receipt,
        or HTTP 409 when the character has no win in the finished season.

    Raises:
        local_rules.RuleError: The season has not ended or does not offer a reward.
        IntegrityError: A required write did not affect one row.
    """
    receipt = database.execute(
        """
        SELECT item, quantity FROM local_round_season_receipts WHERE season_id = ? AND character_id = ?
    """,
        (season_id, character_id),
    ).fetchone()
    if receipt is not None:
        return 200, {"reward": {"season_id": season_id, "character_id": character_id, **dict(receipt)}}

    season = next((window for window in seasons if window.reward is not None and window.id == season_id), None)
    require(season is not None, "round_season_reward_not_found", 404)
    require(now >= season.ends_at, "round_season_not_finished")
    round_views = snapshot(database, character_id, now)["rounds"]
    if season_tally(season, round_views, character_id)["wins"] == 0:
        return 409, {"error": "round_season_reward_ineligible"}
    game = campaign.load(database, character_id, now)
    game.change_item(season.reward, 1)
    campaign.save(database, character_id, game)
    saved = database.execute(
        """
        INSERT INTO local_round_season_receipts (season_id, character_id, item, quantity)
        VALUES (?, ?, ?, 1)
    """,
        (season_id, character_id, season.reward),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save round season receipt")
    return 201, {"reward": {"season_id": season_id, "character_id": character_id, "item": season.reward, "quantity": 1}}


def apply(database, character_id, account_id, now, body, seasons=()):
    """Apply a round action or claim a finished season's reward.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Selected acting character.
        account_id: Account that owns the acting character.
        now: Current server time in seconds.
        body: Validated JSON object supplied by the client.
        seasons: Optional authored UTC windows for seasonal rounds.

    Returns:
        The HTTP status and JSON response. A late event commits finalization
        while replying with a conflict.

    Raises:
        local_rules.RuleError: The action, role, or round state is ineligible.
        IntegrityError: A required round or reward write was not saved.
    """
    action = body.get("action")
    if action == "claim_season_reward":
        season_id = body.get("season_id")
        require(
            body.keys() == {"action", "season_id"} and isinstance(season_id, str), "invalid_round_season_claim", 400
        )
        return claim_season_reward(database, character_id, now, season_id, seasons)
    require(
        action in ("invite", "accept", "score", "leave", "move_ball", "protect_ball", "snatch_ball"),
        "invalid_round_action",
        400,
    )
    if action == "invite":
        target = body.get("target")
        mode = body.get("mode")
        finish_on_marker = body.get("finish_on_marker", False)
        seasonal = body.get("seasonal", False)
        target_score = body.get("target_score")
        match_profile = body.get("match_profile")
        preparation = body.get("preparation_seconds", 0)
        if match_profile is not None:
            validate_ball_match_profile(match_profile, mode)
        require(
            type(finish_on_marker) is bool
            and type(seasonal) is bool
            and mode in (None, "ball")
            and type(preparation) is int
            and 0 <= preparation <= MAX_PREPARATION_SECONDS
            and not (mode == "ball" and finish_on_marker)
            and (
                "target_score" not in body or (mode == "ball" and type(target_score) is int and target_score in (2, 3))
            ),
            "invalid_round_mode",
            400,
        )
        require(type(target) is int and 0 < target < 2**63 and target != character_id, "invalid_round_target", 400)
        other = database.execute(
            "SELECT 1 FROM characters WHERE id = ? AND account_id <> ?", (target, account_id)
        ).fetchone()
        require(other is not None, "character_not_found", 404)
        season = active_season(seasons, now) if seasonal else None
        require(not seasonal or season is not None, "round_season_unavailable")
        round_id = database.execute(
            """
            INSERT INTO local_rounds
                (first_id, second_id, finish_on_marker, season_id, ball_version, ball_goals, preparation_seconds,
                 match_profile)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                character_id,
                target,
                finish_on_marker,
                season.id if season is not None else None,
                0 if mode == "ball" else None,
                json.dumps([target_score, 0, 0]) if target_score is not None else None,
                preparation,
                json.dumps(match_profile) if match_profile is not None else None,
            ),
        ).lastrowid
        return 201, {"round": view(database, owned_round(database, character_id, round_id), now)}

    round_id = body.get("round_id")
    require(type(round_id) is int and 0 < round_id < 2**63, "invalid_round_id", 400)
    row = owned_round(database, character_id, round_id)
    if action == "accept":
        require(row["second_id"] == character_id and row["deadline"] is None, "round_invitation_not_found", 404)
        require(
            database.execute(
                """
            SELECT 1 FROM local_round_members AS m JOIN local_rounds AS r ON r.id = m.round_id
            WHERE m.character_id IN (?, ?) AND m.departed = 0 AND r.finished = 0 AND r.deadline > ? LIMIT 1
        """,
                (row["first_id"], row["second_id"], now),
            ).fetchone()
            is None,
            "round_already_active",
        )
        preparation = row["preparation_seconds"]
        starts_at = now + preparation
        deadline = starts_at + ROUND_SECONDS
        if row["season_id"] is not None:
            season = active_season(seasons, now)
            require(
                season is not None and season.id == row["season_id"] and starts_at < season.ends_at,
                "round_season_unavailable",
            )
            deadline = min(deadline, season.ends_at)
        saved = database.execute(
            "UPDATE local_rounds SET deadline = ?, starts_at = ? WHERE id = ?",
            (deadline, starts_at if preparation else None, round_id),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save round timing")
    elif action == "leave":
        require(body.keys() == {"action", "round_id"}, "invalid_round_event", 400)
        if not active(database, row, now):
            return 409, {"error": "round_finished"}
        if row["ball_holder_id"] is not None:
            depart_team_round(database, row, character_id)
            saved = database.execute("SELECT * FROM local_rounds WHERE id = ?", (round_id,)).fetchone()
            return 200, {"round": view(database, saved, now)}
        updated = database.execute(
            """
            UPDATE local_rounds SET finished = 1, left_by = ? WHERE id = ? AND finished = 0
        """,
            (character_id, round_id),
        )
        if updated.rowcount != 1:
            raise IntegrityError("Could not save round departure")
    else:
        if action in ("protect_ball", "snatch_ball"):
            version = body.get("version")
            require(
                body.keys() == {"action", "round_id", "version"} and type(version) is int and 0 <= version < 2**63,
                "invalid_round_ball_event",
                400,
            )
            played = contest_ball(database, row, character_id, now, action, version)
        else:
            play = move_ball if action == "move_ball" else score
            played = play(database, row, character_id, now, body)
        if not played:
            return 409, {"error": "round_finished"}
    return 200, {"round": view(database, owned_round(database, character_id, round_id), now)}
