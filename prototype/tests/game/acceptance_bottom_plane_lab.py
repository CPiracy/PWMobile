"""Verify the prepared Bottom Plane roles through the normal TCP dispatcher."""

import os
import struct
from contextlib import contextmanager
from pathlib import Path

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from bottom_plane import recorded_walk
from prepare_bottom_plane_lab import prepare_lab
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import request

from pwm.db import missions
from pwm.game.global_game import CREATE_NPC, LEAVE_COPY_SCENE
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_LIST,
    MISSION_SPECIAL_OPERATE,
    WAIT_ENTER_COPY_SCENE,
    MissionSyncList,
)

ACCOUNT = "bottom-plane-test"
PASSWORD = "bottom-plane-test-password"
ORIGIN = (193.39, 499.66, 212.15)


def assignment(case, client, role, candidate):
    """Verify the scene and actor before acknowledging the assignment.

    Args:
        case: Test fixture reading the assignment and creation packets.
        client: Connected player's game socket.
        role: Character selected by the owner.
        candidate: Expected scene class.

    Returns:
        The assigned instance and three coordinates decoded from the wire.
    """
    fields = case.reply(client, 10954)
    assert (fields[1], fields[5]) == (candidate, role)
    actor = dict(scalar_fields(case.reply(client, 12507)[1]))
    assert (actor[1], actor[2], actor[11]) == (role, 2, 238)
    client.send(10276, integer(1, 1))
    point = tuple(struct.unpack("<f", fields[tag])[0] for tag in (6, 7, 8))
    return fields[2], point


@contextmanager
def select(case, web, game, role):
    """Authenticate the prepared test account and select the requested role.

    Args:
        case: Test fixture issuing the client packets.
        web: Account server sharing the prepared database.
        game: Game listener receiving the ticket.
        role: Prepared character to select.

    Yields:
        The approved game connection before the first scene assignment.
    """
    port = web.server_port
    status, session = request(port, "POST", "/session", body={"account_id": ACCOUNT, "password": PASSWORD})
    assert status == 201
    status, ticket = request(port, "POST", "/game/tickets", session["token"], {})
    assert status == 201
    with case.connect(game, ticket["ticket"]) as client:
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        case.reply(client, 12354)
        yield client


def test_prepared_bottom_plane_roles_admit_only_their_quests_and_restore(tmp_path, monkeypatch):
    """Use one profile and database for the manual and preaccepted entry cases.

    Args:
        tmp_path: Private directory for the two-role world.
        monkeypatch: Selects the isolated profile for this test only.
    """
    terrain = Path(os.environ["PWM_BOTTOM_PLANE_TERRAIN"])
    trace = Path(os.environ["PWM_BOTTOM_PLANE_TRACE"])
    mask = tmp_path / "test-mask.bin"
    mask.write_bytes(fixture.SERVER_MASK)
    directory = tmp_path / "bottom-plane"
    config = prepare_lab(directory, terrain, trace, mask, ACCOUNT, PASSWORD)
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", str(config))
    profile = load_profile()
    database = directory / "bottom-plane.sqlite3"
    branches = ((1, "PlaneSafe", 4169, 450), (2, "PlaneUpper", 4171, 451))
    expected = {450: (88.89, 306.08, 109.71), 451: (162.28, 171.82, 275.04)}
    case = walk_fixture.ArrivalWalkTest()
    saved = {}
    with serve_profile(profile, database, fixture.ACCOUNTS) as (web, game):
        assert [(role["id"], role["name"], role["level"]) for role in game.roles(ACCOUNT)] == [
            (role, name, 238) for role, name, _, _ in branches
        ]
        assert {npc.data_id for npc in game.scenes[4].npcs} == {9030}
        for role, _, quest, destination in branches:
            with select(case, web, game, role) as client:
                instance, point = assignment(case, client, role, 4)
                assert instance == 1 and point == pytest.approx(ORIGIN)
                actor = dict(scalar_fields(case.reply(client, CREATE_NPC)[1]))
                assert (actor[1], actor[2]) == (9030, 9030)
                listed = next(
                    body
                    for opcode, body in walk_fixture.pending_packets(client, MISSION_LIST)
                    if opcode == MISSION_LIST
                )
                if quest == 4171:
                    [entry] = MissionSyncList.FromString(listed).missions
                    case.assert_mission_entry(entry.SerializeToString(), 4171, WAIT_ENTER_COPY_SCENE)
                other = 4171 if quest == 4169 else 4169
                client.send(MISSION_SPECIAL_OPERATE, integer(1, other))
                case.barrier(client)
                assert game.role(ACCOUNT, role)["scene_class"] == 4
                client.send(MISSION_ACCEPT, integer(1, other))
                assert case.reply(client, 10482)[2] == 0
                if quest == 4169:
                    client.send(MISSION_SPECIAL_OPERATE, integer(1, quest))
                    case.barrier(client)
                    assert game.role(ACCOUNT, role)["scene_class"] == 4
                    client.send(MISSION_ACCEPT, integer(1, quest))
                    result = case.reply(client, 10482)
                    assert result[2] == 1
                    case.assert_mission_entry(result[1], 4169, WAIT_ENTER_COPY_SCENE)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, quest))
                instance, start = assignment(case, client, role, destination)
                assert start == pytest.approx(expected[destination])
                _, steps = recorded_walk(trace, destination)
                client.send(13032, fixture.position(steps[0]))
                case.barrier(client)
                state = game.role(ACCOUNT, role)
                moved = tuple(state[axis] for axis in "xyz")
                assert moved == pytest.approx(steps[0]) and moved != start
                saved[role] = instance, moved

    with serve_profile(profile, database, fixture.ACCOUNTS) as (web, game):
        for role, _, quest, destination in branches:
            with select(case, web, game, role) as client:
                restored = assignment(case, client, role, destination)
                assert restored[0] == saved[role][0] and restored[1] == pytest.approx(saved[role][1])
                client.send(LEAVE_COPY_SCENE)
                instance, point = assignment(case, client, role, 4)
                assert instance == 1 and point == pytest.approx(ORIGIN)
                case.barrier(client)
                with web.transaction() as connection:
                    assert missions.mission_stage(connection, role, quest) == missions.ACCEPTED
                client.send(MISSION_SPECIAL_OPERATE, integer(1, quest))
                instance, point = assignment(case, client, role, destination)
                assert instance == saved[role][0] and point == pytest.approx(expected[destination])
                case.barrier(client)
