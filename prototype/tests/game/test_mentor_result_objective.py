"""Check that mentor objectives consume only new durable results of their owner."""

from functools import partial

import test_global_game as fixture
import test_personal_open_defeats as personal
from protocol.fixture_fields import integer
from test_local_mentor import ACCOUNTS, board, create, open_session
from test_personal_open_defeats import POINT, QUESTS, SCENE_PROFILE

from pwm.config.models import Settings
from pwm.db import missions
from pwm.db.wallet import wallet_balance
from pwm.game.global_missions import MISSION_COMMIT
from pwm.game.global_shop import SILVER_COIN
from pwm.game.global_world_time import DAY_SECONDS


def test_new_results_only_count_for_the_enrolled_learner_across_restart(tmp_path):
    """Reject historical, duplicate and foreign results before paying exactly once."""
    from pwm.game.global_mentor_results import record

    case = personal.PersonalDefeatTest()
    case.database = tmp_path / "mentor-results.sqlite3"
    quest = QUESTS[0] | {
        "repeat_daily": True,
        "can_abandon": False,
        "prerequisite_id": None,
        "action": {"mentor_result": {"kind": "crazy_stone", "count": 2}},
        "silver": 11,
    }
    key = quest["mission_id"]
    settings = Settings.model_validate({"game": {"mentor": {"mentor_min_level": 1, "missions": [key]}}})
    serve = partial(
        case.serve,
        SCENE_PROFILE,
        settings=settings,
        quest=quest,
        starting_stats=fixture.LAB_STARTING_STATS,
        accounts=ACCOUNTS,
    )
    now = 220000
    with serve() as (world, game):
        world.clock = lambda: now
        mentor, student, other = (create(game, account) for account in ACCOUNTS)
        owner, learner, outsider = (open_session(world, account) for account in ACCOUNTS)
        with world.transaction(write=True) as db:
            assert record(game, db, student, "crazy_stone", 41) == ()
        state, created = board(world, owner, mentor, "invite", apprentice_id=student, request_key="one")
        assert state == 200
        pair = created["relationships"][0]["id"]
        assert board(world, outsider, other, "consent", relationship_id=pair)[0] == 409
        assert board(world, learner, student, "consent", relationship_id=pair)[0] == 200
        state, offered = board(world, owner, mentor, "offer", relationship_id=pair, mission_id=key, request_key="task")
        assert state == 200
        proposal = offered["offers"][0]["id"]
        assert board(world, outsider, other, "enroll", offer_id=proposal)[0] == 409
        game.save_position("second", student, POINT, scene=SCENE_PROFILE)
        assert board(world, learner, student, "enroll", offer_id=proposal)[0] == 200
        with world.transaction(write=True) as db:
            assert record(game, db, student, "crazy_stone", 41) == ()
            assert record(game, db, other, "crazy_stone", 42) == ()
            assert record(game, db, student, "crazy_stone", 42) == ((key, 1, False),)
            assert record(game, db, student, "crazy_stone", 42) == ()
            assert missions.active_objective_count(db, student, key) == 1
            assert missions.mission_stage(db, student, key) == missions.ACCEPTED

    with serve() as (world, game):
        world.clock = lambda: now
        _, ticket = case.ticket(world, ACCOUNTS["second"])
        with case.connect(game, ticket) as client:
            case.select(client, student)
            client.send(MISSION_COMMIT, integer(1, key))
            assert case.take(client, 12550)[2] == 0
            case.replies(client)
            with world.transaction(write=True) as db:
                assert record(game, db, student, "crazy_stone", 42) == ()
                assert record(game, db, student, "crazy_stone", 43) == ((key, 2, True),)
                assert record(game, db, student, "crazy_stone", 44) == ()
            client.send(MISSION_COMMIT, integer(1, key))
            assert case.take(client, 12550)[2] == 1
            case.replies(client)
            client.send(MISSION_COMMIT, integer(1, key))
            assert case.take(client, 12550)[2] == 0
            case.replies(client)
            owner, learner = (open_session(world, account) for account in ("local", "second"))
            assert (
                board(world, owner, mentor, "offer", relationship_id=pair, mission_id=key, request_key="same")[0] == 409
            )
            now += DAY_SECONDS
            state, offered = board(
                world, owner, mentor, "offer", relationship_id=pair, mission_id=key, request_key="later"
            )
            assert state == 200
            proposal = next(item["id"] for item in offered["offers"] if item["status"] == "offered")
            assert board(world, learner, student, "enroll", offer_id=proposal)[0] == 200
        with world.transaction(write=True) as db:
            assert record(game, db, student, "crazy_stone", 44) == ()
            assert missions.active_objective_count(db, student, key) == 0
            assert wallet_balance(db, student, SILVER_COIN, 0) == 11
