"""Install native character growth quests on an independent Global profile."""

import argparse
import json
import os
from collections import defaultdict
from contextlib import ExitStack
from math import ceil
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_exorcism import pickup_step
from attach_quest_homestead import native_rewards
from attach_quest_middle_reports import public_destinations
from attach_quest_supplies import place_followups
from audit_mission_limits import load_tables
from prepare_quest_world import reference, relocate_document
from pwm.config.base import read_profile_document
from pwm.config.class_training import ClassTraining
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_contacts
from pwm.config.world import read_quest_profile
from pwm.game.global_eidolons import parse as parse_companions
from pwm.game.global_game import SceneNpc, parse_scene
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import (
    MissionArea,
    parse_mission,
    parse_missions,
    register_copy_route,
    validate_mission_rewards,
)
from pwm.game.global_sacred_books import parse_sacred_books
from quest_g3_spirit import episode_ground

CONFIG = Path(__file__).resolve().parents[1] / "prototype/config/acceptance"
GROWTH = {510, 703, 813, 1991, 1993, 1994, 3246, 3377, 5123, 7732, 7733}
TRAINING = {1991: 10, 1993: 25, 1994: 35}
ROWS = {
    # Mission type, logic type, client flag, low level, OR prerequisites.
    510: (12, 13, 0, 1, (522,)),
    522: (12, 3, 1, 30, ()),
    703: (12, 8, 0, 59, ()),
    812: (2, 14, 1, 1, (811,)),
    813: (2, 8, 0, 1, (812,)),
    814: (2, 8, 0, 1, (813, 1879)),
    1991: (12, 13, 0, 1, (1995,)),
    1992: (12, 3, 0, 1, (1991,)),
    1993: (12, 13, 0, 79, ()),
    1994: (12, 13, 0, 99, ()),
    1995: (12, 3, 0, 59, ()),
    3246: (3, 7, 0, 100, (3245,)),
    3377: (3, 3, 0, 185, ()),
    5123: (5, 30, 0, 79, (5124,)),
    7731: (12, 3, 1, 55, (1956,)),
    7732: (12, 13, 0, 1, (7733,)),
    7733: (12, 13, 0, 1, (7731,)),
}


def verify_native(tables, pack):
    """Check original prerequisites, ranks, source items and reward records."""
    rewards = {}
    for key, shape in ROWS.items():
        row = tables["MisBase"][key]
        gate = tables["MisLimit"][row["m_LimitID"]]
        view = (row["m_MisType"], row["m_LogicType"], row["m_IsClientMis"], gate["m_LowLevel"])
        if (*view, tuple(item for item in gate["m_PreMisIDOr"] if item > 0)) != shape:
            raise ValueError(f"Native growth quest {key} has a different rule")
        rewards[key] = native_rewards(tables["MisBonus"][row["m_BonusID"]])
    realm_gate = tables["MisLimit"][3377]
    book, companion, stone = (pack[key] for key in ("book", "companion", "recovery"))
    egg = tables["UsableItem"][companion["egg_item"]]
    action = tables["MisAction"][8120]
    if (
        [key for key in realm_gate["m_PreMisIDAnd"] if key > 0] != [3349, 3362]
        or tables["MisBase"][7732]["m_AutoAccept"] != 1
        or tables["TianshuBase"][book["id"]]["m_CommonItemID"] != book["item_id"]
        or (egg["m_ScriptId"], egg["m_UseParamA"]) != (259, companion["species"])
        or companion["species"] not in tables["EidolonBase"]
        or tables["UsableItem"][stone["stone"]]["m_ScriptId"] != 201
        or tables["MisLevelUp"][7030]["m_MisTraceType"] != 0
        or tables["MisLevelUp"][8130]["m_MisTraceType"] != 1
        or action["m_ActionIdPlayer"] != stone["action_id"]
        or action["m_ActionTime"] != stone["seconds"]
        or action["m_TarPosRadius"] != stone["radius"]
        or any(action[f"m_TarPos{axis}"] != value for axis, value in zip("XYZ", stone["position"], strict=True))
        or tables["MisBase"][7731]["m_NextMisID"][0] != 7733
    ):
        raise ValueError("Changed native item, promotion, recovery or milestone data")
    for key, item in ((522, companion["egg_item"]), (812, stone["stone"]), (7731, book["item_id"])):
        if rewards[key]["items"] != [{"item_id": item, "quantity": 1}]:
            raise ValueError(f"Native predecessor {key} has a different supply")
    return rewards


