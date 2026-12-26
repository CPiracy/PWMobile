"""Install the grounded exorcism route into a new local acceptance profile."""

import argparse
import json
import os
from contextlib import ExitStack
from itertools import pairwise
from math import dist
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_middle_reports import public_destinations
from audit_mission_limits import load_tables
from prepare_mounted_copy_scene import copy_scene_profile
from prepare_quest_world import reference, relocate_document
from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    read_mission_contacts,
    read_mission_links,
)
from pwm.config.world import read_quest_profile
from pwm.game.global_game import SceneNpc, parse_scene
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import (
    MissionArea,
    parse_missions,
    register_copy_route,
    validate_mission_rewards,
    validate_pickup_scene,
)
from quest_client_action_plans import compile_client_action_plans

DEFAULT_PACK = Path(__file__).resolve().parents[1] / "prototype/config/acceptance/quest-exorcism-dust.toml"


def read_pack(path):
    """Read the authored policy and check the identities of its stages.

    Args:
        path: Local policy with reviewed links, actions, workspace and recipe.

    Returns:
        The validated authored policy.

    Raises:
        ValueError: A stage or item repeats, or the number of ingredient slots differs.
    """
    policy = read_profile_document(path)
    steps = [
        policy[k]
        for k in (
            "predecessor",
            "sampling",
            "production",
            "application",
            "report",
            "continuation",
        )
    ]
    if (
        len(set(steps)) != 6
        or len(policy["gather"]) != 3
        or policy["recipe"]["material"] == policy["recipe"]["product"]
    ):
        raise ValueError("The route requires distinct steps, exactly three ingredients and one different product")
    return policy


def pickup_step(step, scene, actions, **mutation):
    """Translate mounted action slots to a timed receipt profile.

    Args:
        step: Client mission identifying the operation in requests.
        scene: Public scene where actions can be timed.
        actions: Source action slots in client target order.
        mutation: One final inventory mutation and optional automatic acceptance.

    Returns:
        The typed pickup prerequisite's serialized profile fields.
    """
    targets = []
    for action in actions:
        obj = {key: action[key] for key in ("position", "radius", "seconds")}
        obj["object_id"] = action["logic_id"]
        if "action_id" in action:
            obj["local_action_id"] = action["action_id"]
        targets.append({"count": 1, "objects": [obj]})
    return {
        "pickup_mission_id": step,
        "scene_class": scene,
        "targets": targets,
        "confirm_after_contact": True,
        **mutation,
    }


def attach_rows(base, pack, scholar, lady, workstation, professions):
    """Replace the old bypasses and keep every unrelated mission row in order.

    Args:
        base: Existing ordinary quest rows in dependency order.
        pack: Reviewed route and local item policy.
        scholar: Grounded public production contact.
        lady: Grounded public report contact.
        workstation: Checked private workshop position.
        professions: Available character professions in the effective profile.

    Returns:
        Ordered quest rows with one new paying server mission.

    Raises:
        ValueError: A prior rule or installed version differs from the supported route.
    """
    predecessor, production, report, continuation = (
        pack[k] for k in ("predecessor", "production", "report", "continuation")
    )
    old_report = pack["previous_report_parent"]
    by_id = {row["mission_id"]: row for row in base}
    if not {predecessor, report, continuation, old_report} <= by_id.keys():
        raise ValueError("The base profile is missing required exorcism predecessors and reports")
    scene, recipe = pack["source_scene"], pack["recipe"]
    new = {
        "mission_id": production,
        "prerequisite_id": predecessor,
        "excluded_missions": [report],
        "scene_class": scene,
        "npc": scholar,
        "action": {
            "copy_scene": {
                "scene_class": pack["copy_class"],
                "professions": professions,
                "min_level": pack["minimum_level"],
                "excluded_missions": [],
                "return_position": scholar["position"],
                "events": [
                    {
                        "interaction": {
                            "position": list(workstation),
                            "radius": pack["workstation"]["radius"],
                        },
                        "recipe": recipe,
                    }
                ],
                "enter_on_accept": False,
            }
        },
        "pickup_prerequisite": pickup_step(
            pack["sampling"],
            scene,
            pack["gather"],
            grant_item={"item_id": recipe["material"], "quantity": 1},
        ),
        **pack["payment"],
    }
    old_delivery = by_id[report]
    next_report = by_id[continuation]
    if production in by_id:
        if (
            by_id[production] != new
            or old_delivery.get("prerequisite_id") != production
            or next_report.get("prerequisite_id") != report
        ):
            raise ValueError("The base profile already contains a different exorcism route")
        return base
    if (
        old_delivery.get("prerequisite_id") != old_report
        or next_report.get("prerequisite_id") != pack["previous_continuation_parent"]
        or any(row["action"] != {"speak": True} or "auto_accept_next" in row for row in (old_delivery, next_report))
    ):
        raise ValueError("The base exorcism report rules differ from the supported migration")
    old_contact = dict(old_delivery.get("turn_in_npc", old_delivery["npc"]))
    old_contact.setdefault("scene_class", old_delivery["scene_class"])
    new_report = dict(
        old_delivery,
        prerequisite_id=production,
        scene_class=scene,
        npc=lady,
        turn_in_npc=lady,
        pickup_prerequisite=pickup_step(
            pack["application"],
            scene,
            [pack["use"]],
            consume_item={"item_id": recipe["product"], "quantity": 1},
            accept_on_completion=True,
        ),
        legacy_admission={"prerequisite_id": old_report, "turn_in_npc": old_contact},
    )
    successor = dict(
        next_report,
        prerequisite_id=report,
        legacy_admission={"prerequisite_id": pack["previous_continuation_parent"]},
    )
    rows, delayed = [], []
    moved = {report, continuation}
    earlier = True
    previous = None
    for row in base:
        key = row["mission_id"]
        if not {"prerequisite_id", "prerequisite_any_of"} & row.keys():
            row = dict(row, prerequisite_id=previous)
        previous = key
        if key in (report, continuation):
            continue
        required = {row.get("prerequisite_id"), *row.get("prerequisite_any_of", ())}
        gate = row.get("access", {})
        required.update((*gate.get("all_of", ()), *gate.get("any_of", ())))
        if earlier and moved.intersection(required):
            delayed.append(row)
            moved.add(key)
            continue
        rows.append(row)
        if key == predecessor:
            rows.extend([new, new_report, successor, *delayed])
            earlier = False
    if earlier:
        raise ValueError("The base predecessor depends on its own exorcism continuation")
    return rows


