"""Keep mission state transitions identical in the server and stand-alone tools."""

import sqlite3
from contextlib import closing

import pytest
from sqlalchemy import text

from pwm.config.models import Game
from pwm.db import missions
from pwm.db.accounts import Accounts
from pwm.db.errors import IntegrityError
from pwm.db.query import execute
from pwm.db.transaction import transaction
from pwm.game import global_missions, global_world_time
from pwm.game.global_inventory import parse_bag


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


@pytest.mark.parametrize("seconds_from_reset", (-60, 0, 60))
def test_world_reset_mission_stores_the_first_boundary_after_acceptance(database, seconds_from_reset):
    boundary = 5 * 3600 + 45 * 60
    now = boundary + seconds_from_reset
    due = boundary if seconds_from_reset < 0 else boundary + global_world_time.DAY_SECONDS
    profile = global_missions.parse_missions(
        {
            "scene_class": 11,
            "mission_id": 713,
            "npc": {"data_id": 65, "position": [1, 2, 3], "radius": 1},
            "action": {"next_world_reset": True},
        }
    )[713]

    with global_world_time.calendar(Game(day_start="05:45")):
        assert profile.accept(database, 1, now=now)

    with global_world_time.calendar(Game(day_start="07:30")):
        completed, active = missions.mission_timers(database, 1, due - 1, mission_ids=(713,))
        assert completed == () and [tuple(row) for row in active] == [(713, due)]
        assert missions.mission_timers(database, 1, due, mission_ids=(713,)) == ((713,), [])
        assert missions.mission_timers(database, 1, due + 1, mission_ids=(713,)) == ((), [])


def item_objective(mission_id, kind, *, item_id=400, source_id=65, count=3):
    """Build a minimal authored item objective with a real turn-in contact."""
    return {
        "scene_class": 11,
        "mission_id": mission_id,
        "npc": {"data_id": 65, "position": [1, 2, 3], "radius": 1},
        "prerequisite_id": None,
        "action": {"item_operation": {"kind": kind, "item_id": item_id, "count": count, "source_id": source_id}},
    }


@pytest.mark.parametrize("kind", ("deliver", "exchange", "pickup", "gather"))
def test_confirmed_item_operations_match_and_credit_once(database, kind):
    """Credit only a matching active objective and cap progress at its target."""
    profiles = global_missions.parse_missions(
        [
            item_objective(713, kind),
            item_objective(714, kind, item_id=401),
        ]
    )
    event = {"kind": kind, "item_id": 400, "count": 2, "source_id": 65}
    if kind == "deliver":
        event["mission_id"] = 713
    credit = global_missions.credit_item_operation
    assert credit(database, profiles, 1, operation_id="before", **event) == []
    for role, mission in ((1, 713), (1, 714), (2, 713)):
        assert missions.accept(database, role, mission, missions.ACCEPTED, None)
    assert credit(database, profiles, 1, operation_id="before", **event) == []
    assert credit(database, profiles, 1, operation_id="wrong-source", **(event | {"source_id": 66})) == []
    assert credit(database, profiles, 1, operation_id="wrong-kind", **(event | {"kind": "other"})) == []
    assert credit(database, profiles, 1, operation_id="first", **event) == [(713, 2, False)]
    assert credit(database, profiles, 1, operation_id="first", **event) == []
    assert credit(database, profiles, 2, operation_id="first", **event) == [(713, 2, False)]
    assert credit(database, profiles, 1, operation_id="second", **event) == [(713, 3, True)]
    assert credit(database, profiles, 1, operation_id="third", **event) == []
    assert {mission: (stage, count) for mission, stage, count in missions.snapshot(database, 1)} == {
        713: (missions.COMPLETED, 3),
        714: (missions.ACCEPTED, 0),
    }
    assert missions.advance(database, 1, 713, missions.COMPLETED, missions.TURNED_IN)
    assert not missions.advance(database, 1, 713, missions.COMPLETED, missions.TURNED_IN)