def class_training(tables, specs, professions, installed):
    """Convert native rank rows to the mounted world's reviewed currency scale."""
    rows = []
    for key, skill in tables["SkillClass"].items():
        profession = skill["m_Profession"]
        if (
            profession not in professions
            or skill["m_MaxLevel"] <= 1
            or not skill["m_CanAddPoint"]
            or not skill["m_CanUnlock"]
            or skill["m_UnlockItemId"] > 0
        ):
            continue
        variants = sorted({base for base in skill["m_TransSkillBaseId"] if base > 0})
        unlock = skill["m_UnlockMisId"]
        prices = []
        for rank in range(1, min(skill["m_MaxLevel"], specs["max_rank"]) + 1):
            native = tables["SkillClassLevelUp"][key * 1000 + rank]
            if (native["m_SkillClasId"], native["m_SkillClassLevel"]) != (key, rank):
                raise ValueError(f"Native class rank {key}/{rank} is mismatched")
            prices.append(
                {
                    "silver": ceil(max(0, native["m_NeedSilverCoin"]) / specs["silver_divisor"]),
                    "spirit": ceil(max(0, native["m_NeedSkillSoul"]) / specs["spirit_divisor"]),
                    "minimum_level": max(0, native["m_NeedMinLevel"]),
                    "known_count": max(0, native["m_NeedLimitSkillNum"]),
                    "known_rank": max(0, native["m_NeedLimitSkillLevel"]),
                }
            )
        rule = {"class_id": key, "profession": profession, "variants": variants, "ranks": prices}
        if unlock > 0:
            rule["prerequisite"] = unlock if unlock in installed else specs["fallback_unlock"]
        rows.append(rule)
    result = ClassTraining.model_validate({"skills": rows})
    groups = defaultdict(list)
    for rule in result.skills:
        groups[rule.profession].append(rule)
    if set(groups) != professions:
        raise ValueError("Some installed professions lack trainable native classes")
    for profession, skills in groups.items():
        for skill in skills:
            for price in skill.ranks:
                if price.known_count > sum(len(peer.ranks) >= price.known_rank for peer in skills):
                    raise ValueError(f"Unreachable class skill prerequisite for profession {profession}")
    return result.model_dump(exclude_none=True)


def checked_contacts(root, scenes, tables, pack, start):
    """Mount only checked native actors and expose their committed quest contacts."""
    specs = pack["actors"]
    ids = {spec["data_id"] for spec in specs.values()}
    attrs = localized_rows(root, "NpcAttr", ids, ("Level", "ForceId", "DialogRadius"))
    dictionary = read_mission_contacts(
        root, {spec["dictionary_mission"] for spec in specs.values() if "dictionary_mission" in spec}
    )
    reachable = public_destinations(scenes, start)
    actors, contacts = defaultdict(list), {}
    with cache_route_searches():
        for name, spec in specs.items():
            scene = scenes[spec["scene"]]
            data_id = spec["data_id"]
            native_position = spec["position"]
            if "scene_npc_id" in spec:
                native = tables["SceneNpc"][spec["scene_npc_id"]]
                if (native["m_SceneID"], native["m_DataID"]) != (scene.class_id, data_id) or any(
                    native[f"m_Pos{axis}"] != value for axis, value in zip("XYZ", native_position, strict=True)
                ):
                    raise ValueError(f"Changed native source placement for {name}")
            if "dictionary_mission" in spec:
                native = dictionary[spec["dictionary_mission"]]
                prefix = spec["dictionary_prefix"]
                if (int(native[f"{prefix}NpcSceneID"]), int(native[f"{prefix}NpcDataID"])) != (
                    scene.class_id,
                    data_id,
                ) or any(
                    float(native[f"{prefix}Pos{axis}"]) != value
                    for axis, value in zip("XYZ", native_position, strict=True)
                ):
                    raise ValueError(f"Changed native quest contact for {name}")
            attr = attrs[data_id]
            point = scene.ground.resolve_entry(tuple(spec.get("grounded_position", native_position)))
            radius = float(attr["DialogRadius"])
            existing = [npc for npc in scene.npcs if npc.data_id == data_id or npc.server_id == spec["server_id"]]
            if existing and len(existing) == 1 and not spec["server_id"]:
                server_id = existing[0].server_id
            else:
                server_id = spec["server_id"]
            expected = SceneNpc(server_id, data_id, point, spec.get("level", int(attr["Level"])), int(attr["ForceId"]))
            if (
                expected.force != 1
                or not scene.ground.on_surface(point)
                or scene.ground.in_water(point)
                or existing
                and existing != [expected]
            ):
                raise ValueError(f"Unusable or different growth NPC {name}: {point}, existing {existing}")
            if scene.class_id not in reachable and name != "sigil":
                raise ValueError(f"No public travel route to {scene.class_id}")
            if not existing:
                if not server_id:
                    raise ValueError(f"The mounted guild base must supply {name}")
                actors[scene.class_id].append(expected)
            route_to(scene, scene.spawn, MissionArea(point, radius), dry_only=True, max_positions=40_000)
            contacts[name] = {"data_id": data_id, "position": list(point), "radius": radius}
    return actors, contacts


