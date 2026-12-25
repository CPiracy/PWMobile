"""Compile powered personal victories and a recovery lesson in a mounted world."""

import argparse
import json
import tomllib
from pathlib import Path

import tomlkit
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, build_encounters, staged_toml
from attach_quest_dialogues import attach_quests, load_profile
from pwm.config.documents import ConfigFiles
from pwm.game.global_combat import parse_combat
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_missions import parse_mission, parse_missions, validate_item_operation_sources


def build_recovery(rule, parent):
    """Use the powered victory's report contact for the subsequent treatment.

    Args:
        rule: Authored injury, restorative and payout for the recovery.
        parent: Compiled personal victory that enables the recovery.

    Returns:
        A native mission row bound to the victory's public contact.

    Raises:
        ValueError: The recovery would move away from its report contact's scene.
    """
    if rule["scene_class"] != parent["scene_class"]:
        raise ValueError("An empowered recovery must follow a local victory")
    item_id = rule["item_id"]
    return {
        "mission_id": rule["mission_id"],
        "scene_class": rule["scene_class"],
        "npc": parent["turn_in_npc"],
        "prerequisite_id": parent["mission_id"],
        "experience": rule["experience"],
        "silver": rule["silver"],
        "action": {
            "item_operation": {
                "kind": "heal",
                "item_id": item_id,
                "source_id": item_id,
                "scene_class": rule["scene_class"],
                "count": 1,
                "issue_at_accept": True,
                "entry_injury": rule["injury"],
            },
        },
    }


def attach_power(config, policy, output, combat_output, bag_output):
    """Write new launch companions after validating the power chain.

    Args:
        config: Existing launch documents in load order, starting with the map.
        policy: Contacts, encounters, combo and recovery definition.
        output: New map and quest launch document.
        combat_output: New combat companion retaining the old targets.
        bag_output: New backpack companion supplying the restorative.

    Returns:
        Mission counts and the mounted actors for the new victories.

    Raises:
        ValueError: A source, output or resulting mission is invalid.
    """
    owner = config[0]
    combat_owner = ConfigFiles.load(config).owners[COMBAT_OWNER]
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = world["scenario"]["profiles"]
    bag_link = Path(profiles["bag"])
    bag_owner = (owner.parent / bag_link).resolve()
    if combat_owner == owner or any(
        dst.parent != src.parent
        for dst, src in zip((output, combat_output, bag_output), (owner, combat_owner, bag_owner), strict=True)
    ):
        raise ValueError("Each output must be beside its input")
    outputs = {output, combat_output, bag_output}
    if len(outputs) != 3 or any(path.exists() for path in outputs):
        raise ValueError("Use three distinct new outputs")
    settings, primary, options = load_profile(config)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    before = parse_missions(options["quest"])
    rows, actors, targets, bindings = build_encounters(policy, scenes, before)
    if any(row["action"]["loot"]["count"] != 1 for row in rows):
        raise ValueError("A powered encounter requires one opponent")
    quests = {row["mission_id"]: row for row in rows}
    for target in targets:
        target["power_combo"] = policy["power_combo"]
    recovery = policy["recovery"]
    rows.append(build_recovery(recovery, quests[recovery["prerequisite_id"]]))
    append_scene_actors(world, actors)
    profiles["bag"] = (bag_link.parent / bag_output.name).as_posix()
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    combat_profile = combat["scenario"]["profiles"]["combat"]
    combat_profile["targets"].extend(targets)
    bag = tomlkit.parse(bag_owner.read_text(encoding="utf-8-sig"))
    item_key = str(recovery["item_id"])
    if item_key in bag["items"] and bag["items"][item_key] != policy["restorative"]:
        raise ValueError("Recovery would replace an existing backpack item")
    bag["items"][item_key] = policy["restorative"]
    restorative = backpack_from_tables(
        settings["game_bag_data"], {"slots": 1, "items": {item_key: policy["restorative"]}}
    )
    created = []
    try:
        with staged_toml(owner, world) as map_temp:
            for source, target in ((combat, combat_output), (bag, bag_output)):
                with target.open("xb") as stream:
                    created.append(target)
                    stream.write(tomlkit.dumps(source).encode("utf-8"))
            mapped = {owner: map_temp, combat_owner: combat_output}
            edited = [mapped.get(path, path) for path in config]

            def build(staged_scenes, previous):
                """Verify the new targets and recovery item against the staged world."""
                if before != previous:
                    raise ValueError("The prepared companions changed an existing mission")
                missions = before | {row["mission_id"]: parse_mission(row, None) for row in rows}
                _, target_rules, _ = parse_combat(combat_profile.unwrap(), staged_scenes, missions)
                validate_item_operation_sources(
                    {rows[-1]["mission_id"]: missions[rows[-1]["mission_id"]]},
                    staged_scenes,
                    None,
                    None,
                    target_rules,
                    bag=restorative,
                )
                return rows

            report = attach_quests(
                edited, output, build, "Includes the powered victories and recovery.", with_previous=True
            )
            created.append(output)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return report | {"opponents": len(targets), "bindings": bindings}


def main():
    """Write new power quest, combat and bag launch companions."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    for name in ("pack", "output", "combat-output", "bag-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_power(
        [path.resolve() for path in args.config],
        policy,
        args.output.resolve(),
        args.combat_output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
