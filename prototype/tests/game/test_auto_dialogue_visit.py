"""Check dialogues with a durable waypoint prerequisite."""

from dataclasses import replace

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer, position
from test_acceptance_reach_navigation import flat_scene
from test_mission_dialogue import dialogue_updates

from pwm.db import missions as mission_store
from pwm.game.global_game import SceneNpc


@pytest.mark.parametrize("manual", [False, True])
def test_dialogue_requires_visited_waypoint_across_restarts(tmp_path, manual):
    """Require a fresh route after the parent and preserve the visit across reconnection."""
    scene = flat_scene(6)
    point = scene.spawn
    waypoint = (1.25, 2.5, 0.25)
    scene = replace(scene, npcs=(SceneNpc(123, 42, point, 1, 0),))
    npc = {"data_id": 42, "position": list(point), "radius": 0.5}
    quests = [
        dict(
            scene_class=11,
            mission_id=731,
            npc=npc,
            action={"complete_on_accept": True},
            **({} if manual else {"auto_accept_next": 732}),
        ),
        dict(
            scene_class=11,
            mission_id=732,
            npc=npc if manual else None,
            turn_in_npc=npc,
            prerequisite_id=731,
            action={"speak": True, "visit_before_speech": {"position": list(waypoint), "radius": 0.25}},
            experience=7,
        ),
    ]
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "visit.db"
    message = integer(1, 732) + integer(3, 3) + integer(4, 123)
    with case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "AutoVisit", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == point
            client.send(10276, integer(1, 1))
            assert not dialogue_updates(client, message)
            client.send(13032, position(waypoint))
            client.send(13032, position(point))
            assert not dialogue_updates(client, message)
            client.send(11257, integer(1, 731))
            wait_for(client, 10482)
            client.send(12895, integer(1, 731))
            assert wait_for(client, 12550) == {1: 731, 2: 1}
            if manual:
                client.send(13032, position(waypoint))
                client.send(13032, position(point))
                client.send(11257, integer(1, 732))
                assert wait_for(client, 10482)[2] == 1
            assert not dialogue_updates(client, message)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 732) == mission_store.ACCEPTED

    with case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == point
            client.send(10276, integer(1, 1))
            assert not dialogue_updates(client, message)
            client.send(12895, integer(1, 732))
            assert wait_for(client, 12550) == {1: 732, 2: 0}
            client.send(13032, position(waypoint))
            assert not dialogue_updates(client, message)
            client.send(13032, position(point))
            assert not dialogue_updates(client)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 732) == mission_store.ACCEPTED

    with case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == point
            client.send(10276, integer(1, 1))
            assert dialogue_updates(client, message, message) == [integer(1, 732) + integer(2, 0) + integer(3, 2)]
            assert game.role("local", role)["experience"] == 0
            client.send(12895, integer(1, 732))
            assert wait_for(client, 12550) == {1: 732, 2: 1}
            client.send(12895, integer(1, 732))
            assert wait_for(client, 12550) == {1: 732, 2: 0}
            assert game.role("local", role)["experience"] == 7
