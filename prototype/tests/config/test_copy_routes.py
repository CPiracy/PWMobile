"""Require preflight and startup to agree on authored copy scene routes."""

import re
import struct
from contextlib import nullcontext
from dataclasses import replace

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.navigation import PoleGrid


def copy_profile(problem):
    """Build a checked synthetic story with one optional route defect.

    Args:
        problem: Selected corruption, or None for a valid copy.

    Returns:
        Source scene and game options.
    """
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
    position = (0.25, 2.5, 0.25)
    source = Scene(11, position, ground=ground, require_ground_contact=True, recovery_point=position)
    destination = Scene(
        22,
        position,
        ground=ground,
        require_ground_contact=True,
        recovery_point=position,
        exit_to=11,
        environment_id=9,
        npcs=(SceneNpc(7001, 2001, position, 1, 3),),
    )
    copy = {
        "scene_class": 22,
        "min_level": 1,
        "profession": 1,
        "excluded_missions": [],
        "return_position": list(position),
        "events": [{"story": 601, "npcs": [7001]}],
    }
    quest = {
        "mission_id": 901,
        "scene_class": 11,
        "npc": {"data_id": 2000, "position": list(position), "radius": 1},
        "action": {"copy_scene": copy},
    }
    if problem == "source_ground":
        source = replace(source, require_ground_contact=False)
    elif problem == "destination_ground":
        destination = replace(destination, require_ground_contact=False)
    elif problem == "wrong_exit":
        destination = replace(destination, exit_to=12)
    elif problem == "missing_environment":
        destination = replace(destination, environment_id=None)
    elif problem == "missing_actor":
        copy["events"][0]["npcs"] = [9001]
    elif problem == "return_off_ground":
        copy["return_position"] = [0.25, 3.5, 0.25]
    elif problem == "interaction_off_ground":
        copy["events"] = [{"interaction": {"position": [0.25, 3.5, 0.25], "radius": 0.25}}]
    elif problem == "mount_off_ground":
        copy["transient_mount"] = {
            "mount_id": 29,
            "fashion_id": 106,
            "impact_id": 60128,
            "buff_id": 53201,
            "fashion_lifetime_seconds": 108000,
            "position": [0.25, 3.5, 0.25],
            "facing": 1.5,
            "notice_event": 1,
        }
    elif problem == "explicit_leave_conflict":
        destination = replace(destination, exit_position=position)
    return source, {"quest": quest, "extra_scenes": (destination, Scene(12, position))}


@pytest.mark.parametrize(
    ("problem", "diagnostic"),
    [
        (None, None),
        ("source_ground", "Mission copy scene requires a registered route with checked ground at both ends"),
        ("destination_ground", "Mission copy scene requires a registered route with checked ground at both ends"),
        ("wrong_exit", "Scripted mission copy requires a unique route, environment and checked return"),
        ("missing_environment", "Scripted mission copy requires a unique route, environment and checked return"),
        ("missing_actor", "Scripted mission copy requires a unique route, environment and checked return"),
        ("return_off_ground", "Scripted mission copy requires a unique route, environment and checked return"),
        ("interaction_off_ground", "A copy interaction requires a checked position in the destination"),
        ("mount_off_ground", "A transient copy mount requires a checked position in the destination"),
        ("explicit_leave_conflict", "A scripted copy scene already has a configured leave route"),
    ],
)
@pytest.mark.parametrize("entrypoint", ["preflight", "runtime"])
def test_copy_routes_have_the_same_diagnostic(problem, diagnostic, entrypoint, tmp_path):
    """Apply the same copy route check before and during world creation.

    Args:
        problem: Synthetic copy route defect, if any.
        diagnostic: Expected existing startup error.
        entrypoint: Preflight report or runtime construction.
        tmp_path: Disposable directory for the game database.
    """
    source, options = copy_profile(problem)
    if entrypoint == "preflight":
        gaps = [gap for gap in acceptance_gaps(source, options) if gap.startswith("Mission 901:")]
        assert gaps == ([f"Mission 901: {diagnostic}"] if diagnostic else [])
        return
    check = pytest.raises(ValueError, match=re.escape(diagnostic)) if diagnostic else nullcontext()
    with (
        LocalWorldServer(
            tmp_path / "copy-route.sqlite3", port=0, accounts={"local": "local-preflight-copy-route-synthetic"}
        ) as web,
        check,
        GlobalGameServer(web, 0, source, send_mask=b"fixture", **options),
    ):
        pass


@pytest.mark.parametrize("trial", ["missing", "ordinary", "copy"])
@pytest.mark.parametrize("entrypoint", ["preflight", "runtime"])
def test_cultivation_requires_a_configured_trial_copy(trial, entrypoint, tmp_path):
    """Reject an unresolved or ordinary mission before claiming a valid trial.

    Args:
        trial: Configured mission variant.
        entrypoint: Preflight report or runtime construction.
        tmp_path: Disposable directory for the game database.
    """
    source, options = copy_profile(None)
    mission = options["quest"]["mission_id"]
    options["cultivation"] = {"mission_id": mission + (trial == "missing"), "target_level": 7}
    if trial == "ordinary":
        options["quest"]["action"] = {"complete_on_accept": True}
    check = (
        nullcontext()
        if trial == "copy"
        else pytest.raises(ValueError, match="Cultivation requires a configured mission with a copy scene")
    )
    if entrypoint == "preflight":
        with check:
            acceptance_gaps(source, options)
        return
    with (
        LocalWorldServer(
            tmp_path / "trial.sqlite3", port=0, accounts={"local": "local-preflight-trial-profile-synthetic"}
        ) as web,
        check,
        GlobalGameServer(web, 0, source, send_mask=b"fixture", **options),
    ):
        pass
