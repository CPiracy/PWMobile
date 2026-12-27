"""Check credit and automatic awards across successive spawns in the same camp."""

from dataclasses import replace
from functools import partial
from unittest.mock import patch

import pytest
import test_global_game as fixture
from acceptance_late_progression import fields
from loopback_client import integer, pending_packets
from test_mission_pickups import CITY, POINTS, PRIOR, flat_scene, profiles
from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result, rewards

from pwm.db import missions
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import CREATE_NPC, GlobalGameServer, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    parse_missions,
)
from pwm.protocol.catalog import command_type

MODEL, ACTOR, HUNT, SKILL = 8256, 77242, 7432, 42001


def encounter(automatic):
    """Use a single respawning enemy for an automatically paid objective.

    Args:
        automatic: Whether the dialogue immediately issues the assignment.

    Returns:
        The entry dialogue, field assignment and shared battle settings.
    """
    prior = profiles(False)[0]
    if automatic:
        prior["auto_accept_next"] = HUNT
    hunt = {
        "mission_id": HUNT,
        "prerequisite_id": PRIOR,
        "scene_class": CITY,
        "npc": prior["npc"],
        "action": {"loot": {"npc_data_id": MODEL, "count": 2, "per_defeat": 1, "auto_report": True}},
        "silver": 11,
    }
    combat = {
        "attacks": [{"profession": 1, "skill_id": SKILL, "min_level": 1, "damage": 5, "radius": 4.0, "cooldown_ms": 1}],
        "targets": [{"scene_class": CITY, "server_id": ACTOR, "hp": 5, "shared_respawn_ms": 12000}],
    }
    return prior, hunt, combat


@pytest.mark.parametrize("automatic", [False, True])
def test_shared_hunt_only_counts_live_defeats_after_admission(tmp_path, automatic):
    """Keep real credit across respawns and pay only on the threshold kill.

    Args:
        tmp_path: Isolated campaign database.
        automatic: Whether the dialogue starts the hunt immediately.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "field.sqlite3"
    base = flat_scene()
    scene = replace(base, npcs=(*base.npcs, SceneNpc(ACTOR, MODEL, POINTS[0], 1, 2)))
    prior, hunt, combat = encounter(automatic)
    with (
        patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
        case.serve(
            scene,
            quest=[prior, hunt],
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, 10003)
        role = case.create(client, "FieldHunter")
        case.read_scene(client, role, class_id=CITY)
        acknowledge(client)
        origin = web.clock()
        web.clock = lambda: origin + clock.return_value / 1_000_000_000

        def attack(seconds):
            """Advance the combat clock and hit the last published identity.

            Args:
                seconds: Elapsed simulated time since the preceding request.

            Returns:
                Automatic turn-in acknowledgements.
            """
            clock.return_value += seconds * 1_000_000_000
            game.service_actions()
            (target,) = game.shared_target_snapshot(scene)
            if seconds >= 12:
                assert target[2].hp == 5
                for opcode, payload in pending_packets(client, "shared enemy respawn"):
                    if opcode == CREATE_NPC:
                        actor = command_type(opcode).FromString(payload).f1
                        if actor.f1 == target[1]:
                            assert (actor.f2, actor.f12) == (MODEL, target[2].hp)
                            break
            client.send(USE_SKILL, integer(1, SKILL) + integer(2, target[1]))
            return fields(packets_through_heartbeat(client), MISSION_COMMIT_RESULT)

        assert request_result(client, MISSION_ACCEPT, HUNT, MISSION_ACCEPT_RESULT)[2] == 0
        assert not attack(1)
        assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
        if not automatic:
            assert request_result(client, MISSION_ACCEPT, HUNT, MISSION_ACCEPT_RESULT)[2] == 1
        start = rewards(web, game, role)
        assert not attack(13)
        assert not attack(1)
        with web.transaction() as db:
            assert (HUNT, missions.ACCEPTED, 1) in list(missions.snapshot(db, role))
        assert request_result(client, MISSION_COMMIT, HUNT, MISSION_COMMIT_RESULT)[2] == 0
        assert attack(13) == [{1: HUNT, 2: 1}]
        assert not attack(13)
        assert request_result(client, MISSION_ACCEPT, HUNT, MISSION_ACCEPT_RESULT)[2] == 0
        assert rewards(web, game, role) == (start[0], start[1] + 11)


def test_private_actor_does_not_replace_missing_respawns(tmp_path):
    """Reject the same enemy model when the only spawn cannot come back.

    Args:
        tmp_path: Temporary campaign directory.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "finite.sqlite3"
    base = flat_scene()
    scene = replace(base, npcs=(*base.npcs, SceneNpc(ACTOR, MODEL, POINTS[0], 1, 2)))
    prior, hunt, combat = encounter(True)
    del combat["targets"][0]["shared_respawn_ms"]
    with (
        pytest.raises(ValueError, match="respawning enemy"),
        case.serve(scene, quest=[prior, hunt], combat=combat, starting_stats=fixture.LAB_STARTING_STATS),
    ):
        pytest.fail("A finite roster cannot meet the shared objective")


@pytest.mark.parametrize("mutation", ["daily", "rate", "destination", "parent", "additional", "explicit_report"])
def test_shared_auto_report_rejects_ambiguous_routes(mutation):
    """Restrict one-shot shared kill reports to a single public target family.

    Args:
        mutation: Incompatible setting added to a validated field profile.
    """
    prior, hunt, _ = encounter(False)
    loot = hunt["action"]["loot"]
    if mutation == "daily":
        hunt["repeat_daily"] = True
    elif mutation == "rate":
        loot["per_defeat"] = 2
    elif mutation == "destination":
        hunt["enter_scene_on_turn_in"] = 14
    elif mutation == "parent":
        hunt["prerequisite_id"] = None
    elif mutation == "explicit_report":
        hunt["turn_in_npc"] = hunt["npc"]
    else:
        loot["additional_npc_data_ids"] = [MODEL + 1]
    with pytest.raises(ValueError):
        parse_missions([prior, hunt])
