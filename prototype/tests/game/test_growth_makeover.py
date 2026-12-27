"""Verify the personal makeover commits one real wardrobe change."""

from dataclasses import replace

import test_global_game as fixture
import test_mission_trials as trial_fixture
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_scene_events import CONTACT, POINT, SCENE, SOURCE, STATION
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import costumes, missions
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
)

MAKEOVER = 3246
ROOM = 329
OUTFITS = [{"fashion_id": 4, "visual_id": 131}, {"fashion_id": 1, "visual_id": 124}]


def test_artist_changes_only_the_assigned_roles_wardrobe():
    """Require the authorized copy interaction and persist one visible new outfit."""
    rules = [
        {
            "mission_id": MAKEOVER,
            "prerequisite_id": None,
            "scene_class": SOURCE,
            "npc": CONTACT,
            "turn_in_npc": CONTACT,
            "action": {
                "copy_scene": {
                    "scene_class": ROOM,
                    "profession": 1,
                    "min_level": 1,
                    "excluded_missions": [],
                    "return_position": list(POINT),
                    "enter_on_accept": False,
                    "entry_area": {"position": list(STATION), "radius": 0.24},
                    "events": [
                        {
                            "interaction": {"position": list(STATION), "radius": 0.24},
                            "wardrobe": OUTFITS,
                        }
                    ],
                }
            },
        }
    ]
    private = replace(SCENE, class_id=ROOM, environment_id=1, exit_to=SOURCE, personal_copy=True, npcs=())
    case = trial_fixture.TimedEncounterConnectionTest()
    case.setUp()
    try:
        with case.serve(
            SCENE,
            extra_scenes=(private,),
            quest=rules,
            starting_stats=fixture.LAB_STARTING_STATS,
            bag={"slots": 20, "items": {"1": {"max_stack": 10, "bound": True}}},
        ) as (
            web,
            game,
        ):
            role = case.role(game, "CostumeGuest")
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                case.take(client, 12354)
                case.read_scene(client, role, class_id=SOURCE, config={587: 0, 690: 0, 801: 1, 1597: 2147483647})
                client.send(10276, integer(1, 1))
                packets_through_heartbeat(client)
                assert request_result(client, MISSION_ACCEPT, MAKEOVER, MISSION_ACCEPT_RESULT)[2] == 1
                client.send(MISSION_SPECIAL_OPERATE, integer(1, MAKEOVER))
                packets_through_heartbeat(client)
                assert game.role("local", role)["scene_class"] == SOURCE
                client.send(13032, position(STATION))
                client.send(MISSION_SPECIAL_OPERATE, integer(1, MAKEOVER))
                case.open(client, role, ROOM)
                proof = integer(1, MAKEOVER) + integer(2, 0) + integer(3, 2)
                client.send(MISSION_STATE_REQUEST, proof)
                packets_through_heartbeat(client)
                assert case.stage(game, role, MAKEOVER) == missions.ACCEPTED
                with game.world.transaction(write=True) as db:
                    costumes.unlock_costume(db, role, 4)
                    costumes.equip_costume(db, role, 4)
                    assert costumes.toggle_costume(db, role) == (4, False)
                client.send(13032, position(STATION))
                client.send(MISSION_STATE_REQUEST, proof)
                case.open(client, role, SOURCE)
                with game.world.transaction() as db:
                    assert costumes.load_costumes(db, role) == ({1: None, 4: None}, 1, True)
                client.send(MISSION_STATE_REQUEST, proof)
                packets_through_heartbeat(client)
                assert request_result(client, MISSION_COMMIT, MAKEOVER, MISSION_COMMIT_RESULT)[2] == 1
                assert request_result(client, MISSION_COMMIT, MAKEOVER, MISSION_COMMIT_RESULT)[2] == 0
    finally:
        case.doCleanups()