def verify_native(pack, root, apk, schema):
    """Verify the exact source links, copy entrance, dialogue and action rules.

    Args:
        pack: Reviewed local route policy.
        root: Mounted client resource directory.
        apk: Matching Global package holding the numeric copy table.
        schema: Matching numeric table field declarations.

    Raises:
        ValueError: A mounted route, pickup or item display disagrees with the policy.
    """
    keys = [
        pack[k]
        for k in (
            "predecessor",
            "sampling",
            "production",
            "application",
            "report",
            "continuation",
        )
    ]
    graph = read_mission_links(root)
    for index, (parent, child) in enumerate(pairwise(keys)):
        if (
            graph[parent][0] != (index in (1, 3))
            or set(graph[parent][1].values()) != {child}
            or graph[parent][2] != (3, (3, 14, 7, 14, 3)[index])
        ):
            raise ValueError(f"Different source transition from {parent} to {child}")
    tables = load_tables(
        apk,
        schema.read_text(encoding="utf-8-sig"),
        ("MisBase", "MisLimit", "MisCopyScene"),
    )
    base = tables["MisBase"][0][pack["production"]]
    entry, limit = (
        tables["MisCopyScene"][0][pack["copy_reference"]],
        tables["MisLimit"][0][base["m_LimitID"]],
    )
    scholar = pack["scholar"]
    if (
        [value for value in base["m_LogicID"] if value > 0] != [pack["copy_reference"]]
        or [value for value in limit["m_PreMisIDOr"] if value > 0] != [pack["sampling"]]
        or limit["m_LowLevel"] != pack["minimum_level"]
        or (
            entry["m_EnterSceneID"],
            entry["m_SceneID"],
            entry["m_EnterNpcDataID"],
            entry["m_EnterNpcIsFly"],
        )
        != (pack["source_scene"], pack["copy_class"], scholar["data_id"], 0)
        or dist([entry[f"m_EnterPos{axis}"] for axis in "XYZ"], scholar["position"]) > 0.001
    ):
        raise ValueError("Production does not match the mounted copy entrance and admission")
    for step, actions in (
        (pack["sampling"], pack["gather"]),
        (pack["application"], [pack["use"]]),
    ):
        plan = compile_client_action_plans(root, [step]).plans
        if len(plan) != 1 or len(plan[0].operations) != len(actions):
            raise ValueError(f"Different number of source actions for {step}")
        for native, authored in zip(plan[0].operations, actions, strict=True):
            if (
                native.logic_id != authored["logic_id"]
                or native.target.scene_class != pack["source_scene"]
                or native.target.position != authored["position"]
                or native.target.npc_id is not None
                or native.target.flight
                or native.radius != authored["radius"]
                or native.seconds != authored["seconds"]
                or native.count != 1
                or native.action.command != authored.get("action_id", -1)
                or native.action.item_id > 0
            ):
                raise ValueError(f"Different mounted action {native.logic_id} for {step}")
    recipe = pack["recipe"]
    fields = (
        "CanUse",
        "CanSell",
        "CanThrow",
        "IsCanStorage",
        "CompoundFormulaId",
        "DecomposeId",
    )
    displays = localized_rows(root, "CommonItem", {recipe["material"], recipe["product"]}, fields)
    if any([row[field] for field in fields] != ["0", "0", "0", "0", "-1", "-1"] for row in displays.values()):
        raise ValueError("Quest inventory displays must remain inert in the mounted catalog")
    dialogue = {230910, 230920, 230930, 231010, 231020, 231030}
    speakers = localized_rows(root, "MisDialog", dialogue, ("SpeakerID",))
    if {int(row["SpeakerID"]) for row in speakers.values()} != {scholar["data_id"]}:
        raise ValueError("Sampling and production dialogues require their mounted Scholar")
    report = pack["report"]
    recipient = read_mission_contacts(root, {report})[report]
    if (
        int(recipient["ComitNpcSceneID"]) != pack["source_scene"]
        or int(recipient["ComitNpcDataID"]) != pack["lady"]["data_id"]
        or [float(recipient[f"ComitPos{axis}"]) for axis in "XYZ"] != pack["lady"]["position"]
    ):
        raise ValueError("The report recipient does not match MisDictionary")


