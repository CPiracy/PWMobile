"""Derive a training backpack from the reviewed workshop reward and mounted catalog."""

import json

import pytest
import tomlkit
from test_prepare_quest_world import cli_args, run
from test_prepare_quest_world import copy_tables as copy_tables
from test_prepare_quest_world import world_inputs as world_inputs

from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.game.global_item_data import backpack_from_tables

FIRST = 71001
SECOND = 71002
THIRD = 71003
STONE = 72000
BASE_ITEM = 73000
BONUS = 5200
REWARD = {
    "experience": 2,
    "silver": 1,
    "profession_items": {"0": FIRST, "1": SECOND},
    "items": [{"item_id": STONE, "quantity": 1}],
}
BAG = {
    "slots": 20,
    "physical_attack_base": [5, 5],
    "items": {str(FIRST): {"bound": True, "strength_bonus": 3}, str(BASE_ITEM): {"bound": False}},
}
PLAN = {"grant_after": 200, "npc_data_id": 761, "min_level": 4, "radius": 2.0}


@pytest.fixture
def workshop_inputs(world_inputs, copy_tables):
    """Provide the reviewed reward, numeric equipment rows and original bag profile.

    Args:
        world_inputs: Existing synthetic copy, mission and review documents.
        copy_tables: Mounted resource fixture referenced by the map profile.

    Returns:
        The standard preparation inputs plus the catalog and original bag paths.
    """
    maps, missions, world, review = world_inputs
    for path in copy_tables.rglob("MisBase_JD.txt"):
        path.write_text(path.read_text().replace("200\t2\t200\t", f"200\t2\t{BONUS}\t"))
    rules = review / "rules.toml"
    rules.write_text(rules.read_text().replace("bonus_id = 200", f"bonus_id = {BONUS}"))
    (review / "rewards.toml").write_text(tomlkit.dumps({"rewards": {str(BONUS): REWARD}}))
    world.write_text(world.read_text() + tomlkit.dumps({"refinement": PLAN}))
    document = tomlkit.parse(maps.read_text())
    document["scenario"]["inputs"]["bag_data"] = "tables"
    maps.write_text(document.as_string())
    tables = maps.parent / "tables"
    tables.mkdir()
    (tables / "CommonItem_JD.txt").write_text(
        "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
        "IsSeasonLimit\tProfessionRequire\tSexReq\tClassID\tSubClassID\tBindType\tUniqueEquip\n"
        f"{FIRST}\t1\t0\t1\t999\t-1\t0\t0\t-1\t1\t1\t1\t0\n"
        f"{SECOND}\t1\t0\t1\t999\t-1\t0\t1\t-1\t1\t1\t1\t0\n"
        f"{THIRD}\t1\t0\t1\t999\t-1\t0\t2\t-1\t1\t1\t1\t0\n"
        f"{STONE}\t9999\t1\t7\t999\t-1\t0\t-1\t-1\t2\t1\t1\t0\n"
        f"{BASE_ITEM}\t10\t0\t1\t999\t-1\t0\t-1\t-1\t2\t1\t0\t0\n"
    )
    (tables / "UsableItem_JD.txt").write_text(
        "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
    )
    bag_file = maps.parent / "bag.json"
    bag_file.write_text(json.dumps(BAG))
    return world_inputs, tables, bag_file


@pytest.mark.parametrize("inline", [False, True])
def test_prepares_training_bag_and_preserves_original_profile(workshop_inputs, tmp_path, inline):
    """Follow the reward's bonus reference, preserve binding and modifiers, and resolve the new launch path."""
    inputs, tables, bag_file = workshop_inputs
    maps, missions, world, review = inputs
    if inline:
        document = tomlkit.parse(maps.read_text())
        document["scenario"]["profiles"]["bag"] = tomlkit.item(BAG)
        maps.write_text(document.as_string())
    prior = {
        path: path.read_bytes()
        for path in (maps, missions, world, bag_file, review / "rules.toml", review / "rewards.toml")
    }
    output = tmp_path / "prepared"
    run(cli_args(inputs, output))
    assert all(path.read_bytes() == data for path, data in prior.items())
    files = ConfigFiles.load([output / "maps.toml", output / "lab-missions.toml"])
    args = resolve_scenario(files)
    assert args["game_bag_data"] == tables
    assert args["game_bag"] == output / "training-bag.toml"
    generated = read_profile_document(args["game_bag"])
    assert generated == BAG | {
        "items": BAG["items"] | {str(SECOND): {"bound": True}, str(STONE): {"bound": True}},
        "refinement": {
            "item_ids": [FIRST, SECOND],
            "material_id": STONE,
            "material_quantity": 1,
            "min_level": 4,
            "npc_data_id": 761,
            "npc_radius": 2,
        },
    }
    bag = backpack_from_tables(tables, generated)
    assert bag.equipment[FIRST].profession == 0
    assert bag.equipment[SECOND].profession == 1
    assert bag.refinement.eligible_item_ids == (FIRST, SECOND)


