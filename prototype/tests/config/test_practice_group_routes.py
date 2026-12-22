"""Check authored practice admissions against protected group visit destinations."""

import re
from contextlib import nullcontext
from dataclasses import replace

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_phoenix import DESTINATION, SOURCE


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