def test_delivery_cannot_credit_another_mission_for_the_same_recipient(database):
    """Apply one deliberate hand-in only to the mission named by the action."""
    profiles = global_missions.parse_missions([item_objective(713, "deliver"), item_objective(714, "deliver")])
    for mid in profiles:
        assert missions.accept(database, 1, mid, missions.ACCEPTED, None)
    event = {"kind": "deliver", "item_id": 400, "count": 3, "source_id": 65, "operation_id": "delivery"}
    assert global_missions.credit_item_operation(database, profiles, 1, **event) == []
    assert global_missions.credit_item_operation(database, profiles, 1, mission_id=714, **event) == [(714, 3, True)]
    assert global_missions.credit_item_operation(database, profiles, 1, mission_id=713, **event) == []
    assert missions.mission_stage(database, 1, 713) == missions.ACCEPTED


def test_item_credit_requires_the_configured_scene(database):
    """Distinguish matching sources on separate maps."""
    row = item_objective(713, "gather", count=1)
    row["action"]["item_operation"]["scene_class"] = 91
    profiles = global_missions.parse_missions([row])
    assert missions.accept(database, 1, 713, missions.ACCEPTED, None)
    event = {"kind": "gather", "item_id": 400, "count": 1, "source_id": 65, "operation_id": "collect"}
    credit = global_missions.credit_item_operation
    assert credit(database, profiles, 1, scene_class=11, **event) == []
    assert credit(database, profiles, 1, scene_class=91, **event) == [(713, 1, True)]


def test_shop_exchange_does_not_complete_an_npc_barter(database):
    """Keep the manual token hand-in distinct from a shop offer with the same ID."""
    row = item_objective(713, "exchange", count=1)
    row["action"]["item_operation"]["payment"] = {"item_id": 401, "quantity": 1}
    profiles = global_missions.parse_missions([row])
    assert missions.accept(database, 1, 713, missions.ACCEPTED, None)
    event = {"kind": "exchange", "item_id": 400, "count": 1, "source_id": 65, "operation_id": "barter"}
    credit = global_missions.credit_item_operation
    assert credit(database, profiles, 1, **event) == []
    assert credit(database, profiles, 1, mission_id=713, **event) == [(713, 1, True)]


def test_paid_barter_requires_manual_acceptance(database):
    """Keep automatic mission acceptance from skipping the entry fee."""
    row = item_objective(713, "exchange", count=1)
    row["action"]["item_operation"].update(payment={"item_id": 401, "quantity": 1}, entry_fee_silver=7)
    barter = global_missions.parse_missions([row])[713]
    assert not barter.accept(database, 1)
    assert missions.mission_stage(database, 1, 713) is None
    assert barter.accept(database, 1, confirmed_item_entry=True)
    before = item_objective(712, "gather")
    before["auto_accept_next"] = 713
    with pytest.raises(ValueError):
        global_missions.parse_missions([before, row | {"prerequisite_id": 712}])


def test_gather_count_counts_operations_independently_of_item_yield(database):
    """Keep action-count goals distinct from item-count goals on the same node."""
    row = item_objective(713, "gather", count=2)
    row["action"]["item_operation"]["count_by"] = "operations"
    profiles = global_missions.parse_missions([row, item_objective(714, "gather", count=2)])
    for mid in profiles:
        assert missions.accept(database, 1, mid, missions.ACCEPTED, None)
    event = {"kind": "gather", "item_id": 400, "count": 10, "source_id": 65}
    credit = global_missions.credit_item_operation
    assert credit(database, profiles, 1, operation_id="first", **event) == [(713, 1, False), (714, 2, True)]
    assert credit(database, profiles, 1, operation_id="first", **event) == []
    assert credit(database, profiles, 1, operation_id="second", **event) == [(713, 2, True)]


