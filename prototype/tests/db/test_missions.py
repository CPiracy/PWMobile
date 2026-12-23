"""Keep mission state transitions identical in the server and stand-alone tools."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db import missions
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction


@pytest.fixture(params=["session", "sqlite"])
def database(tmp_path, request):
    """Provide one mission owner and an independent role in the same world."""
    path = tmp_path / "missions.db"
    engine = Accounts(path).engine
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO global_roles VALUES (1), (2)")
        db.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id TEXT)")
        db.execute("INSERT INTO characters VALUES (1, 'a'), (2, 'b')")
    with transaction(engine, write=True) if request.param == "session" else closing(sqlite3.connect(path)) as db:
        missions.initialize_missions(db)
        yield db


def test_progress(database):
    """Separate player progress and require correct ownership for abandonment."""
    for role in (1, 2):
        assert missions.accept(database, role, 713, missions.ACCEPTED, None)
        assert not missions.accept(database, role, 713, missions.ACCEPTED, None)
    assert tuple(missions.credit_defeat(database, 1, 713, 2, 3)) == (2, missions.ACCEPTED)
    assert tuple(missions.credit_defeat(database, 1, 713, 2, 3)) == (3, missions.COMPLETED)
    assert missions.credit_defeat(database, 1, 713, 2, 3) is None
    assert not missions.abandon(database, "a", 2, 713)
    assert missions.abandon(database, "b", 2, 713)
    assert missions.advance(database, 1, 713, missions.COMPLETED, missions.TURNED_IN)
    assert not missions.abandon(database, "a", 1, 713)


def test_timed_copy(database):
    """Keep the original attempt deadline until reset, then finalize victory once."""
    assert missions.accept(database, 1, 916, missions.ACCEPTED, None)
    assert missions.start_attempt(database, 1, 916, 123) == 123
    assert missions.start_attempt(database, 1, 916, 133) == 123
    missions.save_event(database, 1, 916, 1)
    assert missions.current_copy_event(database, 1, 916) == 1
    missions.reset_attempt(database, 1, 916)
    assert missions.current_copy_event(database, 1, 916) == 0
    assert missions.copy_deadline(database, 1, 916) is None
    assert missions.begin_result(database, 1, 916, 150)
    assert not missions.begin_result(database, 1, 916, 180)
    assert missions.result_until(database, 1, 916) == 150
    missions.finish_result(database, 1, 916)
    assert missions.mission_stage(database, 1, 916) == missions.COMPLETED
    assert missions.result_until(database, 1, 916) is None
    with pytest.raises(sqlite3.IntegrityError):
        missions.finish_result(database, 1, 916)


def test_dialogue_visit_records_only_active_matching_waypoints(database):
    """Isolate visit evidence and reject stale identities and post-completion writes."""
    key = "(11, (1.0, 2.0, 3.0), 0.5)"
    other = "(11, (2.0, 2.0, 3.0), 0.5)"
    missions.record_dialogue_visit(database, 1, 916, key)
    assert not missions.dialogue_visit_met(database, 1, 916, key)
    for role in (1, 2):
        assert missions.accept(database, role, 916, missions.ACCEPTED, None)
    missions.record_dialogue_visit(database, 1, 916, key)
    assert missions.dialogue_visit_met(database, 1, 916, key)
    assert not missions.dialogue_visit_met(database, 2, 916, key)
    assert not missions.dialogue_visit_met(database, 1, 916, other)
    assert missions.advance(database, 1, 916, missions.ACCEPTED, missions.COMPLETED)
    missions.record_dialogue_visit(database, 1, 916, other)
    assert missions.dialogue_visit_met(database, 1, 916, key)
    assert not missions.dialogue_visit_met(database, 1, 916, other)