@pytest.mark.parametrize("selected", [False, True])
def test_reward_without_profession_items_keeps_original_bag(workshop_inputs, tmp_path, selected):
    """Keep earlier reviewed seeds runnable while the workshop reward is absent.

    Args:
        workshop_inputs: Synthetic mounted workshop preparation inputs.
        tmp_path: Isolated generated output directory.
        selected: Whether the reviewed rule exists with an ordinary fixed reward.
    """
    inputs, _, bag_file = workshop_inputs
    _, _, world, review = inputs
    if selected:
        reward = {key: value for key, value in REWARD.items() if key != "profession_items"}
        (review / "rewards.toml").write_text(tomlkit.dumps({"rewards": {str(BONUS): reward}}))
    else:
        world.write_text(world.read_text().replace("grant_after = 200", "grant_after = 100"))
    output = tmp_path / "prepared"
    run(cli_args(inputs, output))
    args = resolve_scenario(ConfigFiles.load([output / "maps.toml", output / "lab-missions.toml"]))
    assert args["game_bag"] == bag_file
    assert not (output / "training-bag.toml").exists()


def test_compatible_existing_refinement_keeps_prior_targets(workshop_inputs, tmp_path):
    """Merge a compatible workshop into an existing rank ladder without changing its costs."""
    inputs, _, bag_file = workshop_inputs
    current = json.loads(bag_file.read_text())
    current["items"][str(THIRD)] = {"bound": True}
    current["items"][str(STONE)] = {"bound": True}
    prior = {
        "item_id": THIRD,
        "material_id": STONE,
        "material_quantity": 1,
        "min_level": 4,
        "npc_data_id": 761,
        "npc_radius": 2,
        "allow_auto": True,
        "ladder": [{"material_quantity": 2, "min_level": 6}],
    }
    current["refinement"] = prior
    bag_file.write_text(json.dumps(current))
    output = tmp_path / "prepared"
    run(cli_args(inputs, output))
    generated = read_profile_document(output / "training-bag.toml")
    assert generated["refinement"] == {key: value for key, value in prior.items() if key != "item_id"} | {
        "item_ids": [THIRD, FIRST, SECOND]
    }


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("multiple_materials", "exactly one material reward"),
        ("multiple_stones", "one unit of its material"),
        ("missing_weapon", "has no rows for IDs"),
        ("wrong_profession", "weapon available to profession"),
        ("unbound_weapon", "Refinement requires bound single items"),
        ("conflicting_refinement", "conflicts with the base refinement rule"),
        ("fractional_radius", "positive whole number"),
        ("missing_bag_data", "requires a table-backed backpack"),
        ("existing_output", "All generated profile paths must be new"),
    ],
)
def test_invalid_workshop_profile_emits_no_launch_documents(workshop_inputs, tmp_path, capsys, problem, message):
    """Refuse an invalid workshop derivation without rewriting base or partial generated files.

    Args:
        workshop_inputs: Synthetic mounted workshop preparation inputs.
        tmp_path: Isolated generated output directory.
        capsys: Captured CLI diagnostics.
        problem: Invalid change to the input.
        message: Expected refusal reason in the CLI error.
    """
    inputs, tables, bag_file = workshop_inputs
    maps, _, world, review = inputs
    output = tmp_path / "prepared"
    if problem in ("multiple_materials", "multiple_stones", "wrong_profession"):
        reward = dict(REWARD)
        if problem == "multiple_materials":
            reward["items"] = [{"item_id": STONE, "quantity": 1}, {"item_id": BASE_ITEM, "quantity": 1}]
        elif problem == "multiple_stones":
            reward["items"] = [{"item_id": STONE, "quantity": 2}]
        else:
            reward["profession_items"] = {"0": SECOND, "1": FIRST}
        (review / "rewards.toml").write_text(tomlkit.dumps({"rewards": {str(BONUS): reward}}))
    elif problem == "missing_weapon":
        path = tables / "CommonItem_JD.txt"
        path.write_text(
            "".join(line for line in path.read_text().splitlines(keepends=True) if not line.startswith(f"{SECOND}\t"))
        )
    elif problem in ("unbound_weapon", "conflicting_refinement"):
        current = json.loads(bag_file.read_text())
        if problem == "unbound_weapon":
            current["items"][str(FIRST)]["bound"] = False
        else:
            current["refinement"] = {"item_id": FIRST, "material_id": BASE_ITEM, "material_quantity": 1, "min_level": 2}
        bag_file.write_text(json.dumps(current))
    elif problem == "fractional_radius":
        world.write_text(world.read_text().replace("radius = 2.0", "radius = 2.5"))
    elif problem == "missing_bag_data":
        document = tomlkit.parse(maps.read_text())
        del document["scenario"]["inputs"]["bag_data"]
        maps.write_text(document.as_string())
    else:
        output.mkdir()
        (output / "training-bag.toml").write_text("reserved")
    original = bag_file.read_bytes()
    with pytest.raises(SystemExit) as failure:
        run(cli_args(inputs, output))
    assert failure.value.code == 2
    assert message in capsys.readouterr().err
    assert bag_file.read_bytes() == original
    assert not (output / "maps.toml").exists()
    assert not (output / "lab-missions.toml").exists()
    written_bag = output / "training-bag.toml"
    if problem == "existing_output":
        assert written_bag.read_text() == "reserved"
    else:
        assert not written_bag.exists()


