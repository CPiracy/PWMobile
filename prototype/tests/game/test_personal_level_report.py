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
