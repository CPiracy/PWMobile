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


def test_moved_recipient_is_personal_and_restored_after_abandonment(tmp_path):
    """Replace only the active character's recipient and persist the choice across logins.

    Args:
        tmp_path: Isolated world database.
    """
    from loopback_client import pending_packets

    from pwm.game.global_game import CREATE_NPC, DELETE_OBJECT
    from pwm.game.global_missions import MISSION_ABANDON
    from pwm.protocol.catalog import command_type

    home = (0.25, 2.5, 0.25)
    end = (1.25, 2.5, 0.25)
    actor = SceneNpc(123, 42, home, 1, 0)
    scene = replace(flat_scene(6), npcs=(actor,))
    quest = dict(
        scene_class=11,
        mission_id=732,
        npc={"data_id": 42, "position": list(home), "radius": 0.5},
        turn_in_npc={"data_id": 42, "position": list(end), "radius": 0.5},
        action={"speak": True},
        move_recipient=True,
        can_abandon=True,
        experience=7,
    )
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "moving.db"

    def snapshot(client):
        """Collect visible contacts through one heartbeat."""
        positions = []
        client.send(1)
        for opcode, payload in pending_packets(client, "contact update"):
            if opcode == 2:
                break
            if opcode == DELETE_OBJECT:
                positions.append(("remove", command_type(opcode).FromString(payload).f1))
            if opcode == CREATE_NPC:
                base = command_type(opcode).FromString(payload).f1
                positions.append((base.f1, base.f2, (base.f3, base.f4, base.f5)))
        return positions

    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        roles = [
            game.create_role("local", name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for name in ("Maiden", "Hero")
        ]
        for role, expected in [(roles[0], home), (roles[1], home), (roles[0], end)]:
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                case.take(client, 12354)
                assert case.read_scene(client, role) == scene.spawn
                client.send(10276, integer(1, 1))
                assert snapshot(client) == [(123, 42, expected)]
                if role == roles[1]:
                    continue
                if expected == home:
                    client.send(11257, integer(1, 732))
                    assert snapshot(client) == [("remove", 123), (123, 42, end)]
                    assert not dialogue_updates(client, integer(1, 732) + integer(3, 3) + integer(4, 123))
                else:
                    client.send(MISSION_ABANDON, integer(1, 732))
                    assert snapshot(client) == [("remove", 123), (123, 42, home)]
                    client.send(11257, integer(1, 732))
                    assert snapshot(client) == [("remove", 123), (123, 42, end)]
                    client.send(13032, position(end))
                    assert dialogue_updates(client, integer(1, 732) + integer(3, 3) + integer(4, 123)) == [
                        integer(1, 732) + integer(2, 0) + integer(3, 2)
                    ]
        assert scene.npcs == (actor,)