def quest_row(key, scene, npc, parent, rewards, action, **options):
    """Build one ordinary growth lesson using checked mission and reward data."""
    return dict(mission_id=key, scene_class=scene, npc=npc, prerequisite_id=parent, action=action, **rewards, **options)


def objective(kind, target, **options):
    """Use a committed character state as the sole source of quest completion."""
    return {"character_objective": dict(kind=kind, target=target, **options)}


def alter_parent(row, parent, **options):
    """Replace a prerequisite without carrying the other admission syntax."""
    updated = {key: value for key, value in row.items() if key not in ("prerequisite_id", "prerequisite_any_of")}
    return dict(updated, prerequisite_id=parent) | options


def mount_makeover(root, pack, tables, contacts, professions):
    """Validate the native private scene, entrance and role-compatible costume visuals."""
    stage = pack["makeover"]
    source = pack["actors"]["makeup"]
    entry = tables["MisCopyScene"][32460]
    if (
        (entry["m_SceneID"], entry["m_EnterSceneID"], entry["m_EnterNpcDataID"])
        != (stage["copy_class"], source["scene"], source["data_id"])
        or any(entry[f"m_EnterPos{axis}"] != value for axis, value in zip("XYZ", source["position"], strict=True))
        or tables["CopyScene"][stage["copy_id"]]["m_IsOpen"] != 1
        or localized_rows(root, "SceneClass", {stage["copy_class"]}, ("CopySceneID",))[stage["copy_class"]][
            "CopySceneID"
        ]
        != str(stage["copy_id"])
    ):
        raise ValueError("Charming Smile has a different native copy route")
    for costume in stage["wardrobe"]:
        row = tables["FashionBase"][costume["fashion_id"]]
        variants = {index for value in row.values() if isinstance(value, list) for index in value}
        if (
            -1 in variants
            or not variants
            or any(
                (tables["FashionData"][key]["m_FashionPart"], tables["FashionData"][key]["m_VisualId"])
                != (2, costume["visual_id"])
                for key in variants
            )
        ):
            raise ValueError("The chosen outfit must support all native role models")
    room = episode_ground(root, stage["copy_class"], 2, source["scene"], stage["spawn"])
    attr = localized_rows(root, "NpcAttr", {source["data_id"]}, ("Level", "ForceId", "DialogRadius"))[source["data_id"]]
    actor = {
        "server_id": stage["artist_server_id"],
        "data_id": source["data_id"],
        "position": stage["artist_position"],
        "level": int(attr["Level"]),
        "force": int(attr["ForceId"]),
    }
    room.update(
        personal_copy=True, environment_id=1, exit_to=source["scene"], safe_point_fallback=room["spawn"], npcs=[actor]
    )
    private = parse_scene(room)
    area = MissionArea(tuple(actor["position"]), float(attr["DialogRadius"]))
    route_to(private, private.spawn, area, dry_only=True)
    entry_area = {"position": contacts["makeup"]["position"], "radius": contacts["makeup"]["radius"]}
    action = {
        "copy_scene": {
            "scene_class": room["class_id"],
            "min_level": ROWS[3246][3],
            "professions": sorted(professions),
            "excluded_missions": [],
            "entry_area": entry_area,
            "enter_on_accept": False,
            "return_position": contacts["dahlia"]["position"],
            "events": [
                {
                    "interaction": {"position": actor["position"], "radius": area.radius},
                    "npcs": [actor["server_id"]],
                    "wardrobe": stage["wardrobe"],
                }
            ],
        }
    }
    return room, action


