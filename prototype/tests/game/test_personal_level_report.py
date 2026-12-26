"""Exercise native explicit level reports with ordinary saved progression and reconnects."""

from copy import deepcopy

import pytest
import test_global_game as fixture
from loopback_client import integer
from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result, scenes, state_updates

from pwm.db import missions as mission_store
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_OPERATE_NPC,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance

PARENT, LEVEL = 7491, 7492


def profiles():
    """Use an ordinary report parent and a single automatic contact-free milestone."""
    source, _ = scenes()
    return [
        dict(
            scene_class=source.class_id,
            mission_id=PARENT,
            npc={"data_id": 602, "position": list(source.spawn), "radius": 0.2},
            action={"complete_on_accept": True},
            auto_accept_next=LEVEL,
        ),
        dict(
            scene_class=source.class_id,
            mission_id=LEVEL,
            prerequisite_id=PARENT,
            npc=None,
            action={"reach_level": 2},
            personal_level_report=True,
            silver=11,
            can_abandon=False,
        ),
    ]


@pytest.mark.parametrize(
    "problem", [None, "no_parent", "npc", "report", "interaction", "abandon", "experience", "other_action"]
)
def test_personal_level_profile_requires_exact_automatic_contact_free_rule(problem):
    """Limit the new report mode to one earned automatic level milestone."""
    quests = deepcopy(profiles())
    parent, level = quests
    if problem == "no_parent":
        del parent["auto_accept_next"]
    elif problem == "npc":
        level["npc"] = parent["npc"]
    elif problem == "report":
        level["turn_in_npc"] = parent["npc"]
    elif problem == "interaction":
        level["turn_in_on_interaction"] = True
    elif problem == "abandon":
        level["can_abandon"] = True
    elif problem == "experience":
        level["experience"] = 1
    elif problem == "other_action":
        level["action"] = {"complete_on_accept": True}
    if problem:
        with pytest.raises(ValueError):
            parse_missions(quests)
        return
    mission = parse_missions(quests)[LEVEL]
    assert mission.personal_level_report and mission.reach_level == 2
    assert mission.turn_in_npc is None and mission.npc is None and not mission.complete_on_accept


def saved_stage(web, role):
    """Read the durable level objective independently of its connection."""
    with web.transaction() as database:
        return mission_store.mission_stage(database, role, LEVEL)


def silver(web, role):
    """Read the reward balance after each native packet barrier."""
    with web.transaction() as database:
        return wallet_balance(database, role, SILVER_COIN, 0)


def select_level_two(case, client, role, city):
    """Restore the character at its saved earned level before acknowledging the map."""
    case.take(client, 10003)
    client.send(11271, integer(1, role))
    case.take(client, 12354)
    case.read_scene(client, role, class_id=city, level=2)


def ascension_profiles(boundary):
    """Build two manual crossings and a personal report at the selected one.

    Args:
        boundary: Level at which the character must hold the full price.

    Returns:
        Mission and progression profiles for two separate ascensions.
    """
    quests = profiles()
    quests[1]["action"] = {"ready_for_ascension": boundary}
    for key in (7901, 7902):
        quests.append(dict(quests[0], mission_id=key, prerequisite_id=None))
        del quests[-1]["auto_accept_next"]
    rules = {
        "automatic": {
            "max_auto_level": 5,
            "server_level": 5,
            "ascension_gates": {"2": 7901, "4": 7902},
            "levels": {
                str(level): {"exp_required": 10, "stat_increases_by_profession": {"1": {}}} for level in range(1, 5)
            },
        }
    }
    return quests, rules


