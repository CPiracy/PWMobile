"""Exercise the explicit report-only receipt path with ordinary authored access."""

from dataclasses import replace

import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer
from test_acceptance_reach_navigation import flat_scene
from test_mission_dialogue import dialogue_updates

from pwm.db import missions as mission_store
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MISSION_STATE_REQUEST, mission_target_state


def test_manual_report_requires_earned_parent_contact_and_separate_commit(tmp_path):
    point = (0.25, 2.5, 0.25)
    scene = replace(flat_scene(6), npcs=(SceneNpc(123, 42, point, 1, 0), SceneNpc(124, 99, point, 1, 0)))
    npc = {"data_id": 42, "position": list(point), "radius": 0.5}
    parent, child, gated = 730, 731, 732
    quests = [
        {
            "scene_class": 11,
            "mission_id": parent,
            "npc": npc,
            "prerequisite_id": None,
            "action": {"complete_on_accept": True},
        },
        {
            "scene_class": 11,
            "mission_id": child,
            "npc": npc,
            "turn_in_npc": npc,
            "prerequisite_id": parent,
            "action": {"speak": True},
            "access": {"min_level": 1, "any_of": [parent]},
            "experience": 7,
        },
        {
            "scene_class": 11,
            "mission_id": gated,
            "npc": npc,
            "turn_in_npc": npc,
            "prerequisite_id": parent,
            "action": {"speak": True},
            "access": {"min_level": 5, "any_of": [parent]},
        },
    ]
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "manual-report.db"
    correct = integer(1, child) + integer(3, 3) + integer(4, 123)
    wrong = integer(1, child) + integer(3, 3) + integer(4, 124)

    def connect(client, role):
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        case.take(client, 12354)
        case.read_scene(client, role)
        client.send(10276, integer(1, 1))

    def accept(client, key):
        client.send(11257, integer(1, key))
        wait_for(client, 10482)

    def commit(client, key, success):
        client.send(12895, integer(1, key))
        assert wait_for(client, 12550) == {1: key, 2: success}

    with case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "ManualReport", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            connect(client, role)
            accept(client, child)
            accept(client, parent)
            accept(client, child)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, parent) == mission_store.COMPLETED
                assert mission_store.mission_stage(database, role, child) is None
            commit(client, parent, 1)
            assert not dialogue_updates(client, correct)
            accept(client, gated)
            accept(client, child)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, child) == mission_store.ACCEPTED
                assert mission_store.mission_stage(database, role, gated) is None
            client.send(MISSION_STATE_REQUEST, mission_target_state(child, mission_store.COMPLETED))
            assert not dialogue_updates(client, wrong)
            commit(client, child, 0)
            assert dialogue_updates(client, correct, correct) == [integer(1, child) + integer(2, 0) + integer(3, 2)]
            assert game.role("local", role)["experience"] == 0

    with case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, child) == mission_store.COMPLETED
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            connect(client, role)
            assert not dialogue_updates(client, correct)
            commit(client, child, 1)
            commit(client, child, 0)
            assert game.role("local", role)["experience"] == 7