def mount_sigil_training(pack, tables, scene):
    """Author a training defeat for each mounted dummy and use the exact native target."""
    spec = pack["sigil"]
    native = tables["NpcAttr"][spec["dummy_id"]]
    total = tables["MisBase"][5123]["m_LogicID"][0]
    if (
        native["m_ForceId"] != 3
        or len(spec["positions"]) * spec["points_per_defeat"] != total
        or any(
            not scene.ground.on_surface(tuple(pos)) or scene.ground.in_water(tuple(pos)) for pos in spec["positions"]
        )
    ):
        raise ValueError("The Guild Base training does not produce the native Battle Will threshold")
    actors = [
        SceneNpc(spec["first_server_id"] + index, spec["dummy_id"], tuple(pos), native["m_Level"], native["m_ForceId"])
        for index, pos in enumerate(spec["positions"])
    ]
    if {a.server_id for a in actors} & {a.server_id for a in scene.npcs}:
        raise ValueError("Guild Base training targets are already mounted")
    targets = [
        {"scene_class": scene.class_id, "server_id": actor.server_id, "hp": spec["hp"], "requires_mission": 5123}
        for actor in actors
    ]
    action = {
        "loot": {
            "npc_data_id": spec["dummy_id"],
            "count": total,
            "per_defeat": spec["points_per_defeat"],
            "personal_targets": True,
        }
    }
    return actors, targets, action


