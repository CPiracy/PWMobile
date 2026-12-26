"""Exercise a public jump objective through native movement requests."""

import struct

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from listeners import running_listeners
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_movement_route import assign, perform_jump
from test_read_message_quest import packets_through_heartbeat

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions as mission_store
from pwm.game.global_flight import FLIGHT_DATA, LAND, TAKEOFF
from pwm.game.global_game import MOVE, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, TURNED_IN
from pwm.game.navigation import PoleGrid

CITY, JUMP, OPEN, ACTOR = 9436, 7515, 7516, 6002
SPAWN, LANDING = (0.25, 2.5, 0.25), (1.25, 2.5, 0.25)


@pytest.mark.parametrize("aircraft", [None, 100])
def test_public_jump_opens_ordinary_successor_after_the_real_landing(tmp_path, aircraft):
    """Complete an independent public jump and issue its configured follow-up.

    Args:
        tmp_path: Isolated SQLite directory.
        aircraft: Optional city aircraft that must not validate the jump.
    """
    contact = {"position": list(SPAWN), "radius": 0.2, "data_id": 602}
    quests = [
        {
            "mission_id": JUMP,
            "scene_class": CITY,
            "prerequisite_id": None,
            "npc": contact,
            "auto_accept_next": OPEN,
            "action": {
                "movement_checkpoint": {
                    "mode": "jump",
                    "departure": {"position": list(SPAWN), "radius": 0.3},
                    "position": list(LANDING),
                    "radius": 0.3,
                }
            },
        },
        {
            "mission_id": OPEN,
            "scene_class": CITY,
            "npc": contact,
            "action": {"speak": True},
        },
    ]
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    floor = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 0.0, 6, 1) + cell * 6)
    city = Scene(
        CITY,
        SPAWN,
        ground=floor,
        require_ground_contact=True,
        practice_jump=True,
        practice_flight={"aircraft_id": aircraft, "profession": 1} if aircraft else None,
        npcs=(SceneNpc(ACTOR, 602, SPAWN, 1, 1),),
    )
    case = walk_fixture.ArrivalWalkTest()
    with (
        LocalWorldServer(tmp_path / "public-jump.db", port=0, accounts=fixture.ACCOUNTS) as web,
        GlobalGameServer(
            web,
            0,
            city,
            quest=quests,
            starting_stats=fixture.LAB_STARTING_STATS,
            scene_players=True,
            send_mask=fixture.SERVER_MASK,
        ) as game,
    ):
        web.game = game
        with running_listeners(web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "PublicJumper", profession=1)
            serial = assign(case, client, role, CITY, jump=True)
            client.send(11257, integer(1, JUMP))
            assert case.reply(client, 10482)[2] == 1
            client.send(12895, integer(1, JUMP))
            assert case.reply(client, 12550) == {1: JUMP, 2: 0}
            if aircraft:
                client.send(TAKEOFF, position(SPAWN) + integer(4, aircraft))
                assert FLIGHT_DATA in dict(packets_through_heartbeat(client))
                client.send(MOVE, position((LANDING[0], LANDING[1] + 2, LANDING[2])))
                packets_through_heartbeat(client)
                client.send(LAND, position(LANDING) + integer(4, aircraft))
                assert FLIGHT_DATA in dict(packets_through_heartbeat(client))
                assert game.role("local", role)["x"] == LANDING[0]
                with web.transaction() as db:
                    assert mission_store.mission_stage(db, role, JUMP) == ACCEPTED
                    assert mission_store.mission_stage(db, role, OPEN) is None
                client.send(MOVE, position(SPAWN))
                packets_through_heartbeat(client)
            perform_jump(case, client, SPAWN, LANDING, serial)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, JUMP) == TURNED_IN
                assert mission_store.mission_stage(db, role, OPEN) == ACCEPTED
