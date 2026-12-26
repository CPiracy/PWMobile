"""Exercise explicitly completed owned gathering objectives before paid tutorials."""

import test_global_game as fixture
from test_mission_choice_objectives import move_client, send
from test_mission_pickups import CITY, POINTS, SPAWN, flat_scene
from test_read_message_quest import request_result

from pwm.db import missions
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE_REQUEST,
)
from pwm.protocol.global_wire import LOGIN_RESULT


def test_native_owned_media_actions_require_active_mission_and_all_slots(tmp_path):
    """Prove that a server-owned timed gathering cannot be completed before acceptance.

    Args:
        tmp_path: Isolated test world for one gathering lesson.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "media.sqlite3"
    moment = [1800000000.0]
    key = 1937
    contact = {"position": list(SPAWN), "radius": 0.3, "data_id": flat_scene().npcs[0].data_id}
    quest = [
        dict(mission_id=1936, prerequisite_id=None, scene_class=CITY, npc=contact, action={"speak": True}),
        {
            "mission_id": key,
            "prerequisite_id": 1936,
            "scene_class": CITY,
            "npc": contact,
            "action": {"speak": True},
            "pickup_prerequisite": {
                "pickup_mission_id": key,
                "scene_class": CITY,
                "confirm_after_contact": True,
                "targets": [
                    {
                        "count": 1,
                        "objects": [{"object_id": 19370 + n, "position": list(point), "radius": 0.18, "seconds": 2}],
                    }
                    for n, point in enumerate(POINTS)
                ],
            },
        },
    ]

    def factory(world, *args, **kwargs):
        """Mount the test clock in the local server."""
        world.clock = lambda: moment[0]
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    with (
        case.serve(flat_scene(), quest=quest, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "MediaFinder")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, 1936, missions.TURNED_IN, None)
        move_client(client, POINTS[0])
        moment[0] += 3
        send(client, MISSION_STATE_REQUEST, key, 0, missions.COMPLETED)
        with game.world.transaction() as db:
            assert not missions.pickup_receipts(db, role, key)
        move_client(client, SPAWN)
        assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 1
        for index, point in enumerate(POINTS):
            move_client(client, point)
            moment[0] += 3
            send(client, MISSION_STATE_REQUEST, key, index, missions.COMPLETED)
        move_client(client, SPAWN)
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
