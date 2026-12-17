"""One local scoreboard, two letters, no user accounts or session material."""

import sqlite3
from contextlib import closing


class Board:
    """Persist only synthetic exercise markers, the virtual day and the active seat."""

    def __init__(self, path):
        """Open or initialize the synthetic world without resetting its seats.

        Args:
            path: SQLite file reused across exercise restarts.

        Raises:
            sqlite3.Error: The board could not be initialized.
        """
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS world (id INTEGER PRIMARY KEY, day INTEGER, player TEXT)"
            )
            db.execute("INSERT OR IGNORE INTO world VALUES (1, 0, '-')")
            db.execute(
                "CREATE TABLE IF NOT EXISTS seats (name TEXT PRIMARY KEY, deadline INTEGER, state TEXT)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO seats VALUES (?, 0, 'login')", [("A",), ("B",)]
            )

    def advance(self):
        """Advance the board by two days without touching the device clocks."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE world SET day = day + 2")

    def apply(self, seat, action):
        """Commit one button action and consume any pending replacement notice.

        Args:
            seat: Installation A or B.
            action: One of code, play, accept, resume or logout.

        Returns:
            Screen name, active seat or dash, and current virtual day.

        Raises:
            ValueError: Unknown seat or action.
            sqlite3.Error: The shared update could not be committed.
        """
        if seat not in ("A", "B") or action not in (
            "code",
            "play",
            "accept",
            "resume",
            "logout",
        ):
            raise ValueError("Unknown exercise step")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            day, owner = db.execute("SELECT day, player FROM world").fetchone()
            deadline, state = db.execute(
                "SELECT deadline, state FROM seats WHERE name = ?", (seat,)
            ).fetchone()
            if action == "code":
                deadline = day + 3
            if day >= deadline or action == "logout":
                deadline, state = 0, "login"
                if owner == seat:
                    owner = "-"
            elif action == "accept" and state == "pending":
                db.execute(
                    "UPDATE seats SET state = 'replaced' WHERE name = ? AND name != ?",
                    (owner, seat),
                )
                owner, state = seat, "playing"
            elif action == "play" and owner != seat:
                state = "pending"
            elif action == "resume":
                deadline = day + 3
                if state != "replaced":
                    state = "playing" if owner == seat else "ready"
            else:
                state = "playing" if owner == seat else "ready"
            db.execute("UPDATE world SET player = ?", (owner,))
            next_state = "ready" if state == "replaced" else state
            db.execute(
                "UPDATE seats SET deadline = ?, state = ? WHERE name = ?",
                (deadline, next_state, seat),
            )
            return state, owner, day
