"""Prepare the reviewed map and mission documents from independent mounted fixtures."""

from pathlib import Path

import pytest
import tomlkit
from test_prepare_mounted_copy_scene import copy_tables as copy_tables

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario


@pytest.fixture
def world_inputs(tmp_path, copy_tables):
    """Provide a movable source tree, two layouts and a reviewed rule directory."""
    source = tmp_path / "source"
    source.mkdir()
    layouts = tmp_path / "layouts"
    layouts.mkdir()
    review = tmp_path / "review"
    review.mkdir()
    for path in copy_tables.rglob("SceneClass_JD.txt"):
        path.write_text(path.read_text() + "20\t2\t-1\t100\t./Scene/trial.poles\t0.25\t2.5\t0.25\n")
        path.with_name("MisBase_JD.txt").write_text(
            "Id\tLimitID\tBonusID\tScriptID\tAutoAccept\tAutoComit\tEventTriggerID\tIsCanAbandon\t"
            "LogicID0\tLogicID1\tLogicID2\n"
            "100\t1\t100\t-1\t0\t0\t-1\t1\t10\t-1\t-1\n"
            "200\t2\t200\t-1\t0\t0\t-1\t1\t20\t-1\t-1\n"
        )
    maps = source / "maps.toml"
    maps.write_text("""
# Map test with nested portal and separate documents.
[scenario.inputs]
profession_cdn_root = "../cdn"

[scenario.profiles]
quest = ["quests.json", "more-quests.json"]
bag = "bag.json"

[scenario.profiles.scene]
class_id = 17
require_ground_contact = true
spawn = [0.25, 2.5, 0.25]
ground_poles = "../cdn/SubResPackage/Map/trial.poles"
ground_mesh = ["local-mesh.json", "../shared/second-mesh.json"]

[scenario.profiles.scene.mission_portal]
portal_id = 1
mission_id = 100
source = [0.25, 2.5, 0.25]
radius = 0.5
destination = [0.75, 2.5, 0.25]

[[scenario.profiles.extra_scene]]
class_id = 18
spawn = [0.75, 2.5, 0.25]
ground_poles = "../cdn/SubResPackage/Map/trial.poles"

[[scenario.profiles.extra_scene.npcs]]
server_id = 1000
data_id = 761
position = [0.75, 2.5, 0.25]
level = 1
force = 3
""")
    missions = source / "lab-missions.toml"
    missions.write_text("""
[scenario.inputs]
starter_rewards = "base-rewards.toml"
mission_rules = ["base-rules.toml"]

[scenario.profiles]
combat = "combat.json"
progression = "progression.json"
""")
    rule_template = """
[[rules]]
mission_id = {mission}
limit_id = {limit}
logic_id = {logic}
bonus_id = {mission}
[rules.action]
complete_on_accept = true
"""
    (source / "base-rules.toml").write_text(rule_template.format(mission=100, limit=1, logic=10))
    (source / "base-rewards.toml").write_text('[rewards."100"]\nexperience=1\nsilver=0\n')
    (review / "rules.toml").write_text(rule_template.format(mission=200, limit=2, logic=20))
    (review / "rewards.toml").write_text('[rewards."200"]\nexperience=2\nsilver=1\n')
    (review / "reserve-rewards.toml").write_text("pending=true\n")
    (review / "reserve-fallback.toml").write_text("pending=true\n")
    (layouts / "story-copy.toml").write_text("""
class_id = 19
source_scene = 17
move_speed = 3.6
actors = []
""")
    (layouts / "arrival-copy.toml").write_text("""
class_id = 20
exit_to = 18
move_speed = 3.6
arrival_only = true
""")
    world = layouts / "quest-world.toml"
    world.write_text("""
layouts = ["story-copy.toml", "arrival-copy.toml"]
pole_swim_scenes = [17]
[mount_min_level]
"17" = 1
"18" = 2
""")
    return maps, missions, world, review


def run(argv):
    """Run the same CLI entry point used by the local profile tool."""
    from prepare_quest_world import main

    main(argv)


def cli_args(inputs, output):
    """Build portable CLI arguments for the selected four input paths."""
    maps, missions, world, review = inputs
    return [
        "--maps",
        str(maps),
        "--missions",
        str(missions),
        "--world",
        str(world),
        "--review-dir",
        str(review),
        "--output-dir",
        str(output),
    ]