@pytest.mark.parametrize("boundary", [2, 4])
def test_ascension_readiness_does_not_spend_xp(tmp_path, boundary):
    """Require the current unpaid gate and the exact price from this profession.

    Args:
        tmp_path: Isolated directory for the character's database.
        boundary: Configured ascension being tested.
    """
    source, _ = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "ascension.db"
    quests, rules = ascension_profiles(boundary)
    with case.serve(source, quest=quests, progression=rules, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "Pathfinder", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        if boundary == 4:
            assert game.grant_experience("local", role, 20)
            assert game.change_mission("local", role, game.missions[7901], commit=False)
            assert game.change_mission("local", role, game.missions[7901], commit=True)
            assert game.advance_level("local", role)["level"] == 3
        assert game.grant_experience("local", role, 19)
        current = game.role("local", role)
        assert (current["level"], current["experience"]) == (boundary, 9)
        with web.transaction() as database:
            assert not game.ascension_ready(database, current, boundary)
        assert game.grant_experience("local", role, 1)
        current = game.role("local", role)
        with web.transaction() as database:
            assert game.ascension_ready(database, current, boundary)
            assert not game.ascension_ready(database, current, boundary + 1)
            assert not game.ascension_ready(database, dict(current, profession=99), boundary)
            assert not game.ascension_ready(database, dict(current, experience=None), boundary)
        assert game.role("local", role)["experience"] == 10
        gate = game.missions[game.ascension_gates[boundary]]
        assert game.change_mission("local", role, gate, commit=False)
        assert game.change_mission("local", role, gate, commit=True)
        current = game.role("local", role)
        with web.transaction() as database:
            assert not game.ascension_ready(database, current, boundary)
        assert game.advance_level("local", role)["level"] == boundary + 1
        assert game.role("local", role)["experience"] == 0


@pytest.mark.parametrize("boundary", [True, 0, 3])
def test_personal_ascension_report_requires_an_installed_gate(tmp_path, boundary):
    """Reject malformed or absent crossings when loading the world.

    Args:
        tmp_path: Isolated test directory.
        boundary: Invalid target level or a level without a manual crossing.
    """
    source, _ = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "missing-gate.db"
    quests, rules = ascension_profiles(boundary)
    with (
        pytest.raises(ValueError, match="ascension"),
        case.serve(source, quest=quests, progression=rules, starting_stats=fixture.LAB_STARTING_STATS),
    ):
        pytest.fail("The server accepted a report without a usable ascension gate")


def test_ascension_report_waits_for_the_owners_experience_across_restarts(tmp_path):
    """Keep the wait personal and require a native claim before advancing.

    Args:
        tmp_path: Isolated directory shared by both server instances.
    """
    source, _ = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "report.db"
    quests, progression = ascension_profiles(2)
    options = dict(quest=quests, progression=progression, starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(source, **options) as (web, game):
        other = game.create_role("second", "Another", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        assert game.grant_experience("second", other, 30)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "Seeker")
            case.read_scene(client, role, class_id=source.class_id)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, LEVEL, MISSION_ACCEPT_RESULT)[2] == 0
            assert request_result(client, MISSION_ACCEPT, PARENT, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PARENT, MISSION_COMMIT_RESULT)[2] == 1
            assert game.grant_experience("local", role, 19)
            packets_through_heartbeat(client)
            assert saved_stage(web, role) == mission_store.ACCEPTED
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT)[2] == 0
            assert silver(web, role) == 0
    with case.serve(source, **options) as (web, game):
        tomorrow = web.clock() + 86400
        web.clock = lambda: tomorrow
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select_level_two(case, client, role, source.class_id)
            acknowledge(client)
            assert saved_stage(web, role) == mission_store.ACCEPTED
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT)[2] == 0
            assert game.grant_experience("local", role, 1)
            packets_through_heartbeat(client)
            assert saved_stage(web, role) == mission_store.COMPLETED
            assert game.advance_level("local", role) is None
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT)[2] == 0
            assert saved_stage(web, role) == mission_store.TURNED_IN
            assert silver(web, role) == 11 and silver(web, other) == 0
            assert game.role("local", role)["experience"] == 10


