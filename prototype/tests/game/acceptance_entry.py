"""Accept clean local account registration and native role entry on the selected profile."""

import json
from struct import pack, unpack

import pytest
import test_tcp_instance_signal as tcp
from acceptance_profile import game_ticket, load_profile, serve_profile
from acceptance_starts import acceptance_connection
from api.test_client_api import client_requests, ticket
from api.test_client_api import tls as tls
from loopback_client import position, text
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import request
from test_read_message_quest import packets_through_heartbeat

from pwm.api.local_world import LocalWorldServer

CASE = tcp.TcpInstanceSignalTest()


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


def start_cases(profile):
    """Match all profession and sex pairs to a real start or the one forbidden model.

    Args:
        profile: Resolved world with profession bindings and an allowed-model set.

    Returns:
        Each creation request and the corresponding scene, or None for a refusal.
    """
    _, _, primary, options = profile
    starts = {job: scene for scene in (primary, *options["extra_scenes"]) for job in scene.start_professions}
    assert set(starts) == set(range(15))
    assert len({scene.class_id for scene in starts.values()}) == 4
    models = {(profession, sex) for profession in starts for sex in (0, 1)}
    allowed = options["creation_models"]
    assert models - allowed == {(4, 1)}
    return {pair: starts[pair[0]] if pair in allowed else None for pair in sorted(models)}


def create_and_move(game, permit, account, pair, scene):
    """Create a new character, confirm its intro and save the first move.

    Args:
        game: Active TCP listener.
        permit: Single-use game ticket.
        account: Owner of the empty roster.
        pair: Profession and sex requested by the client.
        scene: Expected start, or None to check a rejected model.

    Returns:
        Saved role, name, model and coordinates, or None after refusal.
    """
    profession, sex = pair
    with acceptance_connection(CASE, game, permit) as client:
        assert CASE.take(client, 10003) == {1: 0, 38: 1}
        name = f"Entry{chr(65 + profession)}{chr(65 + sex)}"
        if scene is None:
            client.send(10004, text(1, name) + integer(2, sex) + integer(3, profession))
            assert CASE.take(client, 10005)[1] == 1
            return None
        role = CASE.create(client, name, profession=profession, sex=sex)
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
        return role, name, model, step


def reenter(game, permit, account, scene, saved):
    """Verify ownership, model and first movement after restart.

    Args:
        game: Restarted TCP listener.
        permit: New ticket issued for the same owner.
        account: Expected character owner.
        scene: Previously assigned scene.
        saved: Identity, model and position observed before restart.
    """
    role, name, model, step = saved
    with acceptance_connection(CASE, game, permit) as client:
        roster = CASE.take(client, 10003)
        assert (roster[6], roster[7]) == (role, name.encode())
        client.send(11271, integer(1, role))
        assert CASE.wait_fields(client, 12354) == {1: 0, 2: role}
        assigned(client, scene, model, step)
        client.send(10276, integer(1, 1))
        assert 11306 in dict(packets_through_heartbeat(client))
        state = game.role(account, role)
        assert (state["scene_class"], state["scene_instance"], tuple(state[axis] for axis in "xyz")) == (
            scene.class_id,
            scene.instance,
            step,
        )
        print(json.dumps({"entry_model": model, "account": account, "scene": scene.class_id, "position": step}))


def test_clean_registered_accounts_create_and_reenter_each_supported_model(tmp_path):
    """Check registration, first step and a new session across four start cities.

    Args:
        tmp_path: Disposable directory for the profile's persistent world database.
    """
    profile = load_profile()
    profile[1].allow_registration = True
    database = tmp_path / "entry.sqlite3"
    saved = []
    with serve_profile(profile, database, None) as (web, game):
        for pair, scene in start_cases(profile).items():
            profession, sex = pair
            credentials = {"account_id": f"entry-{profession}-{sex}", "password": "synthetic-entry-check-password"}
            account = credentials["account_id"]
            assert request(web.server_port, "POST", "/accounts", body=credentials) == (201, {"account_id": account})
            if (profession, sex) == (0, 0):
                bad = credentials | {"password": "incorrect-entry-check-password"}
                assert request(web.server_port, "POST", "/session", body=bad)[0] == 401
            previous, permit = game_ticket(web, credentials)
            assert request(web.server_port, "GET", "/characters", previous) == (200, {"characters": []})
            result = create_and_move(game, permit, account, pair, scene)
            if result is None:
                assert request(web.server_port, "GET", "/characters", previous) == (200, {"characters": []})
            else:
                saved.append((credentials, previous, scene, result))

    profile[1].allow_registration = False
    with serve_profile(profile, database, None) as (web, game):
        for credentials, previous, scene, result in saved:
            role, name, _, _ = result
            assert request(web.server_port, "GET", "/characters", previous)[0] == 401
            current, permit = game_ticket(web, credentials)
            assert request(web.server_port, "GET", "/characters", current) == (
                200,
                {"characters": [{"id": role, "name": name}]},
            )
            reenter(game, permit, credentials["account_id"], scene, result)
    assert len(saved) == 29


def test_remembered_client_accounts_create_and_reenter_each_supported_model(tmp_path, tls):
    """Check all allowed starts across an HTTPS device renewal and full restart.

    Enrol the empty accounts before enabling the restricted listener. The client
    API has no registration endpoint and the only character list is sent over TCP.

    Args:
        tmp_path: Isolated world database directory.
        tls: Ephemeral loopback certificate and matching client trust context.
    """
    profile = load_profile()
    database = tmp_path / "device.sqlite3"
    cases = start_cases(profile)
    owners = {(job, sex): f"device-{job}-{sex}" for job, sex in cases}
    password = "synthetic-entry-check-password"
    with LocalWorldServer(database, port=0, allow_registration=True) as web:
        for owner in owners.values():
            assert web.create_account(owner, password)

    saved = []
    with serve_profile(profile, database, None, client_tls=tls[0]) as (web, game):
        call = client_requests(web.server_port, tls[1])
        call("GET", "/bootstrap", 404)
        call("POST", "/accounts", 404, {})
        for pair, scene in cases.items():
            owner = owners[pair]
            data = {"account_id": owner, "password": password, "remember": True}
            session = call("POST", "/session", 201, data)
            result = create_and_move(game, ticket(call, session), owner, pair, scene)
            if result is None:
                with acceptance_connection(CASE, game, ticket(call, session)) as client:
                    assert CASE.take(client, 10003) == {1: 0, 38: 1}
                call("DELETE", "/session", 204, token=session["access_token"])
            else:
                saved.append((owner, session, scene, result))

    assert len(saved) == 29
    with serve_profile(profile, database, None, client_tls=tls[0]) as (web, game):
        call = client_requests(web.server_port, tls[1])
        for owner, previous, scene, result in saved:
            renewal = {"refresh_token": previous["refresh_token"]}
            current = call("POST", "/session/refresh", 200, renewal)
            assert current["refresh_token"] != previous["refresh_token"]
            call("POST", "/session/ticket", 401, token=previous["access_token"])
            reenter(game, ticket(call, current), owner, scene, result)
            call("DELETE", "/session", 204, token=current["access_token"])
            call("POST", "/session/refresh", 401, {"refresh_token": current["refresh_token"]})
