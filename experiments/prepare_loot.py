"""Apply estimated loot bands and explicit pool overrides to a combat profile."""

import argparse
import csv
import json
from pathlib import Path

from pwm.config.base import read_json_profile
from pwm.game.global_combat import VictoryDropPool
from pwm.game.global_game import load_scene


def read_models(stream):
    """Index the normal pool, type and level of each numeric NPC row."""
    models = {}
    for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
        if not row["Id"].isdecimal():
            continue
        model = int(row["Id"])
        if model in models:
            raise ValueError(f"Duplicate NPC model {model}")
        models[model] = (int(row["DropItemNormalId"]), int(row["NpcType"]), int(row["Level"]))
    return models


def shared_pools(rules):
    """Expand disjoint groups before applying individual pool overrides."""
    pools = {}
    for group in rules.get("groups", []):
        VictoryDropPool.parse(group["pool"])
        if not group["ids"]:
            raise ValueError("Unreferenced loot group")
        for pool in group["ids"]:
            if type(pool) is not int or pool <= 0:
                raise ValueError(f"Invalid shared loot pool {pool}")
            if str(pool) in pools:
                raise ValueError(f"Duplicate shared loot pool {pool}")
            pools[str(pool)] = group["pool"]
    pools.update(rules.get("overrides", {}))
    return pools


def bounty_rewards(rows):
    """Select reviewed final-blow poster tiers for individual loot scenes."""
    rewards = {}
    for key, poster in ((1, 1255), (3, 1256), (5, 1257), (7, 1258)):
        if key not in rows:
            continue
        row = rows[key]
        npc, level = row["m_NpcID"], row["m_PlayerMinPerformLevel"]
        if npc in rewards or npc <= 0 or level <= 0 or poster not in row["m_RewardItem"]:
            raise ValueError(f"Unexpected bounty reward at row {key}")
        rewards[npc] = (poster, level)
    return rewards


def generate(combat, scenes, models, rules, *, bounties=None):
    """Return a combat profile with shared pools for independent respawning targets.

    Explicit rewards take precedence. An ambiguous estimate for a shared list
    requires a pool override so target ordering cannot affect the result.
    """
    npcs = {(scene_id, npc.server_id): npc.data_id
            for scene_id, scene in scenes.items() for npc in scene.npcs}
    pools = dict(combat.get("victory_drop_pools", {}))
    overrides = shared_pools(rules)
    bands = {int(kind): {int(level): pool for level, pool in tiers.items()}
             for kind, tiers in rules.get("bands", {}).items()}
    targets = []
    for source in combat["targets"]:
        target = source.copy()
        targets.append(target)
        if "shared_respawn_ms" not in target or any(k.startswith("victory_drop") for k in target):
            continue
        key = target["scene_class"], target["server_id"]
        if key not in npcs or npcs[key] not in models:
            raise ValueError(f"Unknown target {key} or NPC model {npcs.get(key)}")
        pool_id, kind, level = models[npcs[key]]
        if bounties and npcs[key] in bounties:
            if pool_id > 0 or scenes[key[0]].party_ground_loot:
                raise ValueError(f"Expected a solo bounty without an ordinary pool for {key}")
            poster, threshold = bounties[npcs[key]]
            target["victory_drop"] = {"item_id": poster, "quantity": 1}
            target["min_solo_drop_level"] = threshold
            continue
        boss_key = str(npcs[key])
        if boss_key in rules.get("boss_pools", {}):
            pool_id = rules["boss_pools"][boss_key]
            if type(pool_id) is not int or pool_id <= 0 or str(pool_id) not in overrides:
                raise ValueError(f"Invalid or missing boss pool {pool_id}")
        if pool_id <= 0:
            continue
        name = str(pool_id)
        definition = overrides.get(name)
        if definition is None:
            tiers = bands.get(kind, {})
            lower = max((minimum for minimum in tiers if minimum <= level), default=None)
            if lower is None:
                raise ValueError(f"No loot band for pool {name}, type {kind}, level {level}")
            definition = tiers[lower]
        VictoryDropPool.parse(definition)
        if pools.setdefault(name, definition) != definition:
            raise ValueError(f"Conflicting definitions for pool {name}, supply a consistent override")
        target["victory_drop_pool_id"] = pool_id
    return combat | {"targets": targets, "victory_drop_pools": pools}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("combat", "rules", "npc-table", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--scene", type=Path, required=True, action="append")
    parser.add_argument("--bounty-apk", type=Path, help="Local JD APK for solo final-hit poster rewards")
    parser.add_argument("--bounty-schema", type=Path, help="Local table schema for the same client")
    args = parser.parse_args()
    if bool(args.bounty_apk) != bool(args.bounty_schema):
        parser.error("--bounty-apk and --bounty-schema must be supplied together")
    bounties = None
    if args.bounty_apk:
        from zipfile import ZipFile
        import UnityPy
        from inspect_dungeon_catalog import read_table
        from probe_resources import BUNDLE_PATH

        with ZipFile(args.bounty_apk) as apk:
            archive = UnityPy.load(apk.read(BUNDLE_PATH))
        schema = args.bounty_schema.read_text(encoding="utf-8-sig")
        bounties = bounty_rewards(read_table(archive, schema, "BountyHunterRefresh", "JD")[0])
    scenes = {}
    for path in args.scene:
        scene = load_scene(path)
        if scene.class_id in scenes:
            parser.error(f"Duplicate scene {scene.class_id}")
        scenes[scene.class_id] = scene
    with args.npc_table.open(encoding="utf-8-sig", newline="") as stream:
        models = read_models(stream)
    try:
        result = generate(
            read_json_profile(args.combat), scenes, models, read_json_profile(args.rules), bounties=bounties
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