def growth_rows(base, pack, tables, rewards, contacts, scenes, professions, makeup, sigil):
    """Add the starter and skill lessons while preserving completed legacy grants."""
    before = {row["mission_id"]: row for row in base}
    book = pack["book"]
    companion = pack["companion"]
    recovery = pack["recovery"]
    priest, zephyr = contacts["priest"], contacts["zephyr"]
    city = pack["actors"]["elder"]["scene"]
    alt = recovery["alternate_predecessor"]
    if {811, 814, alt, 1992, 1995, 3349, 3362, book["source_mission"]} - before.keys():
        raise ValueError("The starter growth profile is missing an installed predecessor")
    immediate = {"complete_on_accept": True}
    rows = [
        quest_row(
            522, city, contacts["merchant"], None, rewards[522], immediate, access={"min_level": companion["min_level"]}
        ),
        quest_row(510, city, None, 522, rewards[510], objective("summon_companion", companion["species"])),
        quest_row(
            703,
            pack["promotion"]["scene"],
            None,
            None,
            rewards[703],
            objective("promotion", pack["promotion"]["target"]),
            access={"min_level": ROWS[703][3]},
            can_abandon=True,
        ),
        quest_row(
            7731,
            city,
            contacts["elder"],
            book["source_mission"],
            rewards[7731],
            immediate,
            access={"min_level": book["min_level"]},
        ),
        quest_row(7733, city, None, 7731, rewards[7733], objective("master_book", book["id"]), auto_accept_next=7732),
        quest_row(7732, city, None, 7733, rewards[7732], objective("equip_book", book["id"])),
    ]
    role_proofs = {"all_of": [3349, 3362], "min_level": ROWS[3377][3]}
    bonus = tables["MisBonus"][3377]
    reward_items = {str(key): bonus["m_ProItemID"][key] for key in professions}
    if any(bonus["m_ProNum"][key] != 1 or reward_items[str(key)] <= 0 for key in professions):
        raise ValueError("Every installed profession requires one native milestone reward")
    rows.append(
        quest_row(
            3377,
            pack["actors"]["realm"]["scene"],
            contacts["realm"],
            None,
            rewards[3377],
            immediate,
            access=role_proofs,
            profession_items=reward_items,
        )
    )
    for key, rank in TRAINING.items():
        rows.append(
            quest_row(
                key,
                city,
                zephyr,
                1995 if key == 1991 else None,
                rewards[key],
                objective("class_skill_rank", rank),
                access={"min_level": max(ROWS[key][3], ROWS[1995][3])},
            )
        )
    point = scenes[city].ground.resolve_entry(tuple(recovery.get("grounded_position", recovery["position"])))
    if not scenes[city].ground.on_surface(point) or scenes[city].ground.in_water(point):
        raise ValueError("The recovery action needs a safe grounded position")
    step = pickup_step(
        812,
        city,
        [
            {
                "position": list(point),
                "radius": recovery["radius"],
                "seconds": recovery["seconds"],
                "logic_id": 8120,
            }
        ],
        grant_item=rewards[812]["items"][0],
    )
    rows.append(
        quest_row(
            813,
            city,
            priest,
            811,
            rewards[813],
            objective("ascension", recovery["target"], item_id=recovery["stone"]),
            pickup_prerequisite=step,
            auto_accept_next=814,
        )
    )
    rows.extend(
        (
            quest_row(3246, city, contacts["dahlia"], 3245, rewards[3246], makeup, turn_in_npc=contacts["dahlia"]),
            quest_row(
                5123,
                pack["actors"]["sigil"]["scene"],
                contacts["sigil"],
                5124,
                rewards[5123],
                sigil,
                access={"min_level": ROWS[5123][3]},
            ),
        )
    )
    replacements = {
        3247: alter_parent(before[3247], 3246, legacy_admission={"prerequisite_id": before[3247]["prerequisite_id"]}),
        814: alter_parent(before[814], None, prerequisite_any_of=[813, alt]),
        1995: quest_row(
            1995,
            city,
            zephyr,
            None,
            rewards[1995],
            {"speak": True},
            access={"min_level": ROWS[1995][3]},
            turn_in_npc=zephyr,
        ),
        1992: quest_row(
            1992,
            city,
            zephyr,
            1991,
            rewards[1992],
            {"speak": True},
            turn_in_npc=zephyr,
            legacy_admission={
                "prerequisite_id": before[1992]["prerequisite_id"],
                "turn_in_npc": dict(before[1992]["turn_in_npc"], scene_class=before[1992]["scene_class"]),
            },
        ),
    }
    replacements[814].pop("prerequisite_id")
    return rows, replacements


