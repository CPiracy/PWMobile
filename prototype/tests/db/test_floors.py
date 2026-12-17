"""Check first-floor ownership, day rollover and maze transitions."""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db import floors
from pwm.db.query import run_ddl


def test_floor_progress_is_transactional():
    """Check floor access, admission quotas and maze progress.

    After a phase advance, maze exit and new floor selection, rollback
    must restore phase one and the previously explored floor.
    """
    with Session(create_engine("sqlite://")) as db:
        for schema in floors.ABYSSAL_SCHEMA, floors.HEAVENFALL_SCHEMA, floors.MAZE_PHASE_SCHEMA:
            run_ddl(db, schema)
        floors.open_floor(db, 17, 3505, 20, 10627)
        assert floors.explored(db, 17, 3505, 20, 10627)
        assert not floors.explored(db, 17, 3505, 21, 10627)
        assert floors.reserve(db, 17, 30, 2)
        assert floors.reserve(db, 17, 30, 2)
        assert not floors.reserve(db, 17, 30, 2)
        assert floors.used(db, 17, 30) == 2
        assert floors.reserve(db, 17, 31, 2)
        assert floors.start_maze(db, 17)
        assert not floors.start_maze(db, 17)
        db.commit()
        assert floors.advance_maze(db, 17)
        assert not floors.advance_maze(db, 17)
        assert floors.maze_phase(db, 17) == 2
        floors.clear_maze(db, 17)
        assert floors.maze_phase(db, 17) is None
        floors.open_floor(db, 17, 3505, 21, 10627)
        assert not floors.explored(db, 17, 3505, 20, 10627)
        db.rollback()
        assert floors.maze_phase(db, 17) == 1
        assert floors.explored(db, 17, 3505, 20, 10627)
