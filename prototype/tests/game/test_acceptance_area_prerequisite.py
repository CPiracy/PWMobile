"""Exercise the acceptance area stage through real local TCP and server restarts."""

import math
import struct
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
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE
from pwm.game.global_shop import SILVER_COIN, wallet_balance

PRIOR, STEP, NEXT = 2375, 2376, 2377


@pytest.mark.parametrize(("count", "arrival", "seconds"), [(1, False, 0), (3, True, 2)])
def test_acceptance_areas_resume_after_restart(tmp_path, monkeypatch, count, arrival, seconds):
    """Keep a partial area checkpoint without granting rewards until child delivery.

    Args:
        tmp_path: Isolated world database spanning listener lifetimes.
        monkeypatch: Select deterministic acceptance clock mode.
        count: Number of explicit targets in the client step.
        arrival: Whether the child leads to a private scene.
        seconds: Configured duration for each action.
    """
    monkeypatch.setenv("PWM_ACCEPTANCE_SOAK", "0")
    clock = AcceptanceClock()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "area-acceptance.sqlite3"
    scene = replace(
        flat_scene(8),
        npcs=(SceneNpc(6002, 602, (0.25, 2.5, 0.25), 1, 0), SceneNpc(6003, 603, (3.75, 2.5, 0.25), 1, 0)),
    )
    giver = {"data_id": 602, "position": list(scene.spawn), "radius": 0.2}
    receiver = {"data_id": 603, "position": [3.75, 2.5, 0.25], "radius": 0.2}
    areas = [{"position": [x, 2.5, 0.25], "radius": 0.2, "seconds": seconds} for x in (1.25, 2.25, 3.25)[:count]]
    quests = [
        {
            "scene_class": scene.class_id,
            "mission_id": PRIOR,
            "npc": giver,
            "action": {"complete_on_accept": True},
        },
        {
            "scene_class": scene.class_id,
            "mission_id": NEXT,
            "npc": receiver,
            "action": {"complete_on_accept": True},
            "area_prerequisite": {"area_mission_id": STEP, "scene_class": scene.class_id, "areas": areas},
            "silver": 11,
        },
    ]
    private = replace(scene, class_id=185, npcs=(), arrival_only=True, exit_to=scene.class_id)
    if arrival:
        quests[-1]["action"] = {"arrival_scene": private.class_id}
    options = dict(
        quest=quests,
        starting_stats=fixture.LAB_STARTING_STATS,
        bag=fixture.HEALING_BAG,
        extra_scenes=(private,) if arrival else (),
    )

    @contextmanager
    def select_role(state):
        """Reconnect at the persisted position after the preceding area action."""
        with acceptance_starts.acceptance_connection(case, game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, state[1]))
            case.take(client, 12354)
            point = case.read_scene(client, state[1], class_id=scene.class_id)
            assert math.dist(point, state[3]) < 0.001
            client.send(10276, integer(1, 1))
            acceptance_starts.check_vitals(client, role, game.role("local", role))
            yield client

    def walk_area(client, state, current_scene, start, area):
        """Execute a supported ordinary movement route and confirm saved coordinates."""
        for point in route_to(current_scene, start, area):
            client.send(13032, position(point))
        client.send(1)
        acceptance_starts.wait_for(client, 2)
        saved = tuple(game.role(state[0], state[1])[axis] for axis in "xyz")
        assert current_scene.reaches_objective(saved, area, inclusive=False)
        return saved

    def verify(expected, stage=None, silver=0):
        """Read exact durable evidence, owning stage and earned currency."""
        with web.transaction() as database:
            assert set(mission_store.area_receipts(database, role, STEP)) == expected
            assert mission_store.mission_stage(database, role, STEP) is None
            assert mission_store.mission_stage(database, role, NEXT) == stage
            assert wallet_balance(database, role, SILVER_COIN, 0) == silver

    with case.serve(scene, **options) as (web, game):
        web.clock = clock
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "AreaRoute")
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            acceptance_starts.wait_for(client, 2)
            client.send(11257, integer(1, PRIOR))
            assert acceptance_starts.wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert acceptance_starts.wait_for(client, 12550) == {1: PRIOR, 2: 1}
        state = ("local", role, scene.class_id, scene.spawn, PRIOR, "1:0")
        state = acceptance_starts.collect_area_prerequisite(
            state, game.missions[NEXT], web, game, clock, select_role, walk_area, max_new=1
        )
        verify({0})
        assert scene.reaches_objective(state[3], game.missions[NEXT].area_prerequisite.areas[0], inclusive=False)
    with case.serve(scene, **options) as (web, game):
        web.clock = clock
        state = acceptance_starts.collect_area_prerequisite(
            state, game.missions[NEXT], web, game, clock, select_role, walk_area
        )
        verify(set(range(count)))
        assert scene.reaches_objective(state[3], game.missions[NEXT].area_prerequisite.areas[-1], inclusive=False)
        with select_role(state) as client:
            walk_area(client, state, scene, state[3], game.missions[NEXT].npc.area)
            client.send(11257, integer(1, NEXT))
            assert acceptance_starts.wait_for(client, 10482)[2] == 1
            if arrival:
                client.send(MISSION_SPECIAL_OPERATE, integer(1, NEXT))
                assert acceptance_starts.wait_for(client, MISSION_STATE) == {1: NEXT, 2: 0, 3: 1}
                packet = acceptance_starts.wait_for(client, 10954)
                assert (packet[1], packet[2], packet[5]) == (private.class_id, role, role)
                point = tuple(struct.unpack("<f", packet[i])[0] for i in (6, 7, 8))
                acceptance_starts.wait_for(client, 12507)
                client.send(10276, integer(1, 1))
                assert acceptance_starts.wait_for(client, MISSION_STATE) == {1: NEXT, 2: 0, 3: 2}
                assert acceptance_starts.wait_for(client, 12550) == {1: NEXT, 2: 1}
                finished = ("local", role, private.class_id, point, NEXT, "1:0")

                def copy_assignment(client, state, destination, expected):
                    """Confirm the ordinary exit packet and persisted public position."""
                    packet = acceptance_starts.wait_for(client, 10954)
                    assert (packet[1], packet[2], packet[5]) == (destination.class_id, destination.instance, role)
                    point = tuple(struct.unpack("<f", packet[i])[0] for i in (6, 7, 8))
                    assert math.dist(point, expected) < 0.001
                    acceptance_starts.wait_for(client, 12507)
                    client.send(10276, integer(1, 1))
                    client.send(1)
                    acceptance_starts.wait_for(client, 2)
                    assert game.role(state[0], state[1])["scene_class"] == destination.class_id
                    return point

                stayed = acceptance_starts.exit_completed_arrival(
                    client, finished, game.missions[NEXT], web, game, (), (), copy_assignment
                )
                assert stayed == finished
                exited = acceptance_starts.exit_completed_arrival(
                    client, finished, game.missions[NEXT], web, game, (game.missions[PRIOR],), (), copy_assignment
                )
                assert exited[2:] == (scene.class_id, scene.spawn, NEXT, "1:0")
            else:
                client.send(12895, integer(1, NEXT))
                assert acceptance_starts.wait_for(client, 12550) == {1: NEXT, 2: 1}
        verify(set(range(count)), mission_store.TURNED_IN, 11)