@pytest.mark.parametrize("same_directory", [False, True])
def test_prepares_two_portable_documents_without_copying_inputs(world_inputs, tmp_path, same_directory):
    """Keep nested maps, extend verified rule references, and create two mounted copies."""
    maps, missions, world, review = world_inputs
    output = review if same_directory else tmp_path / "generated"
    prior = {
        path: path.read_bytes() for path in (maps, missions, world, review / "rules.toml", review / "rewards.toml")
    }
    run(cli_args(world_inputs, output))
    generated_maps = output / "maps.toml"
    generated_missions = output / "lab-missions.toml"
    assert all(path.read_bytes() == data for path, data in prior.items())
    assert not (output / "reserve-fallback.toml").exists() or output == review
    files = ConfigFiles.load([generated_maps, generated_missions])
    args = resolve_scenario(files)
    assert args["game_profession_cdn_root"] == tmp_path / "cdn"
    assert args["game_quest"] == [maps.parent / "quests.json", maps.parent / "more-quests.json"]
    assert args["game_bag"] == maps.parent / "bag.json"
    assert args["game_combat"] == missions.parent / "combat.json"
    assert args["game_progression"] == missions.parent / "progression.json"
    assert args["game_mission_rules"] == [missions.parent / "base-rules.toml", review / "rules.toml"]
    assert args["game_starter_rewards"] == [missions.parent / "base-rewards.toml", review / "rewards.toml"]
    primary = args["game_scene"]
    assert primary["mount_min_level"] == 1
    assert primary["allow_pole_swim"] is True
    assert primary["mission_portal"]["mission_id"] == 100
    assert primary["ground_mesh"] == [str(maps.parent / "local-mesh.json"), str(tmp_path / "shared/second-mesh.json")]
    raw = tomlkit.parse(generated_maps.read_text())
    assert all(not Path(scene["ground_poles"]).is_absolute() for scene in raw["scenario"]["profiles"]["extra_scene"])
    scenes = args["game_extra_scene"]
    assert [scene["class_id"] for scene in scenes] == [18, 19, 20]
    assert scenes[0]["mount_min_level"] == 2
    assert all("allow_pole_swim" not in scene for scene in scenes)
    assert scenes[0]["npcs"][0]["data_id"] == 761
    assert scenes[1]["exit_to"] == 17
    assert scenes[2]["exit_to"] == 18 and scenes[2]["arrival_only"] is True
    assert "pending" not in generated_missions.read_text()
    assert "# Map test" in generated_maps.read_text()
    snapshot = [generated_maps.read_bytes(), generated_missions.read_bytes()]
    with pytest.raises(SystemExit) as failure:
        run(cli_args(world_inputs, output))
    assert failure.value.code == 2
    assert snapshot == [generated_maps.read_bytes(), generated_missions.read_bytes()]


@pytest.mark.parametrize(
    "problem",
    [
        "missing_rules",
        "missing_rewards",
        "wrong_reference",
        "missing_price",
        "duplicate_copy",
        "unknown_mount",
        "unchecked_swim",
        "unknown_swim",
    ],
)
def test_refuses_invalid_inputs_before_emitting_profiles(world_inputs, tmp_path, problem):
    """Keep both destinations absent when the reviewed references or layout are invalid."""
    maps, missions, world, review = world_inputs
    if problem == "missing_rules":
        (review / "rules.toml").unlink()
    elif problem == "missing_rewards":
        (review / "rewards.toml").unlink()
    elif problem == "wrong_reference":
        path = review / "rules.toml"
        path.write_text(path.read_text().replace("logic_id = 20", "logic_id = 21"))
    elif problem == "missing_price":
        (review / "rewards.toml").write_text("[rewards]\n")
    elif problem in ("unchecked_swim", "unknown_swim"):
        selection = "[18]" if problem == "unchecked_swim" else "[301]"
        world.write_text(world.read_text().replace("[17]", selection))
    elif problem == "duplicate_copy":
        world.write_text(world.read_text().replace('"arrival-copy.toml"', '"story-copy.toml"'))
    else:
        world.write_text(world.read_text().replace('"18" = 2', '"999" = 2'))
    output = tmp_path / "generated"
    with pytest.raises(SystemExit) as failure:
        run(cli_args(world_inputs, output))
    assert failure.value.code == 2
    assert not (output / "maps.toml").exists()
    assert not (output / "lab-missions.toml").exists()


def test_relative_tree_can_move_after_generation(world_inputs, tmp_path):
    """Keep local source, review and generated terrain links valid on another filesystem tree."""
    from shutil import copytree

    output = tmp_path / "generated"
    run(cli_args(world_inputs, output))
    relocated = tmp_path / "relocated"
    relocated.mkdir()
    for name in ("source", "layouts", "review", "cdn", "generated"):
        copytree(tmp_path / name, relocated / name)
    relocated_files = ConfigFiles.load([relocated / "generated/maps.toml", relocated / "generated/lab-missions.toml"])
    args = resolve_scenario(relocated_files)
    assert args["game_profession_cdn_root"] == relocated / "cdn"
    assert args["game_mission_rules"] == [relocated / "source/base-rules.toml", relocated / "review/rules.toml"]
    assert args["game_extra_scene"][-1]["ground_poles"] == str(relocated / "cdn/SubResPackage/Map/trial.poles")


def test_private_defeat_world_uses_reviewed_combat():
    """Preserve base combat and require exact coverage of a new private encounter."""
    from prepare_quest_world import WorldPlan, prepare_combat_profile

    from pwm.config.mission_rules import Rule

    rule = Rule.model_validate(
        {
            "mission_id": 200,
            "limit_id": 2,
            "logic_id": 20,
            "turn_in_on_defeat": True,
            "action": {"loot": {"count": 1, "per_defeat": 1, "spawn": [{"server_id": 300, "offset": [0, 0]}]}},
        }
    )
    base = {
        "attacks": [{"profession": 0, "skill_id": 101, "min_level": 1, "damage": 20, "cooldown_ms": 1000, "radius": 3}],
        "targets": [{"scene_class": 17, "server_id": 100, "hp": 20}],
    }
    target = {"scene_class": 20, "server_id": 300, "hp": 40, "requires_mission": 200, "experience": 0}
    plan = WorldPlan(layouts=["arrival.toml"], mount_min_level={}, combat_targets=[target])
    merged = prepare_combat_profile(base, plan, [rule])
    assert merged["attacks"] == base["attacks"]
    assert merged["targets"] == [*base["targets"], target]
    for mission in (201, None):
        plan.combat_targets[0].requires_mission = mission
        with pytest.raises(ValueError, match="coverage"):
            prepare_combat_profile(base, plan, [rule])
    missing = {key: value for key, value in target.items() if key != "requires_mission"}
    plan = WorldPlan(layouts=["arrival.toml"], mount_min_level={}, combat_targets=[missing])
    with pytest.raises(ValueError, match="coverage"):
        prepare_combat_profile(base, plan, [rule])
