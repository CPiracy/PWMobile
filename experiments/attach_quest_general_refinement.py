"""Attach the rank-three lesson after the chosen private trial."""

import argparse
import json
from pathlib import Path

import tomlkit
from attach_quest_attuned import native_bonus
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_progression_levels import publish_profiles
from audit_mission_limits import load_tables
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.global_missions import parse_missions

LESSON = 515
TRIAL = 474
WORKSHOP_LESSON = 1967
RANK = 3


def lesson_rewards(apk, schema):
    """Check the hidden trial receipt and the source material cost of the new rank."""
    names = ("MisBase", "MisBonus", "MisLimit", "RefineInfoNew")
    tables = {name: rows for name, (rows, _) in load_tables(apk, schema, names).items()}
    record = tables["MisBase"][LESSON]
    limit = tables["MisLimit"][record["m_LimitID"]]
    if (
        [item for item in limit["m_PreMisIDOr"] if item > 0] != [TRIAL]
        or record["m_AutoAcceptTrigerType"] != 3
        or tables["RefineInfoNew"][RANK]["m_CostItemNum"] != 1
    ):
        raise ValueError("The source refinement lesson no longer matches the known trial")
    return native_bonus(LESSON, tables, award_experience=True)


def attach_lesson(bag, world, prior, awards):
    """Extend eligible equipment to rank three at the established workshop."""
    trial, workshop = prior[TRIAL], prior[WORKSHOP_LESSON]
    if (
        LESSON in prior
        or trial.copy_scene is None
        or not trial.copy_scene.defeat_targets
        or workshop.refine_gear is None
    ):
        raise ValueError("The private trial and established workshop must be mounted first")
    rule = bag["refinement"]
    eligible = list(rule["item_ids"])
    common = list(rule.get("ladder", ()))
    extras = rule["extra_ladder_by_item"]
    minimum = common[-1]["min_level"] if common else rule["min_level"]
    for item in eligible:
        item_key = str(item)
        existing = list(extras.get(item_key, ()))
        missing = RANK - 1 - len(common) - len(existing)
        if missing > 0:
            extras[item_key] = [
                *existing,
                *({"material_quantity": 1, "min_level": minimum} for _ in range(missing)),
            ]
    npc = workshop.npc
    row = {
        "scene_class": workshop.scene_class,
        "mission_id": LESSON,
        "prerequisite_id": TRIAL,
        "npc": {
            "data_id": npc.data_id,
            "position": list(npc.area.position),
            "radius": npc.area.radius,
        },
        "action": {"refine_gear": {"item_ids": eligible, "level": RANK, "require_inputs": True}},
        **awards,
    }
    world["scenario"]["profiles"]["quest"].extend(tomlkit.item(toml_values([row])))
    return eligible


@cache_catalog_reads()
def attach(configs, apk, schema, world_output, bag_output):
    """Publish the lesson and its equipment ranks beside the existing workshop profile."""
    owner = configs[0]
    if world_output == bag_output or any(
        path in configs or path.exists() or path.parent != owner.parent for path in (world_output, bag_output)
    ):
        raise ValueError("The refinement lesson needs new sibling profile outputs")
    _, _, options = load_profile(configs)
    prior = parse_missions(options["quest"])
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = world["scenario"]["profiles"]
    bag_input = owner.parent / profiles["bag"]
    bag = tomlkit.parse(bag_input.read_text(encoding="utf-8-sig"))
    eligible = attach_lesson(bag, world, prior, lesson_rewards(apk, schema.read_text(encoding="utf-8-sig")))
    with staged_toml(bag_input, bag) as staged_bag:
        profiles["bag"] = staged_bag.name
        with staged_toml(owner, world) as staged_world:
            _, _, resolved = load_profile([staged_world, *configs[1:]])
            after = parse_missions(resolved["quest"])
            if after.keys() - prior.keys() != {LESSON} or any(after[key] != prior[key] for key in prior):
                raise ValueError("The new refinement lesson changed another mission")
            if min(len(resolved["bag"].refinement.steps_for(item)) for item in eligible) < RANK:
                raise ValueError("The workshop cannot refine every selected item to the required rank")
        profiles["bag"] = bag_output.name
        with staged_toml(owner, world) as staged_world:
            publish_profiles(((staged_world, world_output), (staged_bag, bag_output)))
    return {
        "base": len(prior),
        "added": [LESSON],
        "loaded": len(after),
        "eligible_items": len(eligible),
    }


def main(argv=None):
    """Compose the additional refinement lesson over the ring workshop."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    for name in ("apk", "schema", "world-output", "bag-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        args.apk,
        args.schema,
        args.world_output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
