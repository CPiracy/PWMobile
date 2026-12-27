"""Preserve persisted couple gesture attempts when enabling shared combat."""

from contextlib import closing
from sqlite3 import connect

from pwm.db.couple_trials import Attempt, assignment, ensure_schema
from pwm.db.query import create_table


def test_additive_battle_migration_keeps_accepted_gesture_pair():
    """Load a pre-combat reservation with unchanged actors and both acceptances."""
    with closing(connect(":memory:")) as database:
        legacy = create_table(Attempt)
        legacy = "\n".join(line for line in legacy.splitlines() if not line.lstrip().startswith("contributors "))
        database.execute(legacy)
        database.execute(
            "INSERT INTO global_couple_trial_attempts "
            "(partnership_id, day, first_role_id, first_mission_id, second_role_id, second_mission_id, participants) "
            "VALUES (5, 24578, 42, 7765, 77, 7766, 3)"
        )
        ensure_schema(database)
        current = assignment(database, 5, 24578, 7765, 7766)
        assert current.includes(42, 7765) and current.includes(77, 7766)
        assert current.participants == 3
        assert current.contributors == 0
