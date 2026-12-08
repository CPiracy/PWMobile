"""Run the original two-character marker challenge in the local tutorial profile."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from local_rules import require


ROUND_SECONDS = 30


@dataclass(frozen=True)
class SeasonWindow:
    """One season open between two UTC Unix timestamps."""

    starts_at: int
    ends_at: int

    @property
    def id(self):
        """Return the stable identifier for these UTC bounds."""
        return f"{self.starts_at}:{self.ends_at}"


def configure_seasons(config):
    """Validate and sort the authored UTC windows for tutorial rounds.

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
    for window in config:
        if not isinstance(window, dict) or window.keys() != {"starts_at", "ends_at"}:
            raise ValueError("A round season requires starts_at and ends_at")
        start, end = window["starts_at"], window["ends_at"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end < 2**63:
            raise ValueError("Round season bounds must be increasing UTC Unix seconds")
        seasons.append(SeasonWindow(start, end))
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
    tally = {"id": season_id, "starts_at": season.starts_at, "ends_at": season.ends_at,
             "wins": 0, "losses": 0, "draws": 0}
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

    Existing rounds retain their mode and outcomes. Only seasonal rounds count toward season totals.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    database.executescript("""
        CREATE TABLE IF NOT EXISTS local_rounds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            second_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            deadline INTEGER,
            first_score INTEGER NOT NULL DEFAULT 0 CHECK (first_score IN (0, 1)),
            second_score INTEGER NOT NULL DEFAULT 0 CHECK (second_score IN (0, 1)),
            finished INTEGER NOT NULL DEFAULT 0 CHECK (finished IN (0, 1)),
            finish_on_marker INTEGER NOT NULL DEFAULT 0 CHECK (finish_on_marker IN (0, 1)),
            left_by INTEGER CHECK (left_by IS NULL OR (finished = 1 AND left_by IN (first_id, second_id))),
            season_id TEXT,
            CHECK (first_id <> second_id),
            CHECK (deadline IS NOT NULL OR (first_score = 0 AND second_score = 0 AND finished = 0))
        );
        CREATE INDEX IF NOT EXISTS local_rounds_by_first ON local_rounds (first_id);
        CREATE INDEX IF NOT EXISTS local_rounds_by_second ON local_rounds (second_id);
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


def view(row, now):
    """Report the time, server-owned marker, scores and final outcome.

    Both participants see the mode, season, and any recorded departure.

    Args:
        row: An authorized round record.
        now: Current server time in seconds.

    Returns:
        A JSON-ready snapshot seen identically by both participants.
    """
    deadline = row["deadline"]
    status = "pending" if deadline is None else "active"
    remaining = None if deadline is None else max(0, deadline - now)
    result = None
    if row["finished"]:
        status, remaining = "finished", 0
        left_by = row["left_by"]
        if left_by is None:
            first, second = row["first_score"], row["second_score"]
            winner = row["first_id"] if first > second else row["second_id"]
            result = {"winner_id": None if first == second else winner, "draw": first == second}
        else:
            winner = row["second_id"] if left_by == row["first_id"] else row["first_id"]
            result = {"winner_id": winner, "draw": False, "left_by": left_by}
    return {
        "id": row["id"], "status": status, "deadline": deadline, "remaining": remaining,
        "players": [{"character_id": row["first_id"], "score": row["first_score"]},
                    {"character_id": row["second_id"], "score": row["second_score"]}],
        "marker": f"marker-{row['id']}" if status == "active" else None,
        "result": result,
        **({"finish_on_marker": True} if row["finish_on_marker"] else {}),
        **({"season_id": row["season_id"]} if row["season_id"] is not None else {}),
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
    database.execute("""
        UPDATE local_rounds SET finished = 1
        WHERE (first_id = ? OR second_id = ?) AND finished = 0 AND deadline <= ?
    """, (character_id, character_id, now))
    rows = database.execute("""
        SELECT * FROM local_rounds WHERE first_id = ? OR second_id = ? ORDER BY id
    """, (character_id, character_id))
    rounds = []
    for row in rows:
        if not row["finished"] and row["deadline"] is not None and row["deadline"] <= now:
            raise IntegrityError("Could not finalize due rounds")
        rounds.append(view(row, now))
    response = {"rounds": rounds}
    if seasons:
        last_finished = next((season for season in reversed(seasons) if season.ends_at <= now), None)
        response["season"] = {
            "current": season_tally(active_season(seasons, now), rounds, character_id),
            "last_finished": season_tally(last_finished, rounds, character_id),
        }
    return response


def owned_round(database, character_id, round_id):
    """Load a round only for one of its two participants.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Acting character.
        round_id: Requested round identifier.

    Returns:
        The requested round row.

    Raises:
        local_rules.RuleError: The actor does not participate in this round.
    """
    row = database.execute("""
        SELECT * FROM local_rounds WHERE id = ? AND (first_id = ? OR second_id = ?)
    """, (round_id, character_id, character_id)).fetchone()
    require(row is not None, "round_not_found", 404)
    return row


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
    if now < row["deadline"]:
        return True
    updated = database.execute("UPDATE local_rounds SET finished = 1 WHERE id = ? AND finished = 0", (row["id"],))
    if updated.rowcount != 1:
        raise IntegrityError("Could not finalize due round")
    return False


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
    require(body.keys() == {"action", "round_id", "marker"} and isinstance(body["marker"], str),
            "invalid_round_event", 400)
    if not active(database, row, now):
        return False
    require(body["marker"] == f"marker-{row['id']}", "round_marker_not_found", 404)
    is_first = character_id == row["first_id"]
    require(not row["first_score" if is_first else "second_score"], "round_already_scored")
    updated = database.execute("""
        UPDATE local_rounds SET first_score = ?, second_score = ?, finished = ? WHERE id = ?
    """, (1 if is_first else row["first_score"], row["second_score"] if is_first else 1,
          row["finish_on_marker"], row["id"]))
    if updated.rowcount != 1:
        raise IntegrityError("Could not save round score")
    return True


def apply(database, character_id, account_id, now, body, seasons=()):
    """Apply a round invitation, acceptance, marker event, or voluntary departure.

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
        IntegrityError: The round update was not saved.
    """
    action = body.get("action")
    require(action in ("invite", "accept", "score", "leave"), "invalid_round_action", 400)
    if action == "invite":
        target = body.get("target")
        finish_on_marker = body.get("finish_on_marker", False)
        seasonal = body.get("seasonal", False)
        require(type(finish_on_marker) is bool and type(seasonal) is bool, "invalid_round_mode", 400)
        require(type(target) is int and 0 < target < 2**63 and target != character_id,
                "invalid_round_target", 400)
        other = database.execute("SELECT 1 FROM characters WHERE id = ? AND account_id <> ?",
                                 (target, account_id)).fetchone()
        require(other is not None, "character_not_found", 404)
        season = active_season(seasons, now) if seasonal else None
        require(not seasonal or season is not None, "round_season_unavailable")
        round_id = database.execute("""
            INSERT INTO local_rounds (first_id, second_id, finish_on_marker, season_id) VALUES (?, ?, ?, ?)
        """, (character_id, target, finish_on_marker, season.id if season is not None else None)).lastrowid
        return 201, {"round": view(owned_round(database, character_id, round_id), now)}

    round_id = body.get("round_id")
    require(type(round_id) is int and 0 < round_id < 2**63, "invalid_round_id", 400)
    row = owned_round(database, character_id, round_id)
    if action == "accept":
        require(row["second_id"] == character_id and row["deadline"] is None, "round_invitation_not_found", 404)
        deadline = now + ROUND_SECONDS
        if row["season_id"] is not None:
            season = active_season(seasons, now)
            require(season is not None and season.id == row["season_id"], "round_season_unavailable")
            deadline = min(deadline, season.ends_at)
        database.execute("UPDATE local_rounds SET deadline = ? WHERE id = ?", (deadline, round_id))
    elif action == "leave":
        require(body.keys() == {"action", "round_id"}, "invalid_round_event", 400)
        if not active(database, row, now):
            return 409, {"error": "round_finished"}
        updated = database.execute("""
            UPDATE local_rounds SET finished = 1, left_by = ? WHERE id = ? AND finished = 0
        """, (character_id, round_id))
        if updated.rowcount != 1:
            raise IntegrityError("Could not save round departure")
    elif not score(database, row, character_id, now, body):
        return 409, {"error": "round_finished"}
    return 200, {"round": view(owned_round(database, character_id, round_id), now)}
