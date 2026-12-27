"""Prepare two roles for the separate Bottom Plane screen acceptance world."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import tomlkit
from bottom_plane import ORIGIN, ROUTES, recorded_walk
from pwm.api.local_world import LocalWorldServer, password_credentials
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db import missions, roles
from pwm.game.global_game import DEFAULT_VISUAL_MARKERS, GlobalGameServer

DATABASE = "bottom-plane.sqlite3"
LEVEL = 238
PROFESSION = 4
PLAYER_DATA_IDS = {"4:0": 2}
ROLE_NAMES = {450: "PlaneSafe", 451: "PlaneUpper"}


def lab_documents(terrain, trace, mask):
    """Build the isolated world settings and authored entry quests.

    Args:
        terrain: Local Map directory containing the required POLE files.
        trace: Archive recording the diagnostic spawns.
        mask: Local input for the standard game listener.

    Returns:
        The TOML settings and JSON quest data.
    """
    guide = {"data_id": 9030, "position": list(ORIGIN), "radius": 2}
    primary = {
        "class_id": 4,
        "spawn": list(ORIGIN),
        "ground_poles": str(terrain / "yw_tongtianhu.poles"),
        "require_ground_contact": True,
        "player_data_ids": PLAYER_DATA_IDS,
        "npcs": [{"server_id": 9030, "data_id": 9030, "position": list(ORIGIN), "level": 1, "force": 0}],
    }
    copies, quests = [], []
    for destination, (poles, previous, mission, automatic) in ROUTES.items():
        spawn, _ = recorded_walk(trace, destination)
        copies.append(
            {
                "class_id": destination,
                "spawn": list(spawn),
                "ground_poles": str(terrain / f"{poles}.poles"),
                "require_ground_contact": True,
                "player_data_ids": PLAYER_DATA_IDS,
                "exit_to": 4,
            }
        )
        predecessor = {
            "mission_id": previous,
            "scene_class": 4,
            "prerequisite_id": ROUTES[450][2] if automatic else None,
            "npc": guide,
            "turn_in_npc": guide,
            "action": {"complete_on_accept": True},
        }
        copy = {
            "scene_class": destination,
            "min_level": LEVEL,
            "profession": PROFESSION,
            "excluded_missions": [],
            "return_position": list(ORIGIN),
        }
        if automatic:
            predecessor["auto_accept_next"] = mission
            copy["entry_area"] = {"position": list(ORIGIN), "radius": guide["radius"]}
        else:
            predecessor["excluded_missions"] = [ROUTES[451][1]]
        quests.extend(
            (
                predecessor,
                {
                    "mission_id": mission,
                    "scene_class": 4,
                    "prerequisite_id": previous,
                    "npc": None if automatic else guide,
                    "turn_in_npc": guide,
                    "action": {"copy_scene": copy},
                },
            )
        )
    settings = {
        "server": {"database": DATABASE, "allow_registration": False},
        "scenario": {
            "inputs": {"send_mask_file": str(mask)},
            "profiles": {
                "scene": primary,
                "extra_scene": copies,
                "quest": "quests.json",
                "starting_stats": {
                    "4:0": {"max_hp": 49, "max_mp": 61, "strength": 7, "dexterity": 9, "vitality": 8, "magic": 6}
                },
            },
        },
    }
    return settings, quests


def seed_world(config, account, password):
    """Prepare the private database without running the world listeners.

    Args:
        config: Fresh standalone world configuration.
        account: Disposable owner of both roles.
        password: Operator-supplied password for that account.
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
    scene, options = game_options(launch)
    with LocalWorldServer(database, port=0, settings=files.model, allow_registration=True) as world:
        if not world.create_account(account, password):
            raise ValueError("Could not register the isolated Bottom Plane account")
        with GlobalGameServer(world, 0, scene, **options) as game:
            fields = {2: 0, 3: PROFESSION, **dict(zip((4, 5, 6), DEFAULT_VISUAL_MARKERS, strict=True))}
            for destination, (_, previous, mission, automatic) in ROUTES.items():
                role = game.create_role(account, ROLE_NAMES[destination], fields, ())["id"]
                with world.transaction(write=True) as connection:
                    roles.save_stats(connection, role, level=LEVEL)
                    if not missions.accept(connection, role, previous, missions.TURNED_IN, None):
                        raise ValueError(f"Could not prepare predecessor {previous}")
                    if automatic and not game.missions[mission].accept(
                        connection, role, automatic_parent=previous, require_record=True
                    ):
                        raise ValueError(f"Could not prepare the automatic mission {mission}")


def prepare_lab(directory, terrain, trace, mask, account, password):
    """Write a disposable standard world and seed both roles in a new directory.

    Args:
        directory: New directory outside publicly served resources.
        terrain: Path to the local POLE directory.
        trace: Path to the verified diagnostic assignment archive.
        mask: Path to the local receive mask for the target client.
        account: Disposable local account ID.
        password: Password for the disposable account.

    Returns:
        Path to the normal PWM world configuration.

    Raises:
        ValueError: The local account credentials are invalid.
        OSError: An input is unusable or the output directory already exists.
    """
    if password_credentials({"account_id": account, "password": password}) is None:
        raise ValueError("Use a local lab account ID and a printable 12 to 128 character password")
    destination = directory.resolve()
    if destination.exists():
        raise FileExistsError(f"Choose a new lab directory: {destination}")
    settings, quests = lab_documents(terrain.resolve(strict=True), trace, mask.resolve(strict=True))
    with TemporaryDirectory(prefix="bottom-plane-", dir=destination.parent) as temp:
        stage = Path(temp) / "world"
        stage.mkdir()
        config = stage / "world.toml"
        config.write_text(tomlkit.dumps(settings), encoding="utf-8")
        (stage / "quests.json").write_text(json.dumps(quests, indent=2) + "\n", encoding="utf-8")
        seed_world(config, account, password)
        stage.rename(destination)
    return destination / "world.toml"


def main():
    """Prepare a fresh lab from the operator's release-side inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, required=True, help="New directory for the profile and disposable database"
    )
    parser.add_argument("--terrain", type=Path, required=True, help="Local Map directory")
    parser.add_argument("--trace", type=Path, required=True, help="Verified Bottom Plane diagnostic archive")
    parser.add_argument("--mask-file", type=Path, required=True, help="Local client receive mask")
    parser.add_argument("--account", default="bottom-plane-lab", help="Disposable account ID")
    args = parser.parse_args()
    try:
        config = prepare_lab(
            args.output, args.terrain, args.trace, args.mask_file, args.account, os.getenv("PWM_BOTTOM_PLANE_PASSWORD")
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(config)


if __name__ == "__main__":
    main()
