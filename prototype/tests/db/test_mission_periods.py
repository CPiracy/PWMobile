"""Exercise durable daily mission attempts and compare-and-swap progression."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime
from threading import Barrier

import pytest

from pwm.db import mission_periods as periods
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction

DAY = date(2026, 12, 22)
NEXT_DAY = date(2026, 12, 23)


@pytest.fixture
def world(tmp_path):
    """Create two independent roles in one disposable SQLite world."""
    path = tmp_path / "periods.db"
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (1), (2)")
        periods.initialize(database)
    return path


@pytest.fixture(params=["sqlite", "session"])
def database(world, request):
    """Exercise both raw SQLite and the transaction used by the game server."""
    context = (
        closing(sqlite3.connect(world))
        if request.param == "sqlite"
        else transaction(Accounts(world).engine, write=True)
    )
    with context as db:
        yield db


def test_period_state_and_history(database):
    """Only a new day after settlement may start the same family again."""
    assert periods.latest(database, 1, 100) is None
    assert periods.begin(database, 1, 100, DAY, 10, 1001)
    assert periods.begin(database, 2, 100, DAY, 10, 1001)
    assert periods.begin(database, 1, 101, DAY, 10, 1001)
    first = periods.latest(database, 1, 100)
    assert (
        first.role_id,
        first.family_id,
        first.start_day,
        first.root_mission_id,
        first.next_mission_id,
        first.token_guid,
    ) == (1, 100, DAY, 10, 10, 1001)
    assert not periods.begin(database, 1, 100, DAY, 10, 1002)
    assert not periods.begin(database, 1, 100, NEXT_DAY, 10, 1002)
    assert not periods.advance(database, first, 10, 1002)
    assert not periods.advance(database, first, 11, 1001)
    assert periods.advance(database, first, 11, 1002)
    assert not periods.advance(database, first, 12, 1003)
    second = periods.latest(database, 1, 100)
    assert second.next_mission_id == 11 and second.token_guid == 1002
    assert not periods.advance(database, second, 10, 1003)
    assert not periods.advance(database, second, 12, 1001)
    assert periods.latest(database, 1, 100) == second
    assert periods.advance(database, second, None, None)
    closed = periods.latest(database, 1, 100)
    assert closed.start_day == DAY and closed.next_mission_id is None and closed.token_guid is None
    assert not periods.advance(database, closed, 12, 1003)
    assert not periods.advance(database, second, None, None)
    assert not periods.begin(database, 1, 100, DAY, 10, 1003)
    assert not periods.begin(database, 1, 100, date(2026, 12, 21), 10, 1003)
    assert periods.begin(database, 1, 100, NEXT_DAY, 10, 1003)
    assert periods.latest(database, 1, 100).start_day == NEXT_DAY
    assert periods.latest(database, 2, 100).next_mission_id == 10
    assert periods.latest(database, 1, 101).next_mission_id == 10


@pytest.mark.parametrize("day", [None, "2026-12-22", datetime(2026, 12, 22)])
def test_reject_invalid_day_without_start(database, day):
    """Only a date value may identify an attempt."""
    with pytest.raises(ValueError):
        periods.begin(database, 1, 100, day, 10, 1001)
    assert periods.latest(database, 1, 100) is None


@pytest.mark.parametrize("next_id,token", [(None, 1002), (11, None), (0, 1002), (11, True)])
def test_invalid_transition_does_not_change_open_step(database, next_id, token):
    """Completion and fresh steps have complete, positive identifiers."""
    assert periods.begin(database, 1, 100, DAY, 10, 1001)
    current = periods.latest(database, 1, 100)
    with pytest.raises(ValueError):
        periods.advance(database, current, next_id, token)
    assert periods.latest(database, 1, 100) == current


def test_sqlite_concurrent_replays_and_restart(world):
    """Two callers may race, but only one begin and one CAS can succeed."""
    barrier = Barrier(2)

    def begin(token):
        with closing(sqlite3.connect(world, timeout=5)) as db, db:
            barrier.wait(timeout=5)
            return periods.begin(db, 1, 100, DAY, 10, token)

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(begin, (1001, 1002))) == [False, True]

    with closing(sqlite3.connect(world)) as db:
        previous_token = periods.latest(db, 1, 100).token_guid

    def retry(proposal):
        with closing(sqlite3.connect(world, timeout=5)) as db, db:
            current = periods.latest(db, 1, 100)
            barrier.wait(timeout=5)
            return periods.advance(db, current, *proposal)

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(retry, ((11, 1003), (12, 1004)))) == [False, True]
    with closing(sqlite3.connect(world)) as reopened, reopened:
        periods.initialize(reopened)
        state = periods.latest(reopened, 1, 100)
        assert (state.next_mission_id, state.token_guid) in ((11, 1003), (12, 1004))
        assert not periods.advance(reopened, state, 10, 1005)
        assert periods.advance(reopened, state, None, None)
        assert periods.begin(reopened, 1, 100, NEXT_DAY, 10, previous_token)
        assert reopened.execute(
            "SELECT start_day, mission_id, token_guid FROM global_mission_period_steps ORDER BY mission_id"
        ).fetchall() == [
            (DAY.isoformat(), 10, previous_token),
            (DAY.isoformat(), state.next_mission_id, state.token_guid),
        ]
        assert reopened.execute("SELECT start_day FROM global_mission_periods ORDER BY start_day").fetchall() == [
            (DAY.isoformat(),),
            (NEXT_DAY.isoformat(),),
        ]


def test_caller_can_roll_back_both_progress_and_journal(world):
    """An outer transaction can roll back a completed step and retry it later."""
    with closing(sqlite3.connect(world)) as db, db:
        assert periods.begin(db, 1, 100, DAY, 10, 1001)
        before = periods.latest(db, 1, 100)
    with pytest.raises(RuntimeError), closing(sqlite3.connect(world)) as db, db:
        assert periods.advance(db, before, 11, 1002)
        raise RuntimeError("later game operation failed")
    with closing(sqlite3.connect(world)) as db, db:
        assert periods.latest(db, 1, 100) == before
        assert periods.advance(db, before, 11, 1002)


def test_journal_write_failure_is_rolled_back_by_caller(world):
    """A skipped mandatory receipt must not commit an advancement by itself."""
    with closing(sqlite3.connect(world)) as db, db:
        assert periods.begin(db, 1, 100, DAY, 10, 1001)
        before = periods.latest(db, 1, 100)
        db.execute(
            "CREATE TRIGGER skip_step BEFORE INSERT ON global_mission_period_steps BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), closing(sqlite3.connect(world)) as db, db:
        periods.advance(db, before, 11, 1002)
    with closing(sqlite3.connect(world)) as db, db:
        assert periods.latest(db, 1, 100) == before
        assert db.execute("SELECT count(*) FROM global_mission_period_steps").fetchone()[0] == 0
        db.execute("DROP TRIGGER skip_step")
        assert periods.advance(db, before, 11, 1002)


@pytest.mark.parametrize(
    "role,family,root,token", [(True, 100, 10, 1001), (1, 0, 10, 1001), (1, 100, -1, 1001), (1, 100, 10, 2**63)]
)
def test_invalid_identifiers_cannot_insert(database, role, family, root, token):
    """Invalid values fail before executing an insert."""
    with pytest.raises(ValueError):
        periods.begin(database, role, family, DAY, root, token)
    assert periods.latest(database, 1, 100) is None