def test_item_operation_progress_and_receipt_roll_back_together(database):
    """Allow a failed operation to retry without retaining its work or receipt."""
    profiles = global_missions.parse_missions([item_objective(713, "pickup", count=1)])
    assert missions.accept(database, 1, 713, missions.ACCEPTED, None)
    event = {"kind": "pickup", "item_id": 400, "count": 1, "source_id": 65, "operation_id": "drop:1"}
    credit = global_missions.credit_item_operation
    execute(database, text("SAVEPOINT item_mutation"))
    assert credit(database, profiles, 1, **event) == [(713, 1, True)]
    execute(database, text("ROLLBACK TO SAVEPOINT item_mutation"))
    execute(database, text("RELEASE SAVEPOINT item_mutation"))
    assert missions.mission_stage(database, 1, 713) == missions.ACCEPTED
    assert credit(database, profiles, 1, **event) == [(713, 1, True)]


@pytest.mark.parametrize(
    "step",
    ("UPDATE OF loot_count ON global_missions", "INSERT ON global_mission_item_operations"),
)
def test_item_operation_refuses_a_skipped_progress_write(database, step):
    """Make the caller roll back when a confirmed mutation loses its quest update."""
    profiles = global_missions.parse_missions([item_objective(713, "pickup", count=1)])
    assert missions.accept(database, 1, 713, missions.ACCEPTED, None)
    event = {"kind": "pickup", "item_id": 400, "count": 1, "source_id": 65, "operation_id": "drop:1"}
    execute(database, text("SAVEPOINT item_mutation"))
    execute(database, text(f"CREATE TRIGGER skip_credit BEFORE {step} BEGIN SELECT RAISE(IGNORE); END"))
    with pytest.raises(IntegrityError):
        global_missions.credit_item_operation(database, profiles, 1, **event)
    execute(database, text("ROLLBACK TO SAVEPOINT item_mutation"))
    execute(database, text("RELEASE SAVEPOINT item_mutation"))
    assert global_missions.credit_item_operation(database, profiles, 1, **event) == [(713, 1, True)]


@pytest.mark.parametrize("kind", ("deliver", "exchange", "pickup", "gather"))
def test_missing_item_operation_source_blocks_startup(kind):
    """Reject an objective with no configured source of the required action."""
    profiles = global_missions.parse_missions([item_objective(713, kind)])
    with pytest.raises(ValueError, match=f"713: no matching {kind} source"):
        global_missions.validate_item_operation_sources(profiles, {}, None, None, {})


def test_barter_output_and_reward_must_fit_the_same_backpack():
    """Reject exchanges that cannot deliver their combined outputs to the bag."""
    row = item_objective(713, "exchange", count=1)
    row["action"]["item_operation"]["payment"] = {"item_id": 401, "quantity": 1}
    row["items"] = [{"item_id": 402, "quantity": 1}]
    profiles = global_missions.parse_missions([row])
    items = {str(item_id): {"max_stack": 1, "bound": True} for item_id in (400, 401, 402)}
    with pytest.raises(ValueError, match="requires 2 backpack slots"):
        global_missions.validate_mission_rewards(profiles, parse_bag({"items": items, "slots": 1}))
    global_missions.validate_mission_rewards(profiles, parse_bag({"items": items, "slots": 2}))


@pytest.mark.parametrize(
    ("kind", "item_id", "source_id", "count"),
    [
        ("bad", 400, 65, 3),
        ("deliver", 400, 66, 3),
        ("gather", True, 65, 3),
        ("pickup", 400, 65, 0),
        ("exchange", 400, 0, 3),
        ("exchange", 400, 65, 2**31),
    ],
)
def test_invalid_item_objective_is_rejected(kind, item_id, source_id, count):
    """Reject invalid or unauthorised objective definitions during profile load."""
    row = item_objective(713, kind, item_id=item_id, source_id=source_id, count=count)
    with pytest.raises(ValueError):
        global_missions.parse_missions([row])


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
