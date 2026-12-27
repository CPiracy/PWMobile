"""Verify that the Promotion lesson pauses only its signed-in participant."""

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.db.roles import owned_role, save_role_progression
from pwm.game.global_game import ENTER_SCENE_OK, MANUAL_LEVEL_UP
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT


def test_promotion_preserves_auto_growth_for_unassigned_characters(tmp_path):
    """Only a participant pauses at 59 and the standard manual command crosses the boundary."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "promotion.sqlite3"
    quest = {
        "mission_id": 703,
        "prerequisite_id": None,
        "scene_class": CITY,
        "npc": None,
        "access": {"min_level": 59},
        "action": {"character_objective": {"kind": "promotion", "target": 60}},
    }
    progression = {
        "automatic": {
            "server_level": 62,
            "max_auto_level": 62,
            "levels": {
                str(level): {"exp_required": 100, "stat_increases_by_profession": {"1": {}}} for level in range(1, 62)
            },
        }
    }
    with case.serve(
        flat_scene(),
        quest=[quest],
        progression=progression,
        starting_stats=fixture.LAB_STARTING_STATS,
    ) as (web, game):
        enrolled, independent = [
            game.create_role("local", name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for name in ("PromotionLesson", "IndependentGrowth")
        ]
        for role in (enrolled, independent):
            with game.world.transaction(write=True) as db:
                save_role_progression(db, dict(owned_role(db, "local", role), level=59, experience=0))
        assert game.grant_experience("local", independent, 100)
        assert game.role("local", independent)["level"] == 60
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, LOGIN_RESULT)
            client.send(11271, integer(1, enrolled))
            case.take(client, 12354)
            case.read_scene(client, enrolled, level=59, class_id=CITY)
            send(client, ENTER_SCENE_OK, 1)
            packets_through_heartbeat(client)
            assert request_result(client, MISSION_ACCEPT, 703, MISSION_ACCEPT_RESULT)[2] == 1
            assert game.grant_experience("local", enrolled, 100)
            assert game.role("local", enrolled)["level"] == 59
            assert game.role_view_attributes(game.role("local", enrolled))[112] == 59
            assert request_result(client, MISSION_COMMIT, 703, MISSION_COMMIT_RESULT)[2] == 0
            client.send(MANUAL_LEVEL_UP, integer(1, 0))
            packets_through_heartbeat(client)
            assert game.role("local", enrolled)["level"] == 60
            assert request_result(client, MISSION_COMMIT, 703, MISSION_COMMIT_RESULT)[2] == 1
        with game.world.transaction() as db:
            assert missions.mission_stage(db, enrolled, 703) == missions.TURNED_IN
