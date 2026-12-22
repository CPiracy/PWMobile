"""Check the guaranteed automatic level ceiling for the configured character models."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import MAX_STAT, PROGRESSION_STATS, GlobalGameServer, Scene


def progression_profile(stat, limited_sex):
    """Provide two models of one profession, one optionally closer to the stat limit."""
    profession = 1
    scene = Scene(
        11,
        (0, 0, 0),
        start_professions=(profession,),
        player_data_ids={"1:0": 1001, "1:1": 1002},
        intro_cutscene=110,
    )
    starting = {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
    options = {
        "creation_models": {(profession, 0), (profession, 1)},
        "starting_stats": {
            f"1:{sex}": starting | {stat: MAX_STAT - (1 if sex == limited_sex else 3)} for sex in (0, 1)
        },
        "progression": {
            "automatic": {
                "max_auto_level": 4,
                "server_level": 4,
                "levels": {
                    str(level): {"exp_required": 2, "stat_increases_by_profession": {"1": {stat: 1}}}
                    for level in range(1, 4)
                },
            },
        },
    }
    return scene, options


@pytest.mark.parametrize("stat", PROGRESSION_STATS)
@pytest.mark.parametrize(("limited_sex", "expected"), [(None, 4), (0, 2), (1, 2)])
def test_automatic_level_report_respects_the_most_limited_model(stat, limited_sex, expected):
    """Report the minimum achievable level across models, allowing a stat equal to MAX_STAT."""
    scene, options = progression_profile(stat, limited_sex)
    with patch("pwm.config.acceptance.record") as record:
        gaps = acceptance_gaps(scene, options)
    failures = [line for line in gaps if "exceeds stat limit" in line]
    assert failures == ([] if limited_sex is None else [f"Automatic level 3 exceeds stat limit for 1:{limited_sex}"])
    reports = [call.kwargs for call in record.call_args_list if call.args == ("acceptance_automatic_levels",)]
    assert reports == [{"limit": 4, "through_level": {1: expected}}]


@pytest.mark.parametrize("stat", PROGRESSION_STATS)
@pytest.mark.parametrize("limited_sex", [None, 0, 1])
def test_runtime_stops_before_a_stat_would_overflow(stat, limited_sex, tmp_path):
    """Apply the same transitions in storage and distinguish equality from overflow."""
    scene, options = progression_profile(stat, limited_sex)
    with (
        LocalWorldServer(
            tmp_path / "progression.sqlite3", port=0, accounts={"local": "local-progression-stat-limit-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options) as game,
    ):
        for sex, name in [(0, "CappedModel"), (1, "OtherModel")]:
            role = game.create_role("local", name, {2: sex, 3: 1}, [])["id"]
            assert game.grant_experience("local", role, 6)
            updated = game.role("local", role)
            expected = 2 if sex == limited_sex else 4
            assert updated["level"] == expected
            assert updated[stat] == MAX_STAT
            assert updated["experience"] == 6 - (expected - 1) * 2
            assert game.grant_experience("local", role, 2)
            persisted = game.role("local", role)
            assert persisted["level"] == expected
            assert persisted[stat] == MAX_STAT
            assert persisted["experience"] == updated["experience"] + 2


@pytest.mark.parametrize("with_mission", [False, True])
def test_preflight_checks_an_allowed_profession_using_the_primary_scene(with_mission):
    """Cover new characters whose profession falls back to the primary scene.

    Args:
        with_mission: Whether the fallback profession has its own initial task.
    """
    scene, options = progression_profile("strength", None)
    options["creation_models"].add((2, 0))
    options["starting_stats"]["2:0"] = options["starting_stats"]["1:0"]
    options["quest"] = {
        "mission_id": 45,
        "scene_class": scene.class_id,
        "start_professions": [1, 2] if with_mission else [1],
        "npc": None,
        "action": {"complete_on_accept": True},
        "turn_in_npc": {"data_id": 1001, "position": [0, 0, 0], "radius": 1},
    }
    with patch("pwm.config.acceptance.record") as record:
        gaps = acceptance_gaps(scene, options)
    assert ("--game-quest: missing starting missions for professions 2" in gaps) is not with_mission
    record.assert_any_call("acceptance_automatic_levels", limit=4, through_level={1: 4, 2: 1})
    fallback = replace(scene, start_professions=(), intro_cutscene=None)
    assert "--game-scene: missing intro_cutscene for starting scene 11" in acceptance_gaps(fallback, options)


@pytest.mark.parametrize(
    ("missing_transition", "allow_other", "expected"),
    [
        (False, False, []),
        (
            True,
            False,
            ["Automatic progression: profession 1 cannot reach level 4 (automatic progression stops at level 2)"],
        ),
        (
            False,
            True,
            ["Automatic progression: profession 2 cannot reach level 4 (automatic progression stops at level 1)"],
        ),
    ],
)
def test_incomplete_automatic_levels_are_reported_without_manual_gate(missing_transition, allow_other, expected):
    """Check the declared automatic range for each permitted starting profession.

    Args:
        missing_transition: Omit one transition in the declared level range.
        allow_other: Admit the other profession with no transition table.
        expected: Relevant strict acceptance diagnostics.
    """
    scene, options = progression_profile("strength", None)
    scene = replace(scene, start_professions=(1, 2))
    options["starting_stats"]["2:0"] = options["starting_stats"]["1:0"]
    if allow_other:
        options["creation_models"].add((2, 0))
    if missing_transition:
        del options["progression"]["automatic"]["levels"]["2"]
    gaps = acceptance_gaps(scene, options)
    assert [gap for gap in gaps if gap.startswith("Automatic progression:")] == expected


def test_disabled_model_does_not_limit_the_reported_level():
    """Exclude an unavailable model from the transition checks."""
    scene, options = progression_profile("strength", 1)
    options["creation_models"] = {(1, 0)}
    with patch("pwm.config.acceptance.record") as record:
        gaps = acceptance_gaps(scene, options)
    assert not any("exceeds stat limit" in line for line in gaps)
    record.assert_any_call("acceptance_automatic_levels", limit=4, through_level={1: 4})


@pytest.mark.parametrize(("missing_transition", "level"), [(False, 4), (True, 2)])
@pytest.mark.parametrize("missing_model", [False, True])
def test_preflight_requires_stats_for_explicit_creation_models_without_player_ids(
    missing_transition, level, missing_model
):
    """Check every admitted model independently of the available transition prefix."""
    scene, options = progression_profile("strength", None)
    scene = replace(scene, player_data_ids={})
    if missing_transition:
        del options["progression"]["automatic"]["levels"]["2"]
    if missing_model:
        del options["starting_stats"]["1:1"]
    with patch("pwm.config.acceptance.record") as record:
        gaps = acceptance_gaps(scene, options)
    assert ("--game-starting-stats: missing profiles 1:1" in gaps) is missing_model
    record.assert_any_call("acceptance_automatic_levels", limit=4, through_level={1: level})


@pytest.mark.parametrize(("missing_transition", "level"), [(False, 4), (True, 2)])
def test_runtime_allows_an_explicit_model_without_initialized_stats(missing_transition, level, tmp_path):
    """Create both models but verify only the initialized model can receive experience."""
    scene, options = progression_profile("strength", None)
    scene = replace(scene, player_data_ids={})
    del options["starting_stats"]["1:1"]
    if missing_transition:
        del options["progression"]["automatic"]["levels"]["2"]
    with (
        LocalWorldServer(
            tmp_path / "model.sqlite3", port=0, accounts={"local": "local-progression-missing-model-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, scene, send_mask=b"fixture", **options) as game,
    ):
        valid = game.create_role("local", "KnownModel", {2: 0, 3: 1}, [])["id"]
        assert game.grant_experience("local", valid, 6)
        assert game.role("local", valid)["level"] == level
        missing = game.create_role("local", "MissingModel", {2: 1, 3: 1}, [])["id"]
        role = game.role("local", missing)
        assert role["level"] == 1 and role["hp"] is None and role["experience"] is None
        assert not game.grant_experience("local", missing, 6)
        assert game.role("local", missing) == role
