"""Attach the worn ring objective and its two supply routes to the mounted story."""

import argparse
import json
from pathlib import Path

import tomlkit
from acceptance_navigation import route_to
from attach_quest_attuned import native_bonus
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_progression_levels import publish_profiles
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_links
from pwm.config.profile_fields import Id
from pwm.game.global_equipment import RING_SLOTS
from pwm.game.global_missions import MissionArea, parse_missions
from pwm.game.global_shop import OFFER_INDICES, parse_shop


class RingRefinement(Model):
    """The native quest, worn slots, and authored workshop supplies and prices."""

    mission: Id
    visit: Id
    trial: Id
    ring: Id
    ring_slot: Id
    profession_ring_slot: Id
    material: Id
    level: Id
    minimum_level: Id
    workshop_scene: Id
    workshop_actor: Id
    ring_price: Id
    material_price: Id


def source_awards(policy, root, apk, schema, professions):
    """Verify native quest ancestry, ring types and the first four material costs."""
    names = (
        "MisBase",
        "MisBonus",
        "MisLimit",
        "CommonItem",
        "EquipAttr",
        "RefineInfoNew",
        "RefineLevel",
    )
    tables = {name: rows for name, (rows, _) in load_tables(apk, schema, names).items()}
    links = read_mission_links(root)
    base = tables["MisBase"][policy.mission]
    limit = tables["MisLimit"][base["m_LimitID"]]
    if (
        {policy.ring_slot, policy.profession_ring_slot} != RING_SLOTS
        or links[policy.mission] != (False, {}, (12, 13))
        or links[policy.visit][1].get("NextMisID1") != policy.mission
        or [key for key in limit["m_PreMisIDOr"] if key > 0] != [policy.visit]
        or any(tables["RefineInfoNew"][rank]["m_CostItemNum"] != 1 for rank in range(1, policy.level + 1))
    ):
        raise ValueError("The source ring quest and refinement costs did not agree")
    award = native_bonus(policy.visit, tables, award_experience=False)
    if award.get("items") != [{"item_id": policy.material, "quantity": 2}]:
        raise ValueError("The visit must award the original two workshop materials")
    trial = tables["MisBase"][policy.trial]
    bonus = tables["MisBonus"][trial["m_BonusID"]]
    rings = {profession: bonus["m_ProItemID"][profession] for profession in professions}
    for profession, key in [(-1, policy.ring), *rings.items()]:
        item = tables["CommonItem"][key]
        equipment = tables["EquipAttr"][key]
        native_rank = equipment["m_RefineId"][max(0, profession)]
        if (
            (item["m_ClassID"], item["m_SubClassID"], item["m_ThirdClassID"]) != (1, 3, 1)
            or item["m_MaxStackSize"] != 1
            or item["m_ProfessionRequire"] not in (-1, profession)
            or tables["RefineLevel"][native_rank]["m_MaxLevel"] < policy.level
            or (profession >= 0 and bonus["m_ProNum"][profession] != 1)
        ):
            raise ValueError(f"Catalog item {key} cannot serve as this ring reward")
    return rings, native_bonus(policy.mission, tables, award_experience=True)


def workshop_stock(existing, supplies):
    """Allocate permitted indices from the fully mounted vendor catalog."""
    items = {offer.item_id for offer in existing.values()}
    missing = [(item, price) for item, price in supplies if item not in items]
    unused = sorted(set(map(int, OFFER_INDICES)) - existing.keys(), reverse=True)
    if len(unused) < len(missing):
        raise ValueError("No workshop offer slots are available for the ring supplies")
    return {
        str(index): {"id": item, "quantity": 1, "currency": 0, "price": price}
        for index, (item, price) in zip(unused, missing)
    }


