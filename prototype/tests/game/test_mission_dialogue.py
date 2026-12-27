"""Check dialogue completion at a stationary, reachable contact."""

from dataclasses import replace

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer, pending_packets
from test_acceptance_reach_navigation import flat_scene

from pwm.db import missions as mission_store
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MISSION_STATE, parse_missions
from pwm.game.navigation import wire_height


def contact_profile(point, *, radius=0.5):
    """Describe an objective delivered to the same contact that offered it.

    Args:
        point: Grounded NPC coordinates.
        radius: Maximum distance for reaching the objective.

    Returns:
        Mission configuration for a one-time experience award.
    """
    return {
        "scene_class": 11,
        "mission_id": 731,
        "npc": {"data_id": 42, "position": list(point), "radius": 2.0},
        "action": {"position": list(point), "radius": radius, "allow_npc_talk": True},
        "experience": 7,
    }


def dialogue_updates(client, *requests):
    """Collect mission updates issued before a heartbeat.

    Args:
        client: Connected character in the test world.
        *requests: NPC commands for one interaction.

    Returns:
        Mission progress payloads in the order sent.
    """
    for request in requests:
        client.send(10254, request)
    client.send(1)
    updates = []
    for opcode, payload in pending_packets(client, "dialogue"):
        if opcode == 2:
            break
        if opcode == MISSION_STATE:
            updates.append(payload)
    return updates


@pytest.mark.parametrize("route", ["stationary", "float32"])
def test_dialogue_completes_once_before_and_after_reconnection(tmp_path, route):
    """Check stationary contact, independent turn-in and durable progress.

    Args:
        tmp_path: Isolated database reused after reconnecting.
        route: Stored decimal or transmitted single-precision actor coordinates.
    """
    check_contact(tmp_path, route)


@pytest.mark.parametrize("route", ["outside", "blocked", "disabled", "adjacent"])
def test_contact_requires_eligible_route(tmp_path, route):
    """Refuse contact where walking or dialogue is unavailable.

    Args:
        tmp_path: Isolated database for one route.
        route: Rejected route to exercise.
    """
    check_contact(tmp_path, route)


def check_contact(tmp_path, route):
    """Complete an eligible stationary contact once without granting its reward.

    Args:
        tmp_path: Isolated database reused after reconnecting.
        route: Contact near the character, too far away, behind a gap, or disabled.
    """
    scene = flat_scene(4, gap=route == "blocked")
    target = (1.25, 2.5, 0.25) if route in ("outside", "blocked") else (0.65, 2.5, 0.25)
    same = route in ("stationary", "float32")
    point = tuple(map(wire_height, target)) if route == "float32" else target
    if route == "adjacent":
        point = (wire_height(target[0] + 0.00001), *target[1:])
    scene = replace(scene, npcs=(SceneNpc(123, 42, point, 1, 0), SceneNpc(124, 99, target, 1, 0)))
    quest = contact_profile(target, radius=1.5 if route == "blocked" else 0.5)
    if route == "disabled":
        del quest["action"]["allow_npc_talk"]
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "talk.db"
    message = integer(1, 731) + integer(3, 3) + integer(4, 123)
    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "WalkReview", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        mission = game.missions[731]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == scene.spawn
            assert not dialogue_updates(client, message)
            client.send(10276, integer(1, 1))
            assert not dialogue_updates(client, message)
            with web.transaction(write=True) as db:
                assert mission.accept(db, role)
            before = game.role("local", role)["experience"]
            assert not dialogue_updates(
                client,
                integer(1, 731) + integer(3, 1) + integer(4, 123),
                integer(1, 731) + integer(3, 3) + integer(4, 124),
                integer(1, 731) + integer(3, 3) + integer(4, 125),
                integer(1, 732) + integer(3, 3) + integer(4, 123),
                integer(1, 731) + integer(3, 3),
                message + integer(4, 123),
                message + integer(2, 1),
            )
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 731) == mission_store.ACCEPTED
            updates = dialogue_updates(client, message, message)
            expected = integer(1, 731) + integer(2, 0) + integer(3, 2)
            assert updates == ([expected] if same else [])
            assert game.role("local", role)["experience"] == before
            with web.transaction() as db:
                stage = mission_store.COMPLETED if same else mission_store.ACCEPTED
                assert mission_store.mission_stage(db, role, 731) == stage
        if not same:
            return
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == scene.spawn
            client.send(10276, integer(1, 1))
            assert not dialogue_updates(client, message)
            for code in (1, 0):
                client.send(12895, integer(1, 731))
                assert wait_for(client, 12550) == {1: 731, 2: code}
            assert game.role("local", role)["experience"] == before + 7


@pytest.mark.parametrize("problem", ["missing", "inconsistent", "interaction", "bad_flag", "different_actor"])
def test_dialogue_requires_one_matching_contact(problem):
    """Reject conflicting policies and mismatched contacts before startup.

    Args:
        problem: Invalid profile variation.
    """
    quest = contact_profile((0.65, 2.5, 0.25))
    if problem == "missing":
        quest["turn_in_npc"] = quest["npc"]
        quest["npc"] = None
    elif problem == "inconsistent":
        quest["action"]["position"] = [1.25, 2.5, 0.25]
    elif problem == "interaction":
        quest["action"]["requires_interaction"] = True
    elif problem == "bad_flag":
        quest["action"]["allow_npc_talk"] = 1
    else:
        quest["turn_in_npc"] = {**quest["npc"], "data_id": 43}
    with pytest.raises(ValueError, match="dialogue"):
        parse_missions(quest)
