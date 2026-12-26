"""Use native movement to verify trail credit and its private public boundaries."""

import struct

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from listeners import running_listeners
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_movement_route import assign

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions as mission_store
from pwm.game.global_game import LEAVE_COPY_SCENE, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, TURNED_IN
from pwm.game.navigation import PoleGrid

CITY, ROOM, START_MISSION, WALK = 9436, 9437, 7514, 7515
START, MID, END = (0.25, 2.5, 0.25), (1.25, 2.5, 0.25), (2.25, 2.5, 0.25)


@pytest.mark.parametrize(("private", "area_gate"), [(False, False), (True, False), (True, True)])
def test_role_must_follow_paced_movement_without_a_shortcut(tmp_path, private, area_gate):
    """Use TCP to reject the target shortcut, timer-only progress and early commit."""
    moment = [1000.0]
    contact = {"position": list(START), "radius": 0.2, "data_id": 602}
    route = {
        "mode": "follow",
        "positions": [list(START), list(MID), list(END)],
        "radius": 0.2,
        "seconds": 2,
        "leash": 0.85,
        "actor_data_id": 603,
    }
    simple_quest = {
        "mission_id": WALK,
        "scene_class": CITY,
        "npc": contact,
        "prerequisite_id": START_MISSION,
        "trail": route,
    }
    if private:
        simple_quest["action"] = {"arrival_scene": ROOM}
        if area_gate:
            simple_quest.update(
                area_in_arrival=True,
                area_prerequisite={
                    "area_mission_id": 7513,
                    "scene_class": ROOM,
                    "areas": [{"position": list(START), "radius": 0.2, "seconds": 2}],
                },
            )
    else:
        simple_quest.update(action={"position": list(END), "radius": 0.2}, turn_in_on_public_move=True)
    quests = [
        {"mission_id": START_MISSION, "scene_class": CITY, "npc": contact, "action": {"complete_on_accept": True}},
        simple_quest,
    ]
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    floor = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 4.0, 1.5, 0.0, 8, 3) + cell * (8 * 3))
    city = Scene(CITY, START, ground=floor, require_ground_contact=True, npcs=(SceneNpc(6002, 602, START, 1, 1),))
    rooms = (
        (
            Scene(
                ROOM,
                START,
                ground=floor,
                require_ground_contact=True,
                arrival_only=True,
                exit_to=CITY,
                exit_position=START,
            ),
        )
        if private
        else ()
    )
    case = walk_fixture.ArrivalWalkTest()
    with (
        LocalWorldServer(tmp_path / "trail.sqlite", port=0, accounts=fixture.ACCOUNTS) as web,
        GlobalGameServer(
            web,
            0,
            city,
            quest=quests,
            extra_scenes=rooms,
            starting_stats=fixture.LAB_STARTING_STATS,
            scene_players=True,
            send_mask=fixture.SERVER_MASK,
        ) as game,
    ):
        web.game = game
        web.clock = lambda: moment[0]
        with running_listeners(web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "TrailTester", profession=1)
            assign(case, client, role, CITY)
            for key in (START_MISSION, WALK):
                client.send(11257, integer(1, key))
                assert case.reply(client, 10482)[2] == 1
                if key == START_MISSION:
                    client.send(12895, integer(1, key))
                    assert case.reply(client, 12550) == {1: key, 2: 1}
            if private:
                client.send(11385, integer(1, WALK))
                assign(case, client, role, ROOM, instance=role)

            def move(point):
                """Wait for each authenticated movement to be committed."""
                client.send(13032, position(point))
                case.barrier(client)

            def state():
                """Return the sole role's movement count and mission state."""
                with web.transaction() as db:
                    return (
                        mission_store.active_objective_count(db, role, WALK),
                        mission_store.mission_stage(db, role, WALK),
                    )

            move(END)
            client.send(12895, integer(1, WALK))
            assert case.reply(client, 12550) == {1: WALK, 2: 0}
            assert state() == (0, ACCEPTED)
            move(START)
            if area_gate:

                def confirm_area(stage):
                    """Send one native request for the timed client action."""
                    client.send(12040, integer(1, 7513) + integer(2, 0) + integer(3, stage))
                    case.barrier(client)

                confirm_area(ACCEPTED)
                confirm_area(2)
                with web.transaction() as db:
                    assert not mission_store.area_receipts(db, role, 7513)
                moment[0] += 2.25
                confirm_area(2)
                with web.transaction() as db:
                    assert 0 in mission_store.area_receipts(db, role, 7513)
            move((0.55, 2.5, 0.25))
            moment[0] += 2.25
            case.barrier(client)
            assert state() == (0, ACCEPTED)
            move(MID)
            assert state() == (1, ACCEPTED)
            if private:
                client.send(LEAVE_COPY_SCENE)
                assign(case, client, role, CITY)
                assert state() == (1, ACCEPTED)
                client.send(11385, integer(1, WALK))
                assign(case, client, role, ROOM, instance=role)
                move(MID)
            move((1.55, 2.5, 0.25))
            moment[0] += 2.25
            move(END)
            assert state()[1] == TURNED_IN
            client.send(12895, integer(1, WALK))
            assert case.reply(client, 12550) == {1: WALK, 2: 0}
