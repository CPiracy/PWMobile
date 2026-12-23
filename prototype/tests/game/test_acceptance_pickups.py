"""Exercise the acceptance pickup stage over the native loopback protocol."""

import math
from contextlib import contextmanager
from dataclasses import replace

import acceptance_starts
import pytest
import test_global_game as fixture
from acceptance_clock import AcceptanceClock
from acceptance_navigation import route_to
from loopback_client import integer, position
from test_acceptance_reach_navigation import flat_scene

from pwm.db import missions as mission_store
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MISSION_OPERATE_NPC, MISSION_STATE

PRIOR, PICKUP, NEXT = 3378, 3379, 3380


@pytest.mark.parametrize("automatic", [False, True], ids=["manual", "automatic"])
def test_acceptance_pickups_are_distinct_and_survive_reconnect(tmp_path, monkeypatch, automatic):
    """Collect timed objects without a reward or server quest for the hidden step.

    Args:
        tmp_path: Isolated database preserving progress across server lifetimes.
        monkeypatch: Select deterministic acceptance clock mode.
        automatic: Whether the owning quest is offered automatically before pickup.
    """
    monkeypatch.setenv("PWM_ACCEPTANCE_SOAK", "0")
    clock = AcceptanceClock()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "pickup-acceptance.sqlite3"
    scene = replace(
        flat_scene(8),
        npcs=(SceneNpc(6002, 602, (0.25, 2.5, 0.25), 1, 0), SceneNpc(6003, 603, (3.25, 2.5, 0.25), 1, 0)),
    )
    giver = {"data_id": 602, "position": list(scene.spawn), "radius": 0.2}
    receiver = {"data_id": 603, "position": [3.25, 2.5, 0.25], "radius": 0.2}
    objects = [
        {"object_id": object_id, "position": [x, 2.5, 0.25], "radius": 0.2, "seconds": 1}
        for object_id, x in ((298, 1.25), (299, 2.25), (300, 2.75))
    ]
    targets = [{"count": 3, "objects": objects}] if automatic else [{"count": 1, "objects": [obj]} for obj in objects]
    prior = {
        "scene_class": scene.class_id,
        "mission_id": PRIOR,
        "npc": giver,
        "action": {"complete_on_accept": True},
    }
    if automatic:
        prior["auto_accept_next"] = NEXT
    quests = [
        prior,
        {
            "scene_class": scene.class_id,
            "mission_id": NEXT,
            "npc": None if automatic else receiver,
            "turn_in_npc": receiver,
            "action": {"speak": True} if automatic else {"complete_on_accept": True},
            "pickup_prerequisite": {"pickup_mission_id": PICKUP, "scene_class": scene.class_id, "targets": targets},
            "silver": 11,
        },
    ]
    options = dict(quest=quests, starting_stats=fixture.LAB_STARTING_STATS, bag=fixture.HEALING_BAG)
    with case.serve(scene, **options) as (web, game):
        web.clock = clock
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "PickupRoute")
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            acceptance_starts.wait_for(client, 2)
            client.send(11257, integer(1, PRIOR))
            assert acceptance_starts.wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert acceptance_starts.wait_for(client, 12550) == {1: PRIOR, 2: 1}

        @contextmanager
        def select_role(state):
            """Reconnect at the stored pickup checkpoint.

            Args:
                state: Persisted account, role and position.

            Yields:
                Acknowledged loopback connection.
            """
            with acceptance_starts.acceptance_connection(case, game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, state[1]))
                case.take(client, 12354)
                point = case.read_scene(client, state[1], class_id=scene.class_id)
                assert math.dist(point, state[3]) < 0.001
                client.send(10276, integer(1, 1))
                acceptance_starts.check_vitals(client, role, game.role("local", role))
                yield client

        def walk_area(client, state, current_scene, start, area, *, pickup=False):
            """Follow a checked ground route and confirm the stored position.

            Args:
                client: Connected character.
                state: Current role checkpoint.
                current_scene: Scene containing the contact.
                start: Last confirmed position.
                area: Target area.
                pickup: Whether the destination is a pickup object.

            Returns:
                Saved position inside the contact.
            """
            for point in route_to(current_scene, start, area, pickup=pickup):
                client.send(13032, position(point))
            client.send(1)
            acceptance_starts.wait_for(client, 2)
            saved = tuple(game.role(state[0], state[1])[axis] for axis in "xyz")
            contact = current_scene.reaches_pickup if pickup else current_scene.reaches_objective
            assert contact(saved, area, inclusive=False)
            return saved

        state = ("local", role, scene.class_id, scene.spawn, PRIOR, "1:0")
        state = acceptance_starts.collect_pickup_prerequisite(
            state, game.missions[NEXT], web, game, clock, select_role, walk_area
        )
        with web.transaction() as database:
            assert game.missions[NEXT].pickup_prerequisite.met(database, role)
            assert set(mission_store.pickup_receipts(database, role, PICKUP)) == {298, 299, 300}
            assert mission_store.mission_stage(database, role, PICKUP) is None
            expected = mission_store.ACCEPTED if automatic else None
            assert mission_store.mission_stage(database, role, NEXT) == expected
        with select_role(state) as client:
            walk_area(client, state, scene, state[3], game.missions[NEXT].turn_in_npc.area)
            if automatic:
                client.send(MISSION_OPERATE_NPC, integer(1, NEXT) + integer(3, 3) + integer(4, 6003))
                assert acceptance_starts.wait_for(client, MISSION_STATE) == {1: NEXT, 2: 0, 3: 2}
            else:
                client.send(11257, integer(1, NEXT))
                assert acceptance_starts.wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, NEXT))
            assert acceptance_starts.wait_for(client, 12550) == {1: NEXT, 2: 1}
    with case.serve(scene, **options) as (web, game):
        with web.transaction() as database:
            assert game.missions[NEXT].pickup_prerequisite.met(database, role)
            assert mission_store.mission_stage(database, role, PICKUP) is None
            assert mission_store.mission_stage(database, role, NEXT) == mission_store.TURNED_IN
