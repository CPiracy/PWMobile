"""Reach both sides of the Void island and settle their distinct native quests."""

import json
from unittest.mock import patch

from acceptance_exorcism import checkpoint, inventory, timed_action
from acceptance_late_progression import Clock, fields, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches, route_to
from acceptance_profile import load_profile, serve_profile
from acceptance_rank_ladder import private_fight
from test_global_game import ACCOUNTS, TEST_KEY
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions
from pwm.db.roles import save_role_progression
from pwm.game.global_game import CHANGE_SCENE_FEITIAN, LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST

CITY, UPPER_PORT, ISLAND, ROOM = 11, 38, 213, 478
PASSAGE, BATTLE, STATIONS = 4344, 4345, 4348
GUIDE = 6919


def check_payout(career, before, key):
    """Match the actual role balances to the mounted one-time quest reward.

    Args:
        career: The authenticated test character.
        before: Role balances before the settlement.
        key: Quest whose payment should be present.
    """
    quest = career.game.missions[key]
    bounty = tuple(current - earlier for current, earlier in zip(career.holdings(), before, strict=True))
    assert career.stage(key) == missions.TURNED_IN
    assert bounty == (quest.experience, quest.silver, quest.skill_soul)
    print(json.dumps({"mission": key, "payout": bounty}))


def check_upper_shore(career):
    """Use the original upper route and require the lower actions to refuse it.

    Args:
        career: Role in the city with both lower quest predecessors paid.
    """
    career.transfer(UPPER_PORT)
    career.transfer(ISLAND)
    assert career.role()["y"] > 290
    for key in (PASSAGE, STATIONS):
        career.accept(key, False)
    replies = career.request(CHANGE_SCENE_FEITIAN, (1, CITY))
    assert not fields(replies, 10954)
    assert career.scene().class_id == ISLAND
    career.transfer(UPPER_PORT)
    career.transfer(CITY)


def check_private_landing(career, key):
    """Acknowledge this quest's entry into the character's own private room.

    Args:
        career: Role at the lower public guide.
        key: Passage or station quest explicitly opening the shared template.
    """
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), ROOM)
    assert career.role()["scene_instance"] == career.role_id


def check_public_return(career):
    """Use the ordinary exit and require it to return to the lower guide.

    Args:
        career: Role in the private room.
    """
    career.acknowledge(career.request(LEAVE_COPY_SCENE), ISLAND)
    guide = career.game.missions[PASSAGE].npc
    point = tuple(career.role()[axis] for axis in "xyz")
    assert guide.area.contains(point)


def station_receipts(career):
    """Read the recorded stations for 4348 on this character.

    Args:
        career: The authenticated test character.

    Returns:
        Confirmed station indices and their recorded definition.
    """
    with career.game.world.transaction() as connection:
        return missions.area_receipts(connection, career.role_id, STATIONS)


def station_request(career):
    """Send the single client interaction used for each ordered station.

    Args:
        career: Role at the current station in the private room.
    """
    career.request(MISSION_STATE_REQUEST, (1, STATIONS), (2, 0), (3, missions.COMPLETED))


def check_passage_and_battle(career):
    """Enter 4344, reject another activity's proof and defeat both defenders.

    Args:
        career: Role at the lower guide with both private objectives accepted.
    """
    before = career.holdings()
    career.commit(PASSAGE, False)
    check_private_landing(career, PASSAGE)
    check_payout(career, before, PASSAGE)
    assert career.stage(BATTLE) == missions.ACCEPTED
    assert career.stage(STATIONS) == missions.ACCEPTED
    first_stop = career.game.missions[STATIONS].area_prerequisite.areas[0]
    career.walk(first_stop)
    station_request(career)
    assert not station_receipts(career)

    before = career.holdings()
    targets = [
        actor
        for actor in career.scene().npcs
        if (rule := career.game.combat_targets.get((ROOM, actor.server_id))) is not None
        and rule.requires_mission == BATTLE
    ]
    assert {actor.data_id for actor in targets} == {6924, 6925}
    assert len(targets) == 2
    for index, actor in enumerate(targets):
        rule = career.game.combat_targets[ROOM, actor.server_id]
        career.victory(actor, actor.server_id, rule.hp)
        assert career.stage(BATTLE) == (missions.TURNED_IN if index else missions.ACCEPTED)
    career.commit(BATTLE, False)
    check_payout(career, before, BATTLE)
    check_public_return(career)


def check_stations_and_report(career):
    """Preserve station progress across the exit and settle only at the lower guide.

    Args:
        career: Role at the lower public guide with 4348 accepted.
    """
    before = career.holdings()
    stops = career.game.missions[STATIONS].area_prerequisite.areas
    assert len(stops) == 3
    check_private_landing(career, STATIONS)
    career.walk(stops[-1])
    station_request(career)
    assert not station_receipts(career)
    career.walk(stops[0])
    station_request(career)
    first = station_receipts(career)
    assert set(first) == {0}
    check_public_return(career)
    career.commit(STATIONS, False)
    assert career.stage(STATIONS) == missions.ACCEPTED
    assert career.holdings() == before

    check_private_landing(career, STATIONS)
    assert station_receipts(career) == first
    for index, stop in enumerate(stops[1:], 2):
        career.walk(stop)
        station_request(career)
        assert len(station_receipts(career)) == index
    assert career.stage(STATIONS) == missions.COMPLETED
    career.commit(STATIONS, False)
    check_public_return(career)
    assert career.stage(STATIONS) == missions.COMPLETED
    career.commit(STATIONS)
    career.commit(STATIONS, False)
    check_payout(career, before, STATIONS)
    career.transfer(CITY)


