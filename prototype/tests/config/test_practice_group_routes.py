"""Check authored practice admissions against protected group visit destinations."""

import re
from contextlib import nullcontext
from dataclasses import replace
from struct import pack

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_phoenix import DESTINATION, SOURCE
from pwm.game.navigation import PoleGrid


def admission_profile(group, route):
    """Construct independent synthetic group and practice scenes.

    Args:
        group: Whether protected group admission is active.
        route: Practice destination or internal group route.

    Returns:
        Entry scene, game options and the expected conflict description.
    """
    lobby = Scene(9901, (0, 0, 0))
    floor = Scene(9902, (0, 0, 0), exit_to=SOURCE)
    ordinary = Scene(9903, (0, 0, 0), exit_to=lobby.class_id)
    source = Scene(
        SOURCE,
        (0, 0, 0),
        phoenix_readiness=True,
        party_instance_size=3 if group else None,
        party_floors=(floor.class_id,) if group else (),
    )
    room = Scene(DESTINATION, (0, 0, 0), exit_to=SOURCE)
    target = {
        "root": room.class_id,
        "floor": floor.class_id,
        "ordinary": ordinary.class_id,
        "internal": floor.class_id,
    }[route]
    admission = {"scene_class": target, "role_ids": [1, 2]}
    if route == "internal":
        room = replace(room, practice_admission=admission)
        origin = room.class_id
    else:
        lobby = replace(lobby, practice_admission=admission)
        origin = lobby.class_id
    diagnostic = f"Practice admission from scene {origin} cannot enter protected group visit scene {target}"
    return lobby, {"extra_scenes": (source, room, floor, ordinary), "scene_players": True}, diagnostic


@pytest.mark.parametrize(
    ("group", "route", "rejected"),
    [
        (True, "root", True),
        (True, "floor", True),
        (True, "ordinary", False),
        (False, "root", False),
        (True, "internal", False),
    ],
)
@pytest.mark.parametrize("entrypoint", ["preflight", "runtime"])
def test_practice_group_routes_agree_on_impossible_entry(tmp_path, group, route, rejected, entrypoint):
    """Reject only external practice requests into protected group destinations.

    Args:
        tmp_path: Disposable directory for the local server database.
        group: Whether protected group admission is active.
        route: Selected practice route.
        rejected: Whether the route is impossible by design.
        entrypoint: Preflight report or runtime construction.
    """
    lobby, options, diagnostic = admission_profile(group, route)
    if entrypoint == "preflight":
        gaps = [gap for gap in acceptance_gaps(lobby, options) if gap.startswith("Practice admission from scene")]
        assert gaps == ([diagnostic] if rejected else [])
        return
    check = pytest.raises(ValueError, match=re.escape(diagnostic)) if rejected else nullcontext()
    with (
        LocalWorldServer(
            tmp_path / "practice-route.sqlite3", port=0, accounts={"local": "local-practice-route-synthetic-check"}
        ) as web,
        check,
        GlobalGameServer(web, 0, lobby, send_mask=b"fixture", **options),
    ):
        pass


@pytest.mark.parametrize("entrypoint", ["preflight", "runtime"])
def test_phoenix_floor_cannot_be_a_separate_group_dungeon(tmp_path, entrypoint):
    """Reject one map serving two independent group admissions.

    Args:
        tmp_path: Disposable directory for the local server database.
        entrypoint: Preflight report or runtime construction.
    """
    ground = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 0.5, 0.5, 0.0, 1, 1) + pack("<IBBHH", 0, 1, 0, 250, 200))
    start = (0.25, 2.5, 0.25)
    source = Scene(SOURCE, start, ground=ground, phoenix_readiness=True, party_instance_size=3, party_floors=(5,))
    room = Scene(DESTINATION, start, exit_to=SOURCE)
    floor = Scene(
        5,
        start,
        exit_to=SOURCE,
        ground=ground,
        require_ground_contact=True,
        copy_progress=True,
        npcs=(SceneNpc(3010, 3011, start, 1, 2),),
        group_dungeon={
            "activity_id": 2021,
            "minimum_level": 1,
            "minimum_members": 3,
            "seconds": 900,
            "position": list(start),
            "radius": 2,
        },
    )
    options = {
        "extra_scenes": (room, floor),
        "scene_players": True,
        "combat": {
            "attacks": [
                {"profession": 1, "skill_id": 9212, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 5, "server_id": 3010, "hp": 1, "shared_respawn_ms": 60_000}],
        },
    }
    diagnostic = "Phoenix floor 5 is also a separate group dungeon"
    if entrypoint == "preflight":
        assert diagnostic in acceptance_gaps(source, options)
    else:
        with (
            LocalWorldServer(
                tmp_path / "shared-floor.sqlite3", port=0, accounts={"local": "local-practice-route-synthetic-check"}
            ) as web,
            pytest.raises(ValueError, match=diagnostic),
            GlobalGameServer(web, 0, source, send_mask=b"fixture", **options),
        ):
            pass