def place_contacts(root, scene, pack):
    """Resolve author-placed contacts to checked ground and mounted attributes.

    Args:
        root: Mounted resource directory containing NPC attributes.
        scene: Existing public scene with the supported ground grid.
        pack: Reviewed numeric contact rows and placement hints.

    Returns:
        New scene actors and the ordered mission contacts.

    Raises:
        ValueError: The requested contact cannot be placed on dry ground.
    """
    specs = [pack[key] for key in ("scholar", "lady")]
    attrs = localized_rows(
        root,
        "NpcAttr",
        {spec["data_id"] for spec in specs},
        ("Level", "ForceId", "DialogRadius"),
    )
    actors, contacts = [], []
    for spec in specs:
        data_id = spec["data_id"]
        attr = attrs[data_id]
        if int(attr["ForceId"]) != 1 or float(attr["DialogRadius"]) != spec["radius"]:
            raise ValueError(f"Unexpected contact permissions for actor {data_id}")
        point = scene.ground.resolve_entry(spec["position"])
        if not scene.ground.on_surface(point) or scene.ground.in_water(point):
            raise ValueError(f"Actor {data_id} must have a checked dry surface")
        actor = SceneNpc(data_id, data_id, point, int(attr["Level"]), 1)
        matches = [peer for peer in scene.npcs if peer.data_id == data_id]
        if matches and (len(matches) != 1 or matches[0].position != point):
            raise ValueError(f"Conflicting installed location for actor {data_id}")
        if not matches:
            actors.append(actor)
        contacts.append({"data_id": data_id, "position": list(point), "radius": spec["radius"]})
    return actors, contacts


def verify_walk(scene, start, contacts, actions):
    """Prove walkable approaches between collection, entrance and report.

    Args:
        scene: Public source scene with checked ground.
        start: Action-independent starting position in this scene.
        contacts: Ordered workshop and report contacts.
        actions: Ordered pickup targets followed by the application target.

    Raises:
        AssertionError: A required point cannot be reached on dry ground.
    """
    scholar, lady = contacts
    targets = [scholar, *actions[:-1], scholar, actions[-1], lady]
    with cache_route_searches():
        for target in targets:
            area = MissionArea(tuple(target["position"]), target["radius"])
            path = route_to(scene, start, area, dry_only=True, max_positions=40_000)
            start = path[-1] if path else start


