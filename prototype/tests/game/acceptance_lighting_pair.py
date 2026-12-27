"""Prepare and exercise the local lighting comparison positions."""

import argparse
import os
import struct
from contextlib import contextmanager
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

import pytest
import test_global_game as fixture
import tomlkit
from acceptance_profile import load_profile, serve_profile
from loopback_client import pending_packets, position
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import request

from pwm.api.local_world import LocalWorldServer, password_credentials
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db import roles
from pwm.game.global_abyssal import ENTER, SYNC
from pwm.game.global_game import DEFAULT_VISUAL_MARKERS, GlobalGameServer
from pwm.game.global_inventory import add_items, load_bag

DATABASE = "lighting-pair.sqlite3"
LEVEL = 179
CITY = 6
COURT = 3505
KEY = 2111
LOCATIONS = {
    "LightRoof": (698, (172.19, 300.74, 217.77)),
    "LightCourt": (COURT, (72.36, 300.01, 87.99)),
    "LightExplore": (CITY, (156.49, 300.01, 205.0)),
}
COURT_ENTRANCE = (72.01, 300.01, 64.98)
CONTROL_STEPS = {698: (172.54, 300.77, 217.83), COURT: (72.36, 300.01, 88.24)}


def lab_settings(terrain, mask):
    """Define two archived geometries and one local Explore origin.

    Args:
        terrain: Local directory of ASTC POLE resources.
        mask: Local input for the standard game listener.

    Returns:
        The standalone world configuration.
    """
    scenes = []
    for code, spawn, poles in (
        (CITY, LOCATIONS["LightExplore"][1], "Zc_Zulongcheng"),
        (698, (119.2, 300.01, 164.88), "fb_huanggujindi"),
        (COURT, COURT_ENTRANCE, "fb_hongmengjing"),
    ):
        scenes.append(
            {
                "class_id": code,
                "instance": 1,
                "spawn": list(spawn),
                "ground_poles": str((terrain / f"{poles}.poles").resolve(strict=True)),
                "require_ground_contact": True,
                "player_data_ids": {"4:0": 2},
            }
        )
    city, roof, courtyard = scenes
    roof["exit_to"] = courtyard["exit_to"] = CITY
    courtyard.update(abyssal_start=True, abyssal_ticket_item=KEY, copy_deadline=int(time()) + 86_400)
    return {
        "server": {"database": DATABASE, "allow_registration": False},
        "scenario": {
            "inputs": {"send_mask_file": str(mask.resolve(strict=True))},
            "profiles": {
                "scene": city,
                "extra_scene": [roof, courtyard],
                "bag": {"slots": 16, "items": {str(KEY): {"max_stack": 10, "bound": True}}},
                "starting_stats": {
                    "4:0": {"max_hp": 49, "max_mp": 61, "strength": 7, "dexterity": 9, "vitality": 8, "magic": 6}
                },
            },
        },
    }


