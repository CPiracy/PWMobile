"""Keep mission-gated jump landings consistent with startup and preflight."""

import struct
from contextlib import nullcontext

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize("extra_scene", [False, True])
@pytest.mark.parametrize(
    ("mission", "scene_players", "creation_models", "issue", "runtime_error"),
    [
        (False, True, None, "missing mission 701", True),
        (True, False, None, "requires scene players", True),
        ("unreachable", True, None, "excludes every prerequisite route", True),
        (True, True, frozenset({(1, 0)}), None, False),
        (True, True, frozenset({(1, 0), (2, 0)}), None, False),
        (True, True, None, None, False),
    ],
)
def test_jump_landing_requires_a_usable_mission(
    tmp_path, mission, scene_players, creation_models, issue, runtime_error, extra_scene
):
    """Reject invalid landing configuration and allow valid existing-character routes.

    Args:
        tmp_path: Disposable database directory.
        mission: Whether to supply the mission or a structurally unreachable chain.
        scene_players: Whether the server tracks players in a scene.
        creation_models: Optional allowlist for new characters.
        issue: Expected diagnostic fragment.
        runtime_error: Whether world construction must fail.
        extra_scene: Whether the jump is on an additional map.
    """
    upper = struct.pack("<IBBHH", 0, 1, 0, 600, 550)
    lower = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    hole = struct.pack("<IBB", 0, 0, 0)
    start, end = (0.25, 6.0, 0.25), (2.25, 2.5, 0.25)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 0.0, 6, 1) + upper + hole * 3 + lower * 2)
    scene = Scene(
        11,
        start,
        ground=ground,
        require_ground_contact=True,
        practice_jump=True,
        jump_landing={
            "mission_id": 701,
            "departure": list(start),
            "departure_radius": 0.1,
            "landing": list(end),
            "landing_radius": 0.1,
        },
    )
    primary = Scene(12, start) if extra_scene else scene
    quest = {
        "mission_id": 701,
        "scene_class": primary.class_id,
        "npc": None,
        "start_professions": [2],
        "turn_in_npc": {"data_id": 3001, "position": list(start), "radius": 0.1},
        "action": {"complete_on_accept": True},
    }
    if mission == "unreachable":
        quest = [
            quest | {"mission_id": 700},
            {
                "mission_id": 701,
                "scene_class": primary.class_id,
                "npc": None,
                "prerequisite_id": 700,
                "client_accept": {"logic_id": 701, "min_level": 1, "profession": 1},
                "turn_in_npc": quest["turn_in_npc"],
                "action": {"position": list(start), "radius": 0.1, "requires_interaction": True},
            },
        ]
    options = {
        "quest": quest if mission else None,
        "extra_scenes": (scene,) if extra_scene else (),
        "scene_players": scene_players,
        "creation_models": creation_models,
    }
    if mission == "unreachable":
        with pytest.raises(ValueError, match=issue):
            acceptance_gaps(primary, options)
    else:
        gaps = [gap for gap in acceptance_gaps(primary, options) if "jump landing" in gap]
        assert len(gaps) == (issue is not None)
        if issue is not None:
            assert issue in gaps[0]
    expected = pytest.raises(ValueError, match=issue) if runtime_error else nullcontext()
    with (
        LocalWorldServer(
            tmp_path / "jump.db", port=0, accounts={"local": "local-jump-landing-synthetic-profile"}
        ) as web,
        expected,
        GlobalGameServer(web, 0, primary, send_mask=b"fixture", **options),
    ):
        pass
