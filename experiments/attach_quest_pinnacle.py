"""Install the local asynchronous Pinnacle tutorial after the Paperclip lesson."""

import argparse
import json
import os
from contextlib import ExitStack
from pathlib import Path

from acceptance_navigation import route_to
from attach_quest_defeats import COMBAT_OWNER, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_growth import native_rewards, quest_row
from attach_quest_supplies import place_followups
from audit_mission_limits import load_tables
from prepare_quest_world import relocate_document
from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows
from pwm.config.world import read_quest_profile
from pwm.game.global_game import parse_scene
from pwm.game.global_missions import MissionArea, parse_missions
from quest_g3_spirit import episode_ground

PACK = Path(__file__).resolve().parents[1] / "prototype/config/acceptance/quest-pinnacle.toml"
LESSON = 642
PARENT = 7321


def verify_source(root, pack, apk, schema):
    """Confirm the native asynchronous room and Paperclip prerequisite."""
    names = ("MisBase", "MisLimit", "MisBonus", "CopyScene")
    tables = {name: rows for name, (rows, _) in load_tables(apk, schema.read_text(encoding="utf-8-sig"), names).items()}
    row = tables["MisBase"][LESSON]
    gate = tables["MisLimit"][row["m_LimitID"]]
    room = localized_rows(root, "SceneClass", {pack["scene"]}, ("CopySceneID", "Type", "SourceSceneClass"))[
        pack["scene"]
    ]
    copy = tables["CopyScene"][pack["copy_id"]]
    if (
        (row["m_MisType"], row["m_LogicType"], row["m_IsClientMis"], gate["m_LowLevel"]) != (12, 13, 0, 27)
        or [key for key in gate["m_PreMisIDOr"] if key > 0] != [PARENT]
        or (int(room["CopySceneID"]), int(room["Type"]), int(room["SourceSceneClass"])) != (pack["copy_id"], 2, -1)
        or (copy["m_IsOpen"], copy["m_EnterMode"], copy["m_ActivenessIndex"]) != (1, 3, 19)
    ):
        raise ValueError("The Global Pinnacle tutorial, entry mode or scene changed")
    return native_rewards(tables["MisBonus"][row["m_BonusID"]])


def room_and_quest(root, pack, before, professions, reward):
    """Prepare a separate checked bout with one hostile opponent and public report."""
    report = before[PARENT].turn_in_npc
    if report.data_id != pack["report_actor"]:
        raise ValueError("Use the existing checked Paperclip contact")
    layout = episode_ground(root, pack["scene"], 2, -1, pack["spawn"])
    layout.update(
        exit_to=report.scene_class, exit_position=list(report.area.position), environment_id=1, personal_copy=True
    )
    opponent = pack["opponent"]
    data_id = opponent["data_id"]
    attr = localized_rows(root, "NpcAttr", {data_id}, ("Level", "ForceId"))[data_id]
    if int(attr["ForceId"]) not in (2, 3) or opponent["profession"] not in professions:
        raise ValueError("The Pinnacle opponent needs a hostile appearance and a valid profession")
    layout["npcs"].append(
        {
            "server_id": opponent["server_id"],
            "data_id": data_id,
            "position": opponent["position"],
            "level": int(attr["Level"]),
            "force": int(attr["ForceId"]),
        }
    )
    room = parse_scene(layout)
    route_to(room, room.spawn, MissionArea(room.npcs[0].position, 0.8), dry_only=True)
    contact = {"position": list(report.area.position), "data_id": report.data_id, "radius": report.area.radius}
    action = {
        "copy_scene": {
            "scene_class": room.class_id,
            "min_level": 27,
            "professions": sorted(professions),
            "excluded_missions": [],
            "defeat_targets": [opponent["server_id"]],
            "return_position": contact["position"],
            "enter_on_accept": False,
            "encounter": {
                "goal": "bout",
                "seconds": opponent["seconds"],
                "pulse_seconds": opponent["pulse_seconds"],
                "damage": opponent["damage"],
                "opponent_name": opponent["name"],
                "opponent_profession": opponent["profession"],
            },
        }
    }
    quest = quest_row(LESSON, report.scene_class, contact, PARENT, reward, action, access={"min_level": 27})
    target = {
        "scene_class": room.class_id,
        "server_id": opponent["server_id"],
        "hp": opponent["hp"],
        "requires_mission": LESSON,
    }
    return layout, quest, target


def assemble(configs, pack, apk, schema, output, combat_output):
    """Stage both layers, verify their composed quests and publish unused output paths."""
    if len({output, combat_output, *configs}) != len(configs) + 2 or any(
        path.exists() for path in (output, combat_output)
    ):
        raise ValueError("Choose distinct unused output paths")
    launch, start, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    if any(path.is_relative_to(root) for path in (output, combat_output)):
        raise ValueError("Write new profiles outside the mounted resource tree")
    before = parse_missions(options["quest"])
    if (
        PARENT not in before
        or LESSON in before
        or pack["scene"] in {scene.class_id for scene in (start, *options["extra_scenes"])}
    ):
        raise ValueError("Pinnacle needs the installed trade lesson and unused quest and scene IDs")
    reward = verify_source(root, pack, apk, schema)
    professions = {profession for profession, _ in options["creation_models"]}
    room, quest, target = room_and_quest(root, pack, before, professions, reward)
    world = relocate_document(configs[0], output.parent, arguments=launch)
    profiles = world["scenario"]["profiles"]
    profiles["extra_scene"].append(toml_values(room))
    own_quests = read_quest_profile(launch["game_quest"])
    profiles["quest"] = toml_values(place_followups(own_quests, [quest], {}))
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    if combat_owner == configs[0]:
        raise ValueError("The reviewed world uses a separate inline combat layer")
    combat = relocate_document(combat_owner, combat_output.parent, arguments=launch)
    combat["scenario"]["profiles"]["combat"]["targets"].append(target)
    with ExitStack() as cleanup:
        world_stage = cleanup.enter_context(staged_toml(output, world))
        combat_stage = cleanup.enter_context(staged_toml(combat_output, combat))
        support = [combat_stage if config == combat_owner else config for config in configs[1:]]
        _, _, combined = load_profile([world_stage, *support])
        after = parse_missions(combined["quest"])
        if after.keys() - before.keys() != {LESSON} or any(after.get(key) != row for key, row in before.items()):
            raise ValueError("The Pinnacle tutorial changed unrelated quests")
        for stage, final in ((combat_stage, combat_output), (world_stage, output)):
            if os.name == "nt":
                stage.rename(final)
            else:
                final.hardlink_to(stage)
            cleanup.callback(final.unlink)
        cleanup.pop_all()
        world_stage.unlink(missing_ok=True)
        combat_stage.unlink(missing_ok=True)
    return {"base": len(before), "loaded": len(after), "added": [LESSON]}


@cache_catalog_reads()
def main(argv=None):
    """Compose the Pinnacle tutorial beside the already installed Paperclip route."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    parser.add_argument("--pack", type=Path, default=PACK)
    for option in ("apk", "schema", "output", "combat-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            assemble(
                [path.resolve() for path in args.config],
                read_profile_document(args.pack),
                args.apk,
                args.schema,
                args.output.resolve(),
                args.combat_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