def attach_ring_supplies(policy, world, bag, vendor, rings, awards, contact):
    """Restore the trial rings, supply the visit and expose repeatable workshop stock."""
    profiles = world["scenario"]["profiles"]
    quests = profiles["quest"]
    trial = next(quest for quest in quests if quest["mission_id"] == policy.trial)
    visit = next(quest for quest in quests if quest["mission_id"] == policy.visit)
    if trial.get("profession_items") or visit.get("items"):
        raise ValueError("The trial or the visit already defines supplying rewards")
    trial["profession_items"] = {str(profession): item for profession, item in rings.items()}
    visit["items"] = [
        {"item_id": policy.ring, "quantity": 1},
        {"item_id": policy.material, "quantity": policy.level},
    ]
    ring_slots = {policy.ring: policy.ring_slot} | dict.fromkeys(rings.values(), policy.profession_ring_slot)
    for item, slot in ring_slots.items():
        if str(item) in bag["items"]:
            raise ValueError(f"Ring {item} already has independently authored equipment rules")
        bag["items"][str(item)] = {"bound": True, "equipment_slot": slot}
    rule = bag["refinement"]
    shared_ranks = 1 + len(rule.get("ladder", ()))
    if rule["material_id"] != policy.material or shared_ranks >= policy.level or "item_ids" not in rule:
        raise ValueError("Expected the earlier shared weapon refinement steps")
    rule["item_ids"].extend(ring_slots)
    for item in ring_slots:
        rule.setdefault("extra_ladder_by_item", {})[str(item)] = [
            {"material_quantity": 1, "min_level": policy.minimum_level} for _ in range(policy.level - shared_ranks)
        ]
    if vendor.scene_class != policy.workshop_scene or vendor.npc_data_id != contact["data_id"]:
        raise ValueError("The fallback stock must belong to the same mounted workshop")
    offers = world.setdefault("economy", {}).setdefault("shop", {})
    offers.update(
        workshop_stock(
            vendor.catalogs[vendor.shop_id],
            (
                (policy.ring, policy.ring_price),
                (policy.material, policy.material_price),
            ),
        )
    )
    row = {
        "mission_id": policy.mission,
        "scene_class": policy.workshop_scene,
        "npc": contact,
        "prerequisite_id": policy.visit,
        "action": {
            "refine_gear": {
                "item_ids": sorted(ring_slots),
                "equipped_slots": [policy.ring_slot, policy.profession_ring_slot],
                "level": policy.level,
                "require_inputs": True,
            }
        },
        **awards,
    }
    quests.extend(tomlkit.item(toml_values([row])))


@cache_catalog_reads()
def attach(configs, policy, apk, schema, world_output, bag_output):
    """Publish the quest, equipment selection and existing workshop's additional stock."""
    owner = configs[0]
    outputs = (world_output, bag_output)
    if world_output == bag_output or any(
        path in configs or path.exists() or path.parent != owner.parent for path in outputs
    ):
        raise ValueError("Use unused sibling outputs for the workshop world and bag")
    settings, primary, options = load_profile(configs)
    professions = sorted({job for job, _ in options["creation_models"]})
    rings, awards = source_awards(
        policy,
        Path(settings["game_profession_cdn_root"]),
        apk,
        schema.read_text(encoding="utf-8-sig"),
        professions,
    )
    previous = parse_missions(options["quest"])
    if (
        policy.mission in previous
        or previous[policy.visit].arrival_scene is None
        or previous[policy.trial].copy_scene is None
    ):
        raise ValueError("The equipped ring lesson requires the earlier trial and return visit")
    scene = next(scene for scene in (primary, *options["extra_scenes"]) if scene.class_id == policy.workshop_scene)
    actor = next(npc for npc in scene.npcs if npc.server_id == policy.workshop_actor and npc.force in (0, 1))
    route_to(scene, scene.spawn, MissionArea(actor.position, 0.8), dry_only=True)
    contact = {
        "data_id": actor.data_id,
        "position": list(actor.position),
        "radius": 0.8,
    }
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    bag_input = owner.parent / world["scenario"]["profiles"]["bag"]
    bag = tomlkit.parse(bag_input.read_text(encoding="utf-8-sig"))
    vendor = parse_shop(
        options["shop"],
        options["bag"],
        offers=ConfigFiles.load(configs).model.economy.shop,
    )
    attach_ring_supplies(policy, world, bag, vendor, rings, awards, contact)
    with staged_toml(bag_input, bag) as staged_bag:
        world["scenario"]["profiles"]["bag"] = staged_bag.name
        with staged_toml(owner, world) as staged_world:
            updated = [staged_world, *configs[1:]]
            _, _, resolved = load_profile(updated)
            stocked = parse_shop(
                resolved["shop"],
                resolved["bag"],
                offers=ConfigFiles.load(updated).model.economy.shop,
            )
            if not {policy.ring, policy.material} <= {
                offer.item_id for offer in stocked.catalogs[stocked.shop_id].values()
            }:
                raise ValueError("The supplies are unavailable at the workshop")
            after = parse_missions(resolved["quest"])
            if after.keys() - previous.keys() != {policy.mission} or any(
                after[key] != value for key, value in previous.items() if key not in (policy.visit, policy.trial)
            ):
                raise ValueError("The ring lesson changed an unrelated mission")
            if after[policy.trial].profession_items != {str(key): item for key, item in rings.items()} or dict(
                after[policy.visit].items
            ) != {
                policy.ring: 1,
                policy.material: policy.level,
            }:
                raise ValueError("The ring and workshop material rewards are missing")
        world["scenario"]["profiles"]["bag"] = bag_output.name
        with staged_toml(owner, world) as staged_world:
            publish_profiles(((staged_world, world_output), (staged_bag, bag_output)))
    return {
        "base": len(previous),
        "added": [policy.mission],
        "loaded": len(after),
        "eligible_rings": 1 + len(set(rings.values())),
    }


def main(argv=None):
    """Compose the worn ring lesson over the earlier workshop and its existing visit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    for name in ("pack", "apk", "schema", "world-output", "bag-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        RingRefinement.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
