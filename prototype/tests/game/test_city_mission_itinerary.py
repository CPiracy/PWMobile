"""Exercise the acceptance scheduler and public portal through a neutral itinerary."""

from concurrent.futures import ThreadPoolExecutor

import acceptance_starts as acceptance
import test_global_game as fixture
from loopback_client import integer, position
from test_city_mission_portal import (
    CITY,
    ENTRY,
    GUIDE,
    LETTER,
    PRIOR,
    SOURCE,
    SPAWN,
    TARGET,
    WALK,
    profile,
)

from pwm.db import missions as mission_store
from pwm.game.global_missions import MISSION_STATE, MISSION_STATE_REQUEST, mission_target_state, parse_missions
from pwm.game.global_shop import SILVER_COIN, wallet_balance


def test_portal_branch_waits_for_local_sibling():
    """Finish the source city's tasks and return from private maps before departing."""
    source, city, quests = profile()
    local_id = WALK + 1
    quests.append(
        {
            "mission_id": local_id,
            "scene_class": SOURCE,
            "prerequisite_id": LETTER,
            "npc": {"data_id": GUIDE, "position": list(SPAWN), "radius": 0.2},
            "action": {"complete_on_accept": True},
        }
    )
    missions = parse_missions(quests)
    portal_sources = acceptance.continuation_portal_sources((source, city))
    assert portal_sources == {WALK: {SOURCE}}
    assert acceptance.exit_for_pending_branch(99, SOURCE, [missions[WALK]], [], portal_sources=portal_sources)
    state = ("local", 1, SOURCE, SPAWN, LETTER, "1:0")
    pending, considered = [], set()
    by_parent = {LETTER: [missions[WALK], missions[local_id]]}
    chosen, rejected = acceptance.next_continuation(
        state, by_parent, missions, pending, considered, portal_sources=portal_sources
    )
    assert chosen.mission_id == local_id
    assert not rejected
    state = (*state[:4], local_id, state[5])
    chosen, rejected = acceptance.next_continuation(
        state, by_parent, missions, pending, considered, portal_sources=portal_sources
    )
    assert chosen.mission_id == WALK
    assert not rejected and not pending


def test_two_roles_complete_the_city_itinerary(tmp_path):
    """Run two post-letter itineraries through the acceptance portal path.

    Args:
        tmp_path: Isolated world database shared by the two synthetic characters.
    """
    source, city, quests = profile()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "synthetic.db"
    wait = acceptance.wait_for
    quests[-1]["silver"] = 3
    options = dict(quest=quests, extra_scenes=(city,), starting_stats=fixture.LAB_STARTING_STATS)
    states = []

    with case.serve(source, **options) as (web, game):
        for account, key in (("local", fixture.TEST_KEY), ("second", fixture.OTHER_KEY)):
            with case.connect(game, case.ticket(web, key)[1]) as client:
                case.take(client, 10003)
                role = case.create(client, "Traveler" + account)
                case.read_scene(client, role, class_id=SOURCE)
                client.send(10276, integer(1, 1))
                client.send(1)
                wait(client, 2)
                client.send(11257, integer(1, PRIOR))
                assert wait(client, 10482)[2] == 1
                client.send(12895, integer(1, PRIOR))
                assert wait(client, 12550) == {1: PRIOR, 2: 1}
                client.send(MISSION_STATE_REQUEST, mission_target_state(LETTER, mission_store.COMPLETED))
                assert wait(client, MISSION_STATE) == {1: LETTER, 2: 0, 3: 2}
                client.send(12895, integer(1, LETTER))
                assert wait(client, 12550) == {1: LETTER, 2: 1}
                states.append(((account, role, SOURCE, SPAWN, LETTER, "1:0"), key))

        def run(pair):
            """Reconnect one role, traverse the portal, and prove its single report reward.

            Args:
                pair: Persisted checkpoint and loopback login key.

            Returns:
                The portal checkpoint retained by the acceptance helper.
            """
            state, key = pair
            account, role, *_ = state
            with case.connect(game, case.ticket(web, key)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                case.take(client, 12354)
                case.read_scene(client, role, class_id=SOURCE)
                client.send(10276, integer(1, 1))
                client.send(1)
                wait(client, 2)

                def walk_area(client, state, scene, start, area):
                    """Save a checked step on the synthetic flat navigation grid.

                    Args:
                        client: Connection owned by the checkpoint role.
                        state: Current acceptance checkpoint.
                        scene: Map containing both the start and the target.
                        start: Saved starting point.
                        area: Area describing the destination.

                    Returns:
                        Verified saved position after movement.
                    """
                    assert scene.accepts_move(start, area.position), state
                    client.send(13032, position(area.position))
                    client.send(1)
                    wait(client, 2)
                    saved = tuple(game.role(account, role)[k] for k in "xyz")
                    assert scene.reaches_objective(saved, area), state
                    return saved

                def assignment(client, state, scene, expected):
                    """Verify the ordinary assignment and its public scene acknowledgement.

                    Args:
                        client: Connection receiving its destination assignment.
                        state: Previous acceptance checkpoint.
                        scene: Expected public map.
                        expected: Authored arrival point.

                    Returns:
                        Allocated position confirmed by the server.
                    """
                    point = case.read_scene(client, role, class_id=scene.class_id, include_config=False)
                    assert point == expected, state
                    client.send(10276, integer(1, 1))
                    client.send(1)
                    wait(client, 2)
                    assert game.role(account, role)["scene_class"] == scene.class_id, state
                    return point

                def holdings(role, mission):
                    """Read the balance affected by this synthetic quest.

                    Args:
                        role: Character receiving the reward.
                        mission: Authored objective with a silver reward.

                    Returns:
                        Current amount of silver owned by the character.
                    """
                    assert mission.silver == 3
                    with web.transaction() as database:
                        return wallet_balance(database, role, SILVER_COIN, 0)

                mission = game.missions[WALK]
                before = game.role(account, role)
                initial_silver = holdings(role, mission)
                result = acceptance.enter_cross_map_portal(
                    client, state, mission, web, game, walk_area, assignment, holdings, before, initial_silver
                )
                assert result[2:4] == (CITY, ENTRY)

                client.send(MISSION_STATE_REQUEST, mission_target_state(WALK, mission_store.COMPLETED))
                client.send(1)
                wait(client, 2)
                with web.transaction() as database:
                    assert mission_store.mission_stage(database, role, WALK) == mission_store.ACCEPTED

                walk_area(client, result, city, ENTRY, mission.action)
                acceptance.check_reach_after_walk(client, mission, web, role)
                client.send(12895, integer(1, WALK))
                assert wait(client, 12550) == {1: WALK, 2: 0}

                walk_area(client, result, city, TARGET, mission.turn_in_npc.area)
                for expected in (1, 0):
                    client.send(12895, integer(1, WALK))
                    assert wait(client, 12550) == {1: WALK, 2: expected}
                assert game.role(account, role)["experience"] == before["experience"] + mission.experience
                assert holdings(role, mission) == initial_silver + mission.silver
                with web.transaction() as database:
                    assert mission_store.mission_stage(database, role, WALK) == mission_store.TURNED_IN
                return result

        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(run, states))
        assert all(state[2] == CITY for state in result)