def seed_world(config, account, password):
    """Save the observer roles and the separate local Explore control.

    Args:
        config: Fresh standalone world configuration.
        account: Disposable owner of the prepared roles.
        password: Operator-supplied password for the account.

    Raises:
        ValueError: A role cannot be placed on the specified ground profile.
    """
    database = config.parent / DATABASE
    files = ConfigFiles.load([config])
    _, launch = parse_options(
        [],
        database=database,
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    primary, options = game_options(launch)
    with LocalWorldServer(database, port=0, settings=files.model, allow_registration=True) as world:
        if not world.create_account(account, password):
            raise ValueError("Could not register the isolated lighting account")
        with GlobalGameServer(world, 0, primary, **options) as game:
            fields = {2: 0, 3: 4, **dict(zip((4, 5, 6), DEFAULT_VISUAL_MARKERS, strict=True))}
            for name, (scene_class, point) in LOCATIONS.items():
                destination = game.scenes[scene_class]
                if not destination.accepts_entry_position(point, destination.ground_profile):
                    raise ValueError(f"Control point has no valid entry surface: {scene_class} {point}")
                role = game.create_role(account, name, fields, [42, 131])["id"]
                with world.transaction(write=True) as connection:
                    if not roles.update_role_position(
                        connection, account, role, point, destination, destination.ground_profile
                    ):
                        raise ValueError(f"Could not save the position for {name}")
                    roles.save_stats(connection, role, level=LEVEL)
                    if scene_class == CITY and add_items(connection, role, game.bag, KEY, 1) is None:
                        raise ValueError("Could not prepare the Explore control key")


def prepare_lab(directory, terrain, mask, account, password):
    """Prepare a world and account in a new directory without starting listeners.

    Args:
        directory: New directory outside publicly served resources.
        terrain: Local directory of ASTC POLE resources.
        mask: Local input for the standard game listener.
        account: Disposable owner of the prepared roles.
        password: Operator-supplied password for the account.

    Returns:
        Path to the generated PWM configuration.

    Raises:
        OSError: An input is unusable or the destination already exists.
        ValueError: Credentials or configured control points are invalid.
    """
    if password_credentials({"account_id": account, "password": password}) is None:
        raise ValueError("Use a valid local account ID and a printable 12 to 128 character password")
    directory = directory.resolve()
    if directory.exists():
        raise FileExistsError(f"Choose a new lab directory: {directory}")
    settings = lab_settings(terrain, mask)
    with TemporaryDirectory(prefix="lighting-pair-", dir=directory.parent) as temp:
        stage = Path(temp) / "world"
        stage.mkdir()
        config = stage / "world.toml"
        config.write_text(tomlkit.dumps(settings), encoding="utf-8")
        seed_world(config, account, password)
        stage.rename(directory)
    return directory / "world.toml"


@contextmanager
def selected(case, web, game, account, password, role):
    """Use a fresh password session and game ticket for one saved character.

    Args:
        case: Loopback protocol fixture.
        web: Test world HTTP server.
        game: Test world TCP server.
        account: Owner of the requested role.
        password: Disposable owner's password.
        role: Saved character ID.

    Yields:
        The authenticated game socket with the role selection submitted.
    """
    status, session = request(web.server_port, "POST", "/session", body={"account_id": account, "password": password})
    assert status == 201
    status, ticket = request(web.server_port, "POST", "/game/tickets", session["token"], {})
    assert status == 201
    with case.connect(game, ticket["ticket"]) as client:
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        yield client


def packets_through(client, expected):
    """Collect application messages through the given response.

    Args:
        client: Connected TCP test client.
        expected: Last command to include.

    Returns:
        The last body received for each command through the response.
    """
    packets = {}
    for opcode, payload in pending_packets(client, expected):
        packets[opcode] = payload
        if opcode == expected:
            return packets


def assignment(client, role, scene, point):
    """Check the assigned map, wire coordinates and diagnostic phase.

    Args:
        client: Game socket with a selection or transfer in progress.
        role: Expected role ID.
        scene: Expected scene class.
        point: Expected coordinates in client order.

    Returns:
        Packets sent before assignment, including the game configuration if present.
    """
    packets = packets_through(client, 10954)
    fields = dict(scalar_fields(packets[10954]))
    assert (fields[1], fields[2], fields[5]) == (scene, 1, role)
    assert tuple(struct.unpack("<f", fields[tag])[0] for tag in (6, 7, 8)) == pytest.approx(point, abs=0.0001)
    activated = packets_through(client, 12507)
    player = dict(scalar_fields(activated[12507]))
    actor = dict(scalar_fields(player[1]))
    assert (actor[1], actor[2], actor[11]) == (role, 2, LEVEL)
    client.send(10276, integer(1, 1))
    client.send(1)
    published = packets_through(client, 2)
    assert not {SYNC, 10627} & (packets.keys() | activated.keys() | published.keys())
    return packets


def test_lighting_pair_restores_control_points_and_opens_local_explore(tmp_path, monkeypatch):
    """Restore both prepared viewpoints and exercise the real Explore dispatcher.

    Args:
        tmp_path: Disposable test directory outside the shared profile.
        monkeypatch: Environment override for the scenario loader.
    """
    account, password = "lighting-test", "lighting-test-password"
    terrain = Path(os.environ["PWM_LIGHTING_TERRAIN"])
    mask = tmp_path / "test-mask.bin"
    mask.write_bytes(fixture.SERVER_MASK)
    target = tmp_path / "lighting-pair"
    config = prepare_lab(target, terrain, mask, account, password)
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", str(config))
    profile, database = load_profile(), target / DATABASE
    case = fixture.GlobalGameTest()
    with serve_profile(profile, database, None) as (web, game):
        roster = {row["name"]: row["id"] for row in game.roles(account)}
        assert roster.keys() == LOCATIONS.keys()
        for name, (scene, point) in LOCATIONS.items():
            role = roster[name]
            with selected(case, web, game, account, password, role) as client:
                config_packets = assignment(client, role, scene, point)
                settings = dict(scalar_fields(config_packets[12035]))
                assert (settings[1911], settings[1912]) == (1, KEY)
                if scene == CITY:
                    client.send(ENTER, integer(1, 2))
                    client.send(1)
                    assert 10954 not in packets_through(client, 2)
                    with web.transaction() as connection:
                        assert [(item.item_id, item.quantity) for item in load_bag(connection, role).values()] == [
                            (KEY, 1)
                        ]
                    client.send(ENTER, integer(1, 1))
                    assert 10408 in assignment(client, role, COURT, COURT_ENTRANCE)
                    with web.transaction() as connection:
                        assert load_bag(connection, role) == {}
                    continue
                client.send(13032, position(CONTROL_STEPS[scene]))
                client.send(1)
                assert 10049 not in packets_through(client, 2)
                saved = game.role(account, role)
                assert tuple(saved[axis] for axis in "xyz") == pytest.approx(CONTROL_STEPS[scene], abs=0.0001)
                assert saved["ground_profile"] == game.scenes[scene].ground_profile

    with serve_profile(profile, database, None) as (web, game):
        for name, (scene, _) in LOCATIONS.items():
            role = roster[name]
            with selected(case, web, game, account, password, role) as client:
                destination = COURT if scene == CITY else scene
                point = COURT_ENTRANCE if scene == CITY else CONTROL_STEPS[scene]
                assignment(client, role, destination, point)


def main():
    """Prepare the operator's standalone world from existing local inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, required=True, help="New directory for the profile and disposable database"
    )
    parser.add_argument("--terrain", type=Path, required=True, help="Local Map directory")
    parser.add_argument("--mask-file", type=Path, required=True, help="Local client receive mask")
    parser.add_argument("--account", default="lighting-pair-lab", help="Disposable local account ID")
    args = parser.parse_args()
    password = os.environ.get("PWM_LIGHTING_PASSWORD") or getpass("Local lab password: ")
    try:
        config = prepare_lab(args.output, args.terrain, args.mask_file, args.account, password)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(config)


if __name__ == "__main__":
    main()