def assemble(configs, pack, apk, schema, output, bag_output, combat_output):
    """Assemble separate profile files and check effective quest, inventory and native catalog rules."""
    outputs = (output, bag_output, combat_output)
    if len({*outputs, *configs}) != len(configs) + 3 or any(path.exists() for path in outputs):
        raise ValueError("Choose distinct unused world and bag output paths")
    settings, start, options = load_profile(configs)
    root = Path(settings["game_profession_cdn_root"])
    if any(path.is_relative_to(root) for path in outputs):
        raise ValueError("Write profiles outside the mounted resource tree")
    names = (
        "MisBase",
        "MisLimit",
        "MisBonus",
        "MisAction",
        "MisLevelUp",
        "SceneNpc",
        "UsableItem",
        "TianshuBase",
        "EidolonBase",
        "SkillClass",
        "SkillClassLevelUp",
        "MisCopyScene",
        "CopyScene",
        "NpcAttr",
        "FashionBase",
        "FashionData",
    )
    tables = {name: rows for name, (rows, _) in load_tables(apk, schema.read_text(encoding="utf-8-sig"), names).items()}
    rewards = verify_native(tables, pack)
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    professions = {profession for profession, _ in options["creation_models"]}
    document = relocate_document(configs[0], output.parent, arguments=settings)
    actors, contacts = checked_contacts(root, scenes, tables, pack, start.class_id)
    room, makeup = mount_makeover(root, pack, tables, contacts, professions)
    guild_scene = scenes[pack["actors"]["sigil"]["scene"]]
    opponents, targets, sigil = mount_sigil_training(pack, tables, guild_scene)
    actors[guild_scene.class_id].extend(opponents)
    append_scene_actors(document, actors)
    profiles = document["scenario"]["profiles"]
    profiles["extra_scene"].append(toml_values(room))
    before = parse_missions(options["quest"])
    prior = read_quest_profile(settings["game_quest"])
    rows, replacements = growth_rows(prior, pack, tables, rewards, contacts, scenes, professions, makeup, sigil)
    additions = {row["mission_id"] for row in rows}
    if additions & before.keys():
        raise ValueError("Growth quest IDs are already configured")
    for row in (*rows, *replacements.values()):
        try:
            parse_mission(row, None)
        except ValueError as error:
            raise ValueError(f"Invalid growth mission {row['mission_id']}: {error}") from error
    resolved = place_followups(prior, rows, replacements)
    profiles["quest"] = toml_values(resolved)
    profiles["bag"] = reference(bag_output, output.parent)
    profiles["class_training"] = toml_values(class_training(tables, pack["training"], professions, before))
    book = pack["book"]
    book_catalog = options.get("sacred_books", {}).copy()
    new_book = {"item_id": book["item_id"], "luck_bonus": book["luck_bonus"]}
    if book_catalog.setdefault(str(book["id"]), new_book) != new_book:
        raise ValueError("The existing starter book is different from the reviewed definition")
    profiles["sacred_books"] = book_catalog
    document["scenario"].setdefault("sacred_book_first_slot_level", book["first_slot_level"])
    companion = pack["companion"]
    companion_catalog = options.get("eidolon_missions", {}).copy()
    new_companion = {"mission_id": 522, "data_id": companion["species"], "egg_item": companion["egg_item"]}
    if companion_catalog.setdefault(str(companion["guid"]), new_companion) != new_companion:
        raise ValueError("The companion roster changed the starter Eidolon")
    profiles["eidolon_missions"] = companion_catalog

    bag = tomlkit.parse(Path(settings["game_bag"]).read_text(encoding="utf-8-sig"))
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    if combat_owner == configs[0]:
        raise ValueError("The reviewed world uses a separate inline combat layer")
    combat = relocate_document(combat_owner, combat_output.parent, arguments=settings)
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    layers = [combat_output if path == combat_owner else path for path in configs[1:]]
    templates = {value for row in rows for value in row.get("profession_items", {}).values()}
    templates |= {item["item_id"] for row in rewards.values() for item in row.get("items", ())}
    localized_rows(root, "CommonItem", templates, ("MaxStackSize",), canonical_integers=True)
    for key in templates:
        bag["items"].setdefault(str(key), {"bound": True})
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with combat_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(combat_output.unlink)
            stream.write(tomlkit.dumps(combat))
        staging = cleanup.enter_context(staged_toml(output, document))
        _, primary, combined = load_profile([staging, *layers])
        after = parse_missions(combined["quest"])
        if after.keys() - before.keys() != additions or any(
            after.get(key) != row for key, row in before.items() if key not in replacements
        ):
            raise ValueError("The growth pack changed unrelated missions")
        inventory = parse_bag(combined["bag"])
        parse_sacred_books(combined["sacred_books"], inventory)
        parse_companions(combined["eidolon_missions"], after)
        live_scenes = {scene.class_id: scene for scene in (primary, *combined["extra_scenes"])}
        register_copy_route(after[3246], live_scenes, {}, {})
        previous_targets = options["combat"]["targets"]
        if combined["combat"]["targets"] != [*previous_targets, *targets]:
            raise ValueError("Unexpected change to the prior combat targets")
        validate_mission_rewards({key: after[key] for key in additions | replacements.keys()}, inventory)
        if os.name == "nt":
            staging.rename(output)
        else:
            output.hardlink_to(staging)
        cleanup.pop_all()
        staging.unlink(missing_ok=True)
    return {"base": len(before), "loaded": len(after), "added": sorted(additions), "rewired": sorted(replacements)}


@cache_catalog_reads()
def main(argv=None):
    """Prepare a separate world with the reviewed native growth lessons."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    parser.add_argument("--pack", type=Path, default=CONFIG / "quest-growth.toml")
    for field in ("apk", "schema", "output", "bag-output", "combat-output"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            assemble(
                [path.resolve() for path in args.config],
                read_profile_document(args.pack),
                args.apk,
                args.schema,
                args.output.resolve(),
                args.bag_output.resolve(),
                args.combat_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
