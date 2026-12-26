"""Publish a faction choice after the shared cultivation trial."""

import argparse
import json
from pathlib import Path

import tomlkit
from attach_quest_choice_outcomes import validate_sources
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from audit_mission_limits import limit_fields, load_tables
from prepare_quest_level_nine import order_quests
from pwm.config.base import read_profile_document
from pwm.game.global_game import parse_cultivation
from pwm.game.global_missions import parse_missions


def verify_ranks(root, policy, apk, schema):
    """Verify the original reports, country flags, title and numeric rank level."""
    graph = validate_sources(root, policy)
    tables = load_tables(
        apk,
        schema.read_text(encoding="utf-8-sig"),
        ("MisBase", "MisLimit", "XiuZhenLevel", "XiuZhenLevelUp", "MisXiuZhenLevelUp"),
    )
    base, limits, ranks, levels, reports = (table[0] for table in tables.values())
    floor = policy["minimum_level"]
    (menu,) = policy["menus"]
    for report in policy["reports"]:
        key, camp = report["id"], report["camp"]
        row = ranks[report["rank_id"]]
        level = levels[report["level"]]
        gate = limit_fields(limits[base[key]["m_LimitID"]])
        if (
            graph[key][0]
            or graph[key][2][1] != 13
            or report["next_trial"] not in graph[key][1].values()
            or gate.get("LowLevel") != floor
            or gate.get("Camp") != camp
            or gate.get("PreMisIDOr") != [menu["id"]]
            or row["m_Camp"] != camp
            or row["m_LevelLimit"] != floor
            or row["m_UnlockTitleId"] != report["title"]
            or level[("m_XianXiuZhenID", "m_MoXiuZhenID")[camp]] != report["rank_id"]
            or report["rank_id"] not in ranks[policy["previous_rank"]]["m_NextXiuZhenLevel"]
            or not any(receipt["m_MisID"] == key for receipt in reports.values())
        ):
            raise ValueError(f"Cultivation report {key} changes mounted faction or promotion data")


def build_rows(policy, scene, prior):
    """Use the mounted shared trial's reporting contact for both confirmations."""
    (menu,) = policy["menus"]
    origin = prior.turn_in_npc
    if not any(npc.data_id == origin.data_id and npc.position[::2] == origin.area.position[::2] for npc in scene.npcs):
        raise ValueError("The shared trial requires its active reporting contact")
    contact = {"position": list(origin.area.position), "data_id": origin.data_id, "radius": origin.area.radius}
    branch = {
        "scene_class": scene.class_id,
        "mission_id": menu["id"],
        "npc": contact,
        "prerequisite_id": policy["trial"],
        "access": {"min_level": policy["minimum_level"], "all_of": [policy["previous_report"]]},
        "action": {
            "choose_branch": {
                "left_mission_id": menu["left"],
                "right_mission_id": menu["right"],
                "left_deltas": menu["left_deltas"],
                "right_deltas": menu["right_deltas"],
                "notice_ids": menu["notice_ids"],
            }
        },
    }
    new_ranks, new_reports = [], [branch]
    for report in policy["reports"]:
        report_id = report["id"]
        new_reports.append(
            {
                "scene_class": scene.class_id,
                "mission_id": report_id,
                "npc": {"json_null": True},
                "turn_in_npc": contact,
                "prerequisite_id": menu["id"],
                "choice_prerequisite": menu["id"],
                "title_id": report["title"],
                "action": {"speak": True},
            }
        )
        new_ranks.append(
            {
                "rank_id": report["rank_id"],
                "level": report["level"],
                "camp": report["camp"],
                "previous_rank": policy["previous_rank"],
                "min_role_level": policy["minimum_level"],
                "trial_missions": [report_id],
                "choice_proof": {"menu_id": menu["id"], "trial_mission": policy["trial"]},
            }
        )
    return new_reports, new_ranks


def continue_trials(rows, policy, jobs):
    """Extend the existing admissions and retain the original independent routes."""
    by_id = {row["mission_id"]: row for row in rows}
    by_id[policy["trial"]]["action"]["copy_scene"]["professions"] = jobs
    for report in policy["reports"]:
        quest = by_id[report["next_trial"]]
        previous = quest.pop("prerequisite_id", None)
        paths = list(quest.get("prerequisite_any_of", []))
        if isinstance(previous, int):
            paths.append(previous)
        if not paths:
            raise ValueError(f"Trial {report['next_trial']} lacks an existing admission to preserve")
        quest["prerequisite_any_of"] = sorted({*paths, report["id"]})
        quest["action"]["copy_scene"]["professions"] = jobs


def attach_camp_choice(config, pack, apk, schema, output):
    """Prepare a fresh world and validate the resulting promotion graph."""
    owner, *support = config
    if owner.parent != output.parent or output.exists():
        raise ValueError("Write the cultivation choice to a new sibling world")
    settings, start, options = load_profile(config)
    verify_ranks(settings["game_profession_cdn_root"], pack, apk, schema)
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    old_missions = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    jobs = sorted({job for scene in scenes.values() for job in scene.start_professions})
    prior = old_missions[pack["trial"]]
    new_rows, ranks = build_rows(pack, scenes[prior.scene_class], prior)
    if any(row["mission_id"] in old_missions for row in new_rows):
        raise ValueError("The faction choice would replace an active quest")
    continue_trials(profiles["quest"], pack, jobs)
    profiles["quest"] = order_quests([*profiles["quest"], *map(tomlkit.item, new_rows)])
    profiles["cultivation"]["ranks"].extend(tomlkit.item(ranks))
    with staged_toml(owner, document) as stage:
        _, _, adjusted = load_profile([stage, *support])
        missions = parse_missions(adjusted["quest"])
        parse_cultivation(adjusted["cultivation"], missions)
        with output.open("xb") as share:
            share.write(stage.read_bytes())
    return {"added": [row["mission_id"] for row in new_rows], "ordinary_rules": len(missions)}


def main():
    """Compile the two faction confirmations from an existing rank ladder."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World, combat, then support files")
    for option in ("pack", "apk", "schema", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    report = attach_camp_choice(
        [path.resolve() for path in args.config],
        read_profile_document(args.pack),
        args.apk,
        args.schema,
        args.output.resolve(),
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
