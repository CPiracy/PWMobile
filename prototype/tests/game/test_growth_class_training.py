"""Exercise a class skill rank with real server balances and persisted evidence."""

from functools import partial

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.db.roles import owned_role, save_pill_balance
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT

CONTACT = {"position": list(SPAWN), "radius": 0.3, "data_id": flat_scene().npcs[0].data_id}
TRAINING = {
    "skills": [
        {
            "class_id": 101,
            "profession": 1,
            "variants": [20],
            "ranks": [{"silver": 0, "spirit": 0}, {"silver": 2, "spirit": 3}],
        },
        {
            "class_id": 102,
            "profession": 1,
            "variants": [25],
            "ranks": [{"silver": 0, "spirit": 0}, {"silver": 2, "spirit": 3}],
        },
        {
            "class_id": 303,
            "profession": 3,
            "variants": [30],
            "ranks": [{"silver": 0, "spirit": 0}, {"silver": 2, "spirit": 3}],
        },
    ]
}
OBJECTIVE = {
    "mission_id": 1991,
    "prerequisite_id": None,
    "scene_class": CITY,
    "npc": CONTACT,
    "action": {"character_objective": {"kind": "class_skill_rank", "target": 2}},
}


def test_class_skill_lesson_requires_every_eligible_purchased_rank(tmp_path):
    """Accept an earned rank and charge silver and spirit only for real increments."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "training.sqlite3"
    factory = partial(GlobalGameServer, class_training=TRAINING)
    with (
        case.serve(
            flat_scene(), quest=[OBJECTIVE], starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "SkillLesson")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        packets_through_heartbeat(client)
        with game.world.transaction(write=True) as db:
            save_wallet_balance(db, role, 0, 4)
            save_pill_balance(db, role, "skill_soul", 3)

        def train(key, *, accepts=True):
            """Send a Native skill level request and await the rank update."""
            body = integer(1, key) + integer(2, 0)
            client.send(11967, body)
            assert any(opcode == 10373 for opcode, _ in packets_through_heartbeat(client)) is accepts

        train(101)
        train(101)
        train(303, accepts=False)
        with game.world.transaction() as db:
            assert wallet_balance(db, role, 0, 0) == 2
            assert owned_role(db, "local", role)["skill_soul"] == 0
        assert request_result(client, MISSION_ACCEPT, 1991, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 1991, MISSION_COMMIT_RESULT)[2] == 0
        train(2501)
        train(2501, accepts=False)
        with game.world.transaction(write=True) as db:
            assert missions.mission_stage(db, role, 1991) == missions.ACCEPTED
            assert wallet_balance(db, role, 0, 0) == 2
            save_pill_balance(db, role, "skill_soul", 3)
        train(2501)
        train(2501, accepts=False)
        with game.world.transaction() as db:
            assert missions.mission_stage(db, role, 1991) == missions.COMPLETED
            assert wallet_balance(db, role, 0, 0) == 0
            assert owned_role(db, "local", role)["skill_soul"] == 0
        assert request_result(client, MISSION_COMMIT, 1991, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 1991, MISSION_COMMIT_RESULT)[2] == 0