def attach(configs, pack, apk, schema, output, bag_output):
    """Verify and write new world and bag layers.

    Args:
        configs: Owned world document followed by supporting launch layers.
        pack: Reviewed route and local item policy.
        apk: Matching local client package for binary numeric references.
        schema: Matching field declarations for the selected tables.
        output: New world profile path.
        bag_output: New catalog-backed backpack selection path.

    Returns:
        Counts and the new server and client mission IDs.

    Raises:
        ValueError: An input, source reference or resulting route is inconsistent.
        FileExistsError: A new profile path has already been published.
    """
    if len({output, bag_output, *configs}) != len(configs) + 2 or any(p.exists() for p in (output, bag_output)):
        raise ValueError("Choose distinct unused world and bag paths")
    settings, start, options = load_profile(configs)
    root = Path(settings["game_profession_cdn_root"])
    if any(path.is_relative_to(root) for path in (output, bag_output)):
        raise ValueError("Write generated profiles outside the mounted resource tree")
    verify_native(pack, root, apk, schema)
    world = relocate_document(configs[0], output.parent, arguments=settings)
    profiles = world["scenario"]["profiles"]
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    source = scenes[pack["source_scene"]]
    if (
        pack["copy_class"] in scenes
        or source.class_id not in public_destinations(scenes, start.class_id)
        or start.class_id not in public_destinations(scenes, source.class_id)
    ):
        raise ValueError("The workshop needs an unused copy class and public travel in both directions")
    actors, contacts = place_contacts(root, source, pack)
    verify_walk(source, tuple(source.spawn), contacts, [*pack["gather"], pack["use"]])
    layout = copy_scene_profile(
        root,
        {
            "class_id": pack["copy_class"],
            "source_scene": source.class_id,
            "move_speed": pack["workstation"]["move_speed"],
            "actors": [],
            "environment_id": pack["workstation"]["environment_id"],
        },
    )
    layout["personal_copy"] = True
    copy = parse_scene(layout)
    if not copy.ground.on_surface(copy.spawn) or copy.ground.in_water(copy.spawn):
        raise ValueError("The workstation needs a dry grounded private spawn")
    base = read_quest_profile(settings["game_quest"])
    rows = attach_rows(
        base,
        pack,
        *contacts,
        copy.spawn,
        sorted({p for p, _ in options["creation_models"]}),
    )
    append_scene_actors(world, {source.class_id: actors})
    profiles["quest"] = toml_values(rows)
    profiles["extra_scene"].append(tomlkit.item(layout))
    profiles["bag"] = reference(bag_output, output.parent)
    bag = tomlkit.parse(Path(settings["game_bag"]).read_text(encoding="utf-8-sig"))
    for item in (pack["recipe"]["material"], pack["recipe"]["product"]):
        if str(item) in bag["items"]:
            raise ValueError(f"Reserved quest inventory ID is already in use: {item}")
        bag["items"][str(item)] = {"bound": True}
    world.add(tomlkit.comment("Includes the authored exorcism route. See quest-exorcism-dust.toml."))
    before = parse_missions(options["quest"])
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        staging = cleanup.enter_context(staged_toml(output, world))
        _, primary, combined = load_profile([staging, *configs[1:]])
        after = parse_missions(combined["quest"])
        production, report, continuation = (pack[key] for key in ("production", "report", "continuation"))
        if after.keys() - before.keys() != {production} or any(
            after[key] != value for key, value in before.items() if key not in (report, continuation)
        ):
            raise ValueError("The assembled exorcism world changed unrelated mission rules")
        cities = {scene.class_id: scene for scene in (primary, *combined["extra_scenes"])}
        for key in (production, report):
            validate_pickup_scene(after[key], cities)
        register_copy_route(after[production], cities, {}, {})
        validate_mission_rewards(
            {key: after[key] for key in (production, report)},
            parse_bag(combined["bag"]),
        )
        if os.name == "nt":
            staging.rename(output)
        else:
            output.hardlink_to(staging)
        cleanup.pop_all()
        staging.unlink(missing_ok=True)
    return {
        "base": len(before),
        "loaded": len(after),
        "added": [production],
        "client_steps": [pack["sampling"], pack["application"]],
    }


@cache_catalog_reads()
def main(argv=None):
    """Resolve the requested layers and write their validated exorcism variant.

    Args:
        argv: Optional explicit command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World owner first, then support",
    )
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="Reviewed route policy")
    parser.add_argument("--apk", type=Path, required=True, help="Local matching Global package")
    parser.add_argument("--schema", type=Path, required=True, help="Local matching numeric table schema")
    parser.add_argument("--output", type=Path, required=True, help="New world profile")
    parser.add_argument("--bag-output", type=Path, required=True, help="New bag profile")
    args = parser.parse_args(argv)
    print(
        json.dumps(
            attach(
                [path.resolve() for path in args.config],
                read_pack(args.pack),
                args.apk,
                args.schema,
                args.output.resolve(),
                args.bag_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