def test_personal_level_requires_saved_level_and_explicit_owned_commit(tmp_path):
    """Refuse early or foreign rewards and grant once after actual progression and reconnection."""
    source, other = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "personal-level.db"
    progression = {
        "automatic": {
            "max_auto_level": 2,
            "server_level": 2,
            "levels": {"1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}}},
        }
    }
    options = dict(
        quest=profiles(), extra_scenes=(other,), progression=progression, starting_stats=fixture.LAB_STARTING_STATS
    )
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "LevelOwner")
            case.read_scene(client, role, class_id=source.class_id)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, LEVEL, MISSION_ACCEPT_RESULT) == {2: 0}
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
            assert request_result(client, MISSION_ACCEPT, PARENT, MISSION_ACCEPT_RESULT)[2] == 1
            client.send(MISSION_COMMIT, integer(1, PARENT))
            packets_through_heartbeat(client)
            assert saved_stage(web, role) == mission_store.ACCEPTED
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
            assert state_updates(client, integer(1, LEVEL) + integer(2, 0) + integer(3, mission_store.COMPLETED)) == []
            assert saved_stage(web, role) == mission_store.ACCEPTED and silver(web, role) == 0
            assert game.change_mission("local", role, game.missions[LEVEL], commit=True) is None
            assert game.grant_experience("local", role, 7)
            packets_through_heartbeat(client)
            assert game.role("local", role)["level"] == 2
            assert saved_stage(web, role) == mission_store.COMPLETED and silver(web, role) == 0
        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as client:
            case.take(client, 10003)
            foreign = case.create(client, "LevelWitness")
            case.read_scene(client, foreign, class_id=source.class_id)
            acknowledge(client)
            assert game.grant_experience("second", foreign, 7)
            packets_through_heartbeat(client)
            assert game.role("second", foreign)["level"] == 2
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
            assert saved_stage(web, foreign) is None and silver(web, role) == 0
        game.save_position("local", role, other.spawn, scene=other, ground_profile=other.ground_profile)
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select_level_two(case, client, role, other.class_id)
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
            acknowledge(client)
            assert saved_stage(web, role) == mission_store.COMPLETED and silver(web, role) == 0
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 1}
            assert saved_stage(web, role) == mission_store.TURNED_IN and silver(web, role) == 11
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select_level_two(case, client, role, other.class_id)
            acknowledge(client)
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
            assert saved_stage(web, role) == mission_store.TURNED_IN and silver(web, role) == 11


@pytest.mark.parametrize("old_stage", [None, mission_store.ACCEPTED, mission_store.TURNED_IN])
def test_inserted_ascension_wait_retains_prior_admission_only_for_old_visits(tmp_path, old_stage):
    """Recover the missing wait or preserve an existing admission without back pay.

    Args:
        tmp_path: Directory for the save shared by the old and new profiles.
        old_stage: Saved progress at the successor before the new report was installed.
    """
    source, _ = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "old-route.db"
    follow = LEVEL + 1
    quests, progression = ascension_profiles(2)
    parent, report, *gates = quests
    successor = dict(
        mission_id=follow,
        scene_class=source.class_id,
        npc=parent["npc"],
        turn_in_npc=parent["npc"],
        action={"speak": True},
        prerequisite_id=PARENT,
        silver=7,
    )
    old_parent = {key: value for key, value in parent.items() if key != "auto_accept_next"}
    options = dict(progression=progression, starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(source, quest=[old_parent, successor, *gates], **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "Veteran")
            case.read_scene(client, role, class_id=source.class_id)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, PARENT, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PARENT, MISSION_COMMIT_RESULT)[2] == 1
            assert game.grant_experience("local", role, 20)
            packets_through_heartbeat(client)
            if old_stage is not None:
                assert request_result(client, MISSION_ACCEPT, follow, MISSION_ACCEPT_RESULT)[2] == 1
            if old_stage == mission_store.TURNED_IN:
                client.send(MISSION_OPERATE_NPC, integer(1, follow) + integer(3, 3) + integer(4, 6002))
                packets_through_heartbeat(client)
                assert request_result(client, MISSION_COMMIT, follow, MISSION_COMMIT_RESULT)[2] == 1
                assert game.change_mission("local", role, game.missions[7901], commit=False)
                assert game.change_mission("local", role, game.missions[7901], commit=True)
                assert game.advance_level("local", role)["level"] == 3
    report["excluded_missions"] = [follow]
    successor.update(prerequisite_id=LEVEL, legacy_predecessor_id=PARENT)
    with case.serve(source, quest=[parent, report, successor, *gates], **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            level = 3 if old_stage == mission_store.TURNED_IN else 2
            case.read_scene(client, role, class_id=source.class_id, level=level)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, follow, MISSION_ACCEPT_RESULT)[2] == 0
            if old_stage is None:
                assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT)[2] == 1
                assert request_result(client, MISSION_ACCEPT, follow, MISSION_ACCEPT_RESULT)[2] == 1
            else:
                assert saved_stage(web, role) is None
                assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT)[2] == 0
            if old_stage != mission_store.TURNED_IN:
                client.send(MISSION_OPERATE_NPC, integer(1, follow) + integer(3, 3) + integer(4, 6002))
                packets_through_heartbeat(client)
                assert request_result(client, MISSION_COMMIT, follow, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, follow, MISSION_COMMIT_RESULT)[2] == 0
            assert silver(web, role) == (18 if old_stage is None else 7)
