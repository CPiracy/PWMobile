"""Mount the Paperclip lesson after the real recurring trade routes."""

import argparse
import json
import os
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_growth import native_rewards, objective, quest_row
from attach_quest_supplies import place_followups
from audit_mission_limits import load_tables
from prepare_quest_world import reference, relocate_document
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_contacts
from pwm.config.world import read_quest_profile
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import parse_missions, validate_mission_rewards

LESSON = 7321
MOPEY_LEE = 3400
PARENT = 297


def native_reward(root, apk, schema):
    """Verify the Global prerequisite, recipient and exact tutorial reward."""
    tables = {
        name: rows
        for name, (rows, _) in load_tables(
            apk, schema.read_text(encoding="utf-8-sig"), ("MisBase", "MisLimit", "MisBonus")
        ).items()
    }
    row = tables["MisBase"][LESSON]
    limit = tables["MisLimit"][row["m_LimitID"]]
    contact = read_mission_contacts(root, {LESSON})[LESSON]
    reward = native_rewards(tables["MisBonus"][row["m_BonusID"]])
    if (
        (row["m_IsClientMis"], row["m_MisType"], row["m_LogicType"], limit["m_LowLevel"]) != (0, 12, 13, 26)
        or [key for key in limit["m_PreMisIDOr"] if key > 0] != [PARENT]
        or (int(contact["ComitNpcSceneID"]), int(contact["ComitNpcDataID"])) != (6, MOPEY_LEE)
        or reward != {"items": [{"item_id": 863, "quantity": 1}]}
    ):
        raise ValueError("The Global Paperclip training definition changed")
    return reward


def mount(configs, apk, schema, output, bag_output):
    """Write the reviewed lesson and verify the resulting world and bag."""
    if len({output, bag_output, *configs}) != len(configs) + 2 or any(path.exists() for path in (output, bag_output)):
        raise ValueError("Choose distinct unused output paths")
    launch, start, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    if any(path.is_relative_to(root) for path in (output, bag_output)):
        raise ValueError("Write new profiles outside the mounted resource tree")
    before = parse_missions(options["quest"])
    office = options.get("mission_trade")
    if office is None or PARENT not in before or LESSON in before:
        raise ValueError("Paperclip training needs the installed trade rotation and Dusk predecessor")
    givers = [variant.steps[0].giver for variant in office.variants]
    giver = givers[0]
    if (
        any(contact != giver for contact in givers)
        or (giver.scene_id, giver.npc_id) != (6, MOPEY_LEE)
        or any(len(variant.steps) != 10 or variant.steps[-1].next_mission_id is not None for variant in office.variants)
    ):
        raise ValueError("Every Paperclip route must start at Mopey Lee and pay ten steps")
    scene = next(scene for scene in (start, *options["extra_scenes"]) if scene.class_id == giver.scene_id)
    matches = [
        actor
        for actor in scene.npcs
        if actor.data_id == MOPEY_LEE and actor.force == 1 and actor.position == tuple(giver.position)
    ]
    if len(matches) != 1:
        raise ValueError("Use the existing checked Paperclip contact")
    reward = native_reward(root, apk, schema)
    contact = {"position": giver.position, "radius": giver.radius, "data_id": giver.npc_id}
    quest = quest_row(LESSON, 6, contact, PARENT, reward, objective("finish_trade_cycle", 10), access={"min_level": 26})
    base = read_quest_profile(launch["game_quest"])
    document = relocate_document(configs[0], output.parent, arguments=launch)
    profiles = document["scenario"]["profiles"]
    profiles["quest"] = toml_values(place_followups(base, [quest], {}))
    profiles["bag"] = reference(bag_output, output.parent)
    bag = tomlkit.parse(Path(launch["game_bag"]).read_text(encoding="utf-8-sig"))
    localized_rows(root, "CommonItem", {863}, ("MaxStackSize",), canonical_integers=True)
    bag["items"].setdefault("863", {"bound": True})
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        staging = cleanup.enter_context(staged_toml(output, document))
        _, _, combined = load_profile([staging, *configs[1:]])
        after = parse_missions(combined["quest"])
        if after.keys() - before.keys() != {LESSON} or any(after.get(key) != row for key, row in before.items()):
            raise ValueError("The Paperclip lesson changed unrelated quests")
        validate_mission_rewards({LESSON: after[LESSON]}, parse_bag(combined["bag"]))
        if os.name == "nt":
            staging.rename(output)
        else:
            output.hardlink_to(staging)
        cleanup.pop_all()
        staging.unlink(missing_ok=True)
    return {"base": len(before), "loaded": len(after), "added": [LESSON]}


@cache_catalog_reads()
def main(argv=None):
    """Compose the Paperclip training report against the active rotation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    for option in ("apk", "schema", "output", "bag-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            mount(
                [path.resolve() for path in args.config],
                args.apk,
                args.schema,
                args.output.resolve(),
                args.bag_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