def check_lower_landing(career):
    """Take the normal city transfer to the lower guide and confirm the saved contact.

    Args:
        career: Role waiting in the city for the public transfer.
    """
    career.transfer(ISLAND)
    assert career.role()["y"] < 200
    guide = career.game.missions[PASSAGE].npc
    point = tuple(career.role()[axis] for axis in "xyz")
    assert guide.data_id == GUIDE and guide.area.contains(point)


def test_native_void_lower_passage_stations_and_upper_regression(tmp_path):
    """Reach both shores from public transfers and settle each associated quest.

    Args:
        tmp_path: Isolated campaign database directory.
    """
    clock = Clock(2_000_000_000.0)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "void-shore.sqlite", ACCOUNTS, clock=clock) as (_, game),
    ):
        assert all(game.missions[key].access.min_level == 250 for key in (PASSAGE, STATIONS))
        control = game.create_role("local", "ShoreLevelGate", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])
        itinerary = game.create_role("local", "ShoreItinerary", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])
        with game.world.transaction(write=True) as db:
            save_role_progression(db, dict(control, level=249))
            save_role_progression(db, dict(itinerary, level=250))
            for parent in (4343, 4347):
                assert missions.accept(db, control["id"], parent, missions.TURNED_IN, None)

        with selected(game, clock, control["id"], account="local", ticket=TEST_KEY) as career:
            travel(career, CITY)
            check_lower_landing(career)
            for key in (PASSAGE, STATIONS):
                career.accept(key, False)
                assert career.stage(key) is None
            career.transfer(CITY)

        with selected(game, clock, itinerary["id"], account="local", ticket=TEST_KEY) as career:
            travel(career, CITY)
            career.finish(4346)
            private_fight(career, 4347)
            check_lower_landing(career)
            career.accept(PASSAGE, False)
            career.finish(4343)
            career.transfer(CITY)
            check_upper_shore(career)
            check_lower_landing(career)

            for key in (PASSAGE, STATIONS):
                career.accept(key)
            check_passage_and_battle(career)
            check_stations_and_report(career)
            assert all(career.stage(key) == missions.TURNED_IN for key in (4343, 4344, 4345, 4346, 4347, 4348))


def check_machine_action(career, key):
    """Complete one timed machine action with a native start and delayed confirmation.

    Args:
        career: Role on the island following the previous completed objective.
        key: Quest for fueling or starting the machine.
    """
    quest = career.game.missions[key]
    career.walk(quest.npc.area, dry_only=False)
    career.accept(key)
    career.walk(quest.action, dry_only=False)
    before = career.holdings()
    career.request(MISSION_STATE_REQUEST, (1, key), (2, 0), (3, missions.COMPLETED))
    assert career.stage(key) == missions.ACCEPTED
    career.request(MISSION_STATE_REQUEST, (1, key), (2, 0), (3, missions.ACCEPTED))
    timed_action(career, key, 0, quest.interaction_seconds - 1)
    assert career.stage(key) == missions.ACCEPTED
    timed_action(career, key, 0, 1)
    career.commit(key, False)
    check_payout(career, before, key)


def check_observations(career):
    """Observe the two stations in order and submit one successful public report.

    Args:
        career: Role that has already started the machine.
    """
    key = 4587
    quest = career.game.missions[key]
    career.walk(quest.npc.area, dry_only=False)
    career.accept(key)
    before, initial_goods = career.holdings(), inventory(career)
    first, second = quest.observe_sequence
    career.walk(second, dry_only=False)
    career.clock.value += second.seconds + 1
    career.game.service_actions()
    packets_through_heartbeat(career.client)
    assert career.stage(key) == missions.ACCEPTED
    for stop in (first, second):
        career.walk(stop, dry_only=False)
        career.clock.value += stop.seconds + 1
        career.game.service_actions()
        packets_through_heartbeat(career.client)
    assert career.stage(key) == missions.COMPLETED
    career.walk(quest.turn_in_npc.area, dry_only=False)
    career.commit(key)
    career.commit(key, False)
    check_payout(career, before, key)
    assert inventory(career)[2003] - initial_goods[2003] == 1


def test_native_island_machine_uses_grounded_moves_from_existing_port(tmp_path):
    """Follow server-approved floor support from the north port to 4585–4587.

    The dry-only navigation helper excludes submerged terrain. This scenario
    follows the ordinary server movement rule with no aircraft or swimming,
    requiring the actor's current ground support for each accepted move.

    Args:
        tmp_path: Isolated campaign database directory.
    """
    clock = Clock(2_000_000_000.0)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "island-machine.sqlite", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = checkpoint(game, "IslandMachine", 4533)
        snapshot = game.role("local", role)
        with game.world.transaction(write=True) as db:
            save_role_progression(db, dict(snapshot, level=59))

        with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
            career.finish(4584)
            career.transfer(UPPER_PORT)
            career.transfer(ISLAND)
            scene = career.scene()
            assert scene.require_ground_contact and not scene.allow_pole_swim
            position = tuple(career.role()[axis] for axis in "xyz")
            path = route_to(scene, position, game.missions[4585].npc.area, dry_only=False)
            wet_steps = sum(scene.ground.in_water(point) for point in path)
            assert wet_steps > 0
            print(json.dumps({"mission": 4585, "approach": len(path), "submerged_ground_steps": wet_steps}))
            for key in (4585, 4586):
                check_machine_action(career, key)
            check_observations(career)

            (route,) = (route for route in scene.feitian_routes if route.destination_scene == UPPER_PORT)
            career.walk(route.entrance, dry_only=False)
            career.acknowledge(career.request(CHANGE_SCENE_FEITIAN, (1, UPPER_PORT)), UPPER_PORT)
            career.transfer(CITY)
