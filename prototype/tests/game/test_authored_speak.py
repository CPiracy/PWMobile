"""Exercise authored speaking objectives without granting walking completion."""

from dataclasses import replace

import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer, position
from test_acceptance_reach_navigation import flat_scene
from test_mission_dialogue import dialogue_updates

from pwm.db import missions as mission_store
from pwm.game.global_game import SceneNpc


def test_speaking_requires_the_delivery_actor_and_survives_restart(tmp_path):
    """Walking, acceptance, and the wrong actor never complete a dialogue."""
    scene = flat_scene(6)
    giver = (0.25, 2.5, 0.25)
    delivery = (1.25, 2.5, 0.25)
    scene = replace(
        scene,
        npcs=(
            SceneNpc(123, 42, giver, 1, 0),
            SceneNpc(124, 43, delivery, 1, 0),
            SceneNpc(125, 99, delivery, 1, 0),
        ),
    )
    quest = dict(
        scene_class=11,
        mission_id=731,
        npc={"data_id": 42, "position": list(giver), "radius": 0.5},
        turn_in_npc={"data_id": 43, "position": list(delivery), "radius": 0.5},
        action={"speak": True},
        experience=7,
    )
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "speak.db"
    message = integer(1, 731) + integer(3, 3) + integer(4, 124)
    invalid = integer(1, 731) + integer(3, 3) + integer(4, 125)
    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "SpeakRoute", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == scene.spawn
            client.send(10276, integer(1, 1))
            assert not dialogue_updates(client, message)
            client.send(11257, integer(1, 731))
            wait_for(client, 10482)
            assert not dialogue_updates(client, message)
            client.send(13032, position(delivery))
            assert not dialogue_updates(client, invalid)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 731) == mission_store.ACCEPTED
            client.send(12895, integer(1, 731))
            assert wait_for(client, 12550) == {1: 731, 2: 0}
            assert dialogue_updates(client, message, message) == [integer(1, 731) + integer(2, 0) + integer(3, 2)]
            assert game.role("local", role)["experience"] == 0

    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert scene.reaches_objective(case.read_scene(client, role), game.missions[731].action)
            client.send(10276, integer(1, 1))
            assert not dialogue_updates(client, message)
            client.send(12895, integer(1, 731))
            assert wait_for(client, 12550) == {1: 731, 2: 1}
            client.send(12895, integer(1, 731))
            assert wait_for(client, 12550) == {1: 731, 2: 0}
            assert game.role("local", role)["experience"] == 7
