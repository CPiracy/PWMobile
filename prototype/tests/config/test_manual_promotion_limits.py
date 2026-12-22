"""Check the first manual transition after an explicitly configured level gate."""

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import MAX_STAT, GlobalGameServer, Scene


def promotion_profile(cap, overflow, gate=True):
    """Provide two enabled models with one optionally overflowing on manual promotion.

    Args:
        cap: Level reached automatically before the gate.
        overflow: Whether the first model reaches MAX_STAT before promotion.
        gate: Whether the manual transition is controlled by a level gate.

    Returns:
        Primary scene and configured game options.
    """
    scene = Scene(
        11,
        (0, 0, 0),
        start_professions=(1,),
        player_data_ids={"1:0": 1001, "1:1": 1002},
        intro_cutscene=110,
    )
    starting = {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
    options = {
        "creation_models": {(1, 0), (1, 1)},
        "starting_stats": {
            "1:0": starting | {"strength": MAX_STAT - cap + int(overflow)},
            "1:1": starting | {"strength": MAX_STAT - cap},
        },
        "progression": {str(cap): {"exp_required": 2, "stat_increases": {"strength": 1}}},
    }
    if cap > 1:
        options["progression"]["automatic"] = {
            "max_auto_level": cap,
            "server_level": cap + 1,
            "levels": {
                str(level): {"exp_required": 2, "stat_increases_by_profession": {"1": {"strength": 1}}}
                for level in range(1, cap)
            },
        }
    if gate:
        options["level_gate"] = {
            "max_auto_level": cap,
            "server_level": cap + 1,
            "season_prepare_start_level": cap + 1,
            "unlock_time": 1,
            "required_mission": None,
        }
    return scene, options


@pytest.mark.parametrize("cap", [1, 3])
@pytest.mark.parametrize("overflow", [False, True])
@pytest.mark.parametrize("gate", [False, True])
def test_preflight_validates_the_manual_gate_transition(cap, overflow, gate):
    """Reject manual overflow at a configured gate while allowing the exact bound.

    Args:
        cap: Starting level of manual promotion.
        overflow: First model would exceed the stat bound during promotion.
        gate: Whether strict manual gate validation applies.
    """
    scene, options = promotion_profile(cap, overflow, gate)
    gaps = acceptance_gaps(scene, options)
    failures = [line for line in gaps if line.startswith("Manual level ")]
    assert failures == ([f"Manual level {cap + 1} exceeds stat limit for 1:0"] if gate and overflow else [])


@pytest.mark.parametrize("cap", [1, 3])
@pytest.mark.parametrize("overflow", [False, True])
def test_runtime_manual_promotion_preserves_stats_and_experience_on_overflow(cap, overflow, tmp_path):
    """Check that the server permits equality and retains state after a failed promotion.

    Args:
        cap: Starting level of manual promotion.
        overflow: Whether one of the character models exceeds the stat bound.
        tmp_path: Disposable directory for the game database.
    """
    scene, options = promotion_profile(cap, overflow)
    with (
        LocalWorldServer(
            tmp_path / "promotion.sqlite3", port=0, accounts={"local": "local-manual-promotion-overflow-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options) as game,
    ):
        for sex, name in [(0, "ManualModelOne"), (1, "ManualModelTwo")]:
            role = game.create_role("local", name, {2: sex, 3: 1}, [])["id"]
            assert game.grant_experience("local", role, 10)
            before = game.role("local", role)
            assert before["level"] == cap and before["experience"] >= 2
            promoted = game.advance_level("local", role)
            if sex == 0 and overflow:
                assert before["strength"] == MAX_STAT
                assert promoted is None
                assert game.role("local", role) == before
            else:
                assert before["strength"] == MAX_STAT - 1
                assert promoted["level"] == cap + 1 and promoted["strength"] == MAX_STAT
                assert promoted["experience"] == before["experience"] - 2
                assert game.role("local", role) == promoted