def test_first_training_contact_is_read_from_the_mounted_step(workshop_inputs, copy_tables, tmp_path):
    """Reuse the trainer named by the first client step and reject ambiguous paths.

    Args:
        workshop_inputs: Complete workshop scenario with an item-bearing grant.
        copy_tables: Mounted catalog root for the scenario.
        tmp_path: Isolated generated launch directory.
    """
    inputs, _, _ = workshop_inputs
    world = inputs[2]
    world.write_text(world.read_text().replace("npc_data_id = 761\n", ""))
    for source in copy_tables.rglob("MisBase_JD.txt"):
        lines = source.read_text().splitlines()
        source.write_text(
            "\n".join(
                line + "\t" + extension
                for line, extension in zip(
                    lines,
                    (
                        "NextMisID0\tIsClientMis\tMisType\tLogicType",
                        "-1\t0\t2\t3",
                        "300\t0\t2\t5",
                    ),
                    strict=True,
                )
            )
            + "\n300\t3\t300\t-1\t0\t0\t-1\t0\t55\t-1\t-1\t-1\t1\t2\t13\n"
        )
        source.with_name("MisDictionary_JD.txt").write_text("Id\tTarNpcDataID0\n300\t765\n")
    output = tmp_path / "prepared"
    run(cli_args(inputs, output))
    assert read_profile_document(output / "training-bag.toml")["refinement"]["npc_data_id"] == 765
    for source in copy_tables.rglob("MisBase_JD.txt"):
        source.write_text(source.read_text().replace("\t300\t0\t2\t5", "\t-1\t0\t2\t5"))
    with pytest.raises(SystemExit):
        run(cli_args(inputs, tmp_path / "invalid"))
    assert not (tmp_path / "invalid").exists()


def test_authored_second_step_does_not_change_the_first_reward(workshop_inputs, tmp_path):
    """The extra rank requires a separate earned stone without increasing the seed reward."""
    inputs, _, _ = workshop_inputs
    _, _, world, review = inputs
    document = tomlkit.parse(world.read_text())
    document["refinement"]["ladder"] = [{"material_quantity": 1, "min_level": 4}]
    world.write_text(document.as_string())
    reward = (review / "rewards.toml").read_bytes()
    output = tmp_path / "prepared"
    run(cli_args(inputs, output))
    generated = read_profile_document(output / "training-bag.toml")["refinement"]
    assert generated["material_quantity"] == 1
    assert generated["ladder"] == [{"material_quantity": 1, "min_level": 4}]
    assert (review / "rewards.toml").read_bytes() == reward
