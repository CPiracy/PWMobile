"""Accept clean local account registration and native role entry on the selected profile."""

import json
from struct import pack, unpack

import pytest
import test_tcp_instance_signal as tcp
from acceptance_profile import load_profile, serve_profile
from acceptance_starts import acceptance_connection
from loopback_client import position, text
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import request
from test_read_message_quest import packets_through_heartbeat

CASE = tcp.TcpInstanceSignalTest()


def ticket(web, credentials):
    """Issue a one-use game ticket from a registered account's new session.

    Args:
        web: Test world with the local account API.
        credentials: Test account name and password.

    Returns:
        The API session token and the game ticket for the next socket.
    """
    status, session = request(web.server_port, "POST", "/session", body=credentials)
    assert status == 201
    status, entry = request(web.server_port, "POST", "/game/tickets", session["token"], {})
    assert status == 201
    return session["token"], entry["ticket"]


def assigned(client, scene, model, expected):
    """Verify the native assignment and model fields before acknowledging the map.

    Args:
        client: Connected TCP client waiting for the selected character.
        scene: Expected start scene and instance for this model.
        model: Client data ID for the character's profession and sex.
        expected: Expected starting or already persisted coordinates.
    """
    assignment = CASE.wait_fields(client, 10954)
    assert (assignment[1], assignment[2]) == (scene.class_id, scene.instance)
    assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == pytest.approx(expected, abs=0.005)
    player = CASE.wait_fields(client, 12507)
    assert dict(scalar_fields(player[1]))[2] == model


def first_step(scene, start):
    """Choose one real grounded movement step beside the assigned spawn.

    Args:
        scene: Registered scene with its checked surface.
        start: Authoritative spawn coordinates before movement.

    Returns:
        A different XYZ point valid after wire precision is applied.
    """
    x, y, z = start
    for dx, dz in ((0.25, 0), (0, 0.25), (-0.25, 0), (0, -0.25)):
        heights = scene.ground.surfaces_at(x + dx, z + dz)
        if heights:
            height = min(heights, key=lambda value: abs(value - y))
            point = unpack("<3f", pack("<3f", x + dx, height, z + dz))
            if scene.accepts_move(start, point):
                return point
    pytest.fail(f"Scene {scene.class_id} has no checked step beside {start}")


def test_clean_registered_accounts_create_and_reenter_each_supported_model(tmp_path):
    """Check registration, first step and a new session across four start cities.

    Args:
        tmp_path: Disposable directory for the profile's persistent world database.
    """
    profile = load_profile()
    _, args, primary, options = profile
    args.allow_registration = True
    starts = {job: scene for scene in (primary, *options["extra_scenes"]) for job in scene.start_professions}
    assert set(starts) == set(range(15))
    assert len({scene.class_id for scene in starts.values()}) == 4
    models = {(profession, sex) for profession in starts for sex in (0, 1)}
    allowed = options["creation_models"]
    assert models - allowed == {(4, 1)}
    database = tmp_path / "entry.sqlite3"
    saved = []

    with serve_profile(profile, database, None) as (web, game):
        for profession, sex in sorted(models):
            credentials = {"account_id": f"entry-{profession}-{sex}", "password": "synthetic-entry-check-password"}
            account = credentials["account_id"]
            assert request(web.server_port, "POST", "/accounts", body=credentials) == (201, {"account_id": account})
            if (profession, sex) == (0, 0):
                bad = credentials | {"password": "incorrect-entry-check-password"}
                assert request(web.server_port, "POST", "/session", body=bad)[0] == 401
            previous, permit = ticket(web, credentials)
            assert request(web.server_port, "GET", "/characters", previous) == (200, {"characters": []})
            with acceptance_connection(CASE, game, permit) as client:
                assert CASE.take(client, 10003) == {1: 0, 38: 1}
                name = f"Entry{chr(65 + profession)}{chr(65 + sex)}"
                if (profession, sex) not in allowed:
                    client.send(10004, text(1, name) + integer(2, sex) + integer(3, profession))
                    assert CASE.take(client, 10005)[1] == 1
                    assert request(web.server_port, "GET", "/characters", previous) == (200, {"characters": []})
                    continue
                role = CASE.create(client, name, profession=profession, sex=sex)
                scene = starts[profession]
                model = scene.player_data_ids[f"{profession}:{sex}"]
                assigned(client, scene, model, scene.spawn)
                assert CASE.wait_fields(client, 11370)[1] == scene.intro_cutscene
                client.send(10276, integer(1, 1))
                client.send(11841, integer(1, scene.intro_cutscene))
                assert 11306 in dict(packets_through_heartbeat(client))
                start = tuple(game.role(account, role)[axis] for axis in "xyz")
                step = first_step(scene, start)
                client.send(13032, position(step))
                assert 10049 not in dict(packets_through_heartbeat(client))
                state = game.role(account, role)
                assert tuple(state[axis] for axis in "xyz") == step
                saved.append((credentials, previous, role, name, scene, model, step))

    args.allow_registration = False
    with serve_profile(profile, database, None) as (web, game):
        for credentials, previous, role, name, scene, model, step in saved:
            assert request(web.server_port, "GET", "/characters", previous)[0] == 401
            current, permit = ticket(web, credentials)
            assert request(web.server_port, "GET", "/characters", current) == (
                200,
                {"characters": [{"id": role, "name": name}]},
            )
            with acceptance_connection(CASE, game, permit) as client:
                roster = CASE.take(client, 10003)
                assert (roster[6], roster[7]) == (role, name.encode())
                client.send(11271, integer(1, role))
                assert CASE.wait_fields(client, 12354) == {1: 0, 2: role}
                assigned(client, scene, model, step)
                client.send(10276, integer(1, 1))
                assert 11306 in dict(packets_through_heartbeat(client))
                account = credentials["account_id"]
                state = game.role(account, role)
                assert (state["scene_class"], state["scene_instance"], tuple(state[axis] for axis in "xyz")) == (
                    scene.class_id,
                    scene.instance,
                    step,
                )
                print(json.dumps({"entry_model": model, "account": account, "scene": scene.class_id, "position": step}))
    assert len(saved) == 29
