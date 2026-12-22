"""Check whether configured automatic transitions can actually reach the manual promotion gate."""

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene


def gate_profile(cap, levels):
    """Provide one required admission at the gate and explicit manual transitions below it."""
    scene = Scene(11, (0, 0, 0), start_professions=(1,), intro_cutscene=110)
    contact = {"data_id": 2001, "position": [0, 0, 0], "radius": 1}
    options = {
        "quest": [
            {
                "mission_id": 901,
                "scene_class": 11,
                "npc": None,
                "start_professions": [1],
                "turn_in_npc": contact,
                "action": {"complete_on_accept": True},
            },
            {
                "mission_id": 902,
                "scene_class": 11,
                "npc": None,
                "prerequisite_id": 901,
                "client_accept": {"logic_id": 501, "profession": 1, "min_level": cap},
                "turn_in_on_interaction": True,
                "action": {"position": [0, 0, 0], "radius": 1, "requires_interaction": True},
            },
        ],
        "starting_stats": {
            "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1},
        },
        "progression": {
            str(level): {"exp_required": 2, "stat_increases": {"strength": 1}} for level in range(1, cap + 1)
        },
        "level_gate": {
            "max_auto_level": cap,
            "server_level": cap + 1,
            "season_prepare_start_level": cap + 1,
            "unlock_time": 1,
            "required_mission": 902,
        },
    }
    if levels:
        options["progression"]["automatic"] = {
            "max_auto_level": cap,
            "server_level": cap + 1,
            "levels": {
                str(level): {"exp_required": 2, "stat_increases_by_profession": {"1": {"strength": 1}}}
                for level in levels
            },
        }
    return scene, options


@pytest.mark.parametrize(("cap", "levels", "actual"), [(1, (), 1), (3, (), 1), (3, (1,), 2), (3, (1, 2), 3)])
def test_preflight_reports_manual_gate_above_reachable_automatic_levels(cap, levels, actual):
    """Diagnose an unreachable gate and its required admission despite configured manual rules."""
    scene, options = gate_profile(cap, levels)
    gaps = acceptance_gaps(scene, options)
    assert (
        f"Level gate: profession 1 cannot reach level {cap} (automatic progression stops at level {actual})" in gaps
    ) is (actual < cap)
    assert (f"Level gate: mission 902 has no route at or below level {actual} for profession 1" in gaps) is (
        actual < cap
    )


@pytest.mark.parametrize(("cap", "levels", "actual"), [(1, (), 1), (3, (), 1), (3, (1,), 2), (3, (1, 2), 3)])
def test_runtime_manual_gate_does_not_replace_missing_automatic_transitions(cap, levels, actual, tmp_path):
    """Attempt promotion and the required mission with sufficient experience."""
    scene, options = gate_profile(cap, levels)
    with (
        LocalWorldServer(
            tmp_path / "promotion.sqlite3", port=0, accounts={"local": "local-manual-promotion-gate-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options) as game,
    ):
        role = game.create_role("local", "ManualRoute", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission("local", role, game.missions[901], commit=True) is not None
        assert game.grant_experience("local", role, 10)
        state = game.role("local", role)
        assert state["level"] == actual and state["experience"] >= 2
        assert game.advance_level("local", role) is None
        grant = game.change_mission("local", role, game.missions[902], commit=False)
        if actual < cap:
            assert grant is None
            assert game.advance_level("local", role) is None
            assert game.role("local", role)["level"] == actual
        else:
            assert grant is not None
            assert (
                game.change_mission("local", role, game.missions[902], commit=True, from_interaction=True) is not None
            )
            assert game.advance_level("local", role)["level"] == cap + 1
