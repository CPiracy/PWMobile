"""Exercise a public jump objective through native movement requests."""

import struct

import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from listeners import running_listeners
from protocol.fixture_fields import integer
from test_mission_movement_route import assign, perform_jump

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions as mission_store
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, TURNED_IN
from pwm.game.navigation import PoleGrid

CITY, JUMP, OPEN, ACTOR = 9436, 7515, 7516, 6002
SPAWN, LANDING = (0.25, 2.5, 0.25), (1.25, 2.5, 0.25)


def test_public_jump_opens_ordinary_successor_after_the_real_landing(tmp_path):
    """Complete an independent public jump and issue its configured follow-up.

    Args:
        tmp_path: Isolated SQLite directory.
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
            perform_jump(case, client, SPAWN, LANDING, serial)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, JUMP) == TURNED_IN
                assert mission_store.mission_stage(db, role, OPEN) == ACCEPTED
