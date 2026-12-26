"""Attach authored menus and checked outcomes to an existing public world."""

import argparse
import json
from itertools import pairwise
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_arrival_returns import Journey, add_journey_followups, build_journeys
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile
from audit_mission_limits import limit_fields, load_tables
from prepare_quest_level_nine import order_quests
from quest_choice_battles import build_choice_battles
from quest_menu_trials import build_menu_trials

from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    predecessor_links,
    progress_counts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_choices import ATTRIBUTES, NOTICES
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions


def validate_sources(root, pack, *, apk=None, schema=None):
    """Match configured slots and effects to the locally mounted numeric catalog.

    Args:
        root: Local CDN directory used by the base profile.
        pack: Reviewed author placements and choice definitions.
        apk: Optional local client package for native countdowns and private arrivals.
        schema: Matching numeric table definitions for the package.

    Returns:
        The validated mission graph indexed by mission ID.

    Raises:
        ValueError: A slot, effect or confirmed client link differs from the catalog.
    """
    graph = read_mission_links(root)
    keys = {menu["id"] for menu in pack.get("menus", [])}
    effects = localized_rows(root, "MisChoose", keys, (*ATTRIBUTES, *NOTICES), integers=True) if keys else {}
    entries = {entry["id"] for entry in pack.get("client_entries", [])}
    independent = {menu["id"] for menu in pack.get("menus", []) if "after" not in menu}
    roots = entries | independent
    incoming = predecessor_links(graph, roots) if roots else {}
    for menu in pack.get("menus", []):
        key, parent = menu["id"], menu.get("after")
        client, links, actions = graph[key]
        via = menu.get("via", [])
        additional = menu.get("other_parents", [])
        if (
            client
            or actions[1] != 20
            or (links.get("NextMisID0"), links.get("NextMisID1")) != (menu["left"], menu["right"])
            or (parent is None and (incoming.get(key) or via or additional or "contact_from" not in menu))
            or any(not graph[step][0] for step in via)
            or (
                parent is not None
                and any(end not in graph[start][1].values() for start, end in pairwise([parent, *via, key]))
            )
            or any(key not in graph[prior][1].values() for prior in additional)
            or [max(int(effects[key][field]), 0) for field in NOTICES] != menu.get("notice_ids", [0, 0])
            or [int(effects[key][field]) for field in ATTRIBUTES] != menu["left_deltas"] + menu["right_deltas"]
        ):
            raise ValueError(f"Menu {key} does not match the catalog branches, bridge or outcome")
        if (confirmation := menu.get("client_report")) is not None and (
            confirmation not in (menu["left"], menu["right"])
            or not graph[confirmation][0]
            or graph[confirmation][2][1] != 3
        ):
            raise ValueError(f"Menu {key} expects an existing client dialogue to confirm")
        for route in menu.get("followups", []):
            after = route["after"] if isinstance(route["after"], list) else [route["after"]]
            if not after or any(
                child not in (menu["left"], menu["right"]) or route["id"] not in graph[child][1].values()
                for child in after
            ):
                raise ValueError(f"Menu {key} cannot add an unrelated successor route {route}")
    for entry in pack.get("client_entries", []):
        key = entry["id"]
        client, _, (_, objective) = graph[key]
        expected = entry.get("source_objective", 3)
        if (
            not client
            or expected not in (3, 13)
            or objective != expected
            or set(incoming[key]) != set(entry.get("after", []))
        ):
            raise ValueError(f"Entry {key} needs its complete mounted client dialogue admission")
        if (followup := entry.get("followup")) is not None and followup not in graph[key][1].values():
            raise ValueError(f"Entry {key} cannot add an unrelated successor route {followup}")
    item_reports = {entry["id"]: entry for entry in pack.get("item_reports", [])}
    counters = progress_counts(root, set(item_reports))
    for key, entry in item_reports.items():
        client, _, (_, objective) = graph[key]
        if (
            client
            or objective != 4
            or key not in graph[entry["after"]][1].values()
            or counters.get(key) != [entry["count"]]
        ):
            raise ValueError(f"Item report {key} does not match the mounted delivery count")
    validate_report_sources(root, pack.get("reports", []), graph, apk, schema)
    if pack.get("selected_reports"):
        if apk is None or schema is None:
            raise ValueError("Selected reports require the mounted mission limits")
        (limits, _) = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit",))["MisLimit"]
        validate_selected_limits(pack, read_mission_server_rows(root), limits)
    if pack.get("area_reports"):
        validate_area_sources(root, pack["area_reports"], graph)
    return graph


def validate_selected_limits(pack, base, limits):
    """Verify source level substitutions, branch exclusivity and convergence.

    Args:
        pack: Reviewed local menu and report assignments.
        base: Mounted server missions with their limit references.
        limits: Numeric conditions from the matching local package.

    Raises:
        ValueError: A source prerequisite, sibling exclusion or level has changed.
    """
    menus = {entry["id"]: entry for entry in pack["menus"]}
    expected = {}
    for key, menu in menus.items():
        conditions = {"LowLevel": menu["source_level"], "PreMisIDOr": [menu["after"]]}
        if excluded := sorted(menus.keys() & set(menu.get("exclude", []))):
            conditions["PreMisIDNot"] = excluded
        expected[key] = conditions
    for report in pack["selected_reports"]:
        parents = report["menus"]
        siblings = {menus[key][side] for key in parents for side in ("left", "right")} - {report["id"]}
        levels = {menus[key]["source_level"] for key in parents}
        if len(levels) != 1:
            raise ValueError("A selected report needs one source gate across its menus")
        conditions = {"LowLevel": levels.pop(), "PreMisIDOr": sorted(parents)}
        if siblings:
            conditions["PreMisIDNot"] = sorted(siblings)
        expected[report["id"]] = conditions
    for key, conditions in expected.items():
        limit = limits.get(int(base[key]["LimitID"]), {})
        if limit_fields(limit) != conditions:
            raise ValueError(f"Mission {key} has different source conditions for the selected route")


def validate_report_sources(root, reports, graph, apk, schema):
    """Match one-time reports and countdown durations to their declared predecessors."""
    timers = {}
    timed = {entry["id"] for entry in reports if "seconds" in entry}
    if timed:
        if apk is None or schema is None:
            raise ValueError("Countdown reports require the local client package and matching table schema")
        tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("MisTimer",))
        timers, _ = tables["MisTimer"]
        base = read_mission_server_rows(root)
    for entry in reports:
        key = entry["id"]
        client, _, (_, objective) = graph[key]
        expected = 12 if key in timed else entry.get("source_objective", 3)
        if (
            client
            or (key not in timed and expected not in (3, 13))
            or objective != expected
            or key not in graph[entry["after"]][1].values()
        ):
            raise ValueError(f"Report {key} does not match the mounted transition")
        if (followup := entry.get("followup")) is not None and followup not in graph[key][1].values():
            raise ValueError(f"Report {key} cannot add an unrelated successor route {followup}")
        if key in timed:
            reference = [int(base[key][f"LogicID{i}"]) for i in range(3) if int(base[key][f"LogicID{i}"]) > 0]
            if len(reference) != 1 or timers.get(reference[0], {}).get("m_CountDownTime") != entry["seconds"]:
                raise ValueError(f"Report {key} needs its confirmed countdown duration")


def validate_area_sources(root, reports, graph):
    """Preserve the count, radius and duration of the original timed actions.

    Args:
        root: Mounted numeric client tables.
        reports: Author placements for the confirmed client actions.
        graph: Mounted branching references.

    Raises:
        ValueError: A placement has no matching numeric source.
    """
    base = read_mission_server_rows(root)
    logic = {
        row["id"]: [int(base[row["id"]][f"LogicID{i}"]) for i in range(3) if int(base[row["id"]][f"LogicID{i}"]) > 0]
        for row in reports
    }
    ids = {action for actions in logic.values() for action in actions}
    action_fields = ("TarSceneID", "TarPosRadius", "ActionTime")
    mounted = localized_rows(root, "MisAction", ids, action_fields)
    for row in reports:
        key, parent, areas = row["id"], row["source_after"], row["areas"]
        if not graph[key][0] or graph[key][2][1] != 14 or key not in graph[parent][1].values():
            raise ValueError(f"Area report {key} needs a confirmed client action and its predecessor")
        if len(areas) != len(logic[key]) or any(
            int(mounted[action]["TarSceneID"]) != row["source_scene"]
            or float(mounted[action]["TarPosRadius"]) != area["radius"]
            or float(mounted[action]["ActionTime"]) != area["seconds"]
            for area, action in zip(areas, logic[key], strict=True)
        ):
            raise ValueError(f"Area report {key} changes the source action count, radius or duration")


def author_area_report(entry, contact, scene_class):
    """Build a local speech report that waits for each checked client area action.

    Args:
        entry: Reviewed placement, source and report terms.
        contact: Active local NPC accepting and settling the report.
        scene_class: Public scene of the authored checkpoints.

    Returns:
        Native mission row using the report ID for its client area events.
    """
    key = entry["id"]
    row = {
        "mission_id": key,
        "scene_class": scene_class,
        "npc": contact,
        "prerequisite_id": entry["after"],
        "action": {"speak": True},
        "area_prerequisite": {"area_mission_id": key, "scene_class": scene_class, "areas": entry["areas"]},
        "experience": entry["experience"],
        "silver": entry["silver"],
    }
    if entry.get("selected"):
        row["choice_prerequisite"] = entry["after"]
    else:
        row["access"] = {"all_of": [entry["source_after"]]}
        if minimum := entry.get("minimum_level"):
            row["access"]["min_level"] = minimum
    return row


def author_item_report(entry, contact, scene_class):
    """Make the selected hand-in debit the required items at its reporting contact."""
    row = {
        "mission_id": entry["id"],
        "scene_class": scene_class,
        "npc": contact,
        "prerequisite_id": entry["after"],
        "action": {
            "item_operation": {
                "kind": "deliver",
                "item_id": entry["item_id"],
                "count": entry["count"],
                "source_id": contact["data_id"],
                "scene_class": scene_class,
            },
        },
        "experience": entry["experience"],
        "silver": entry["silver"],
    }
    if entry.get("selected", True):
        row["choice_prerequisite"] = entry["after"]
    return row


def author_report(entry, contact, scene_class):
    """Place the native dialogue or countdown at its active local report NPC."""
    row = {
        "scene_class": scene_class,
        "mission_id": entry["id"],
        "npc": contact,
        "turn_in_npc": contact,
        "prerequisite_id": entry["after"],
        "action": {"countdown_seconds": entry["seconds"]} if "seconds" in entry else {"speak": True},
        "experience": entry["experience"],
        "silver": entry["silver"],
    }
    if entry.get("selected"):
        if "seconds" not in entry:
            row["npc"] = {"json_null": True}
        row["choice_prerequisite"] = entry["after"]
    else:
        row["access"] = {"min_level": entry["minimum_level"]}
    return row


def extend_report_route(report, parents):
    """Keep the installed dialogue's entrance when making a new report optional."""
    prior = report.get("prerequisite_id")
    if report["action"] != {"speak": True} or not isinstance(prior, int) or "prerequisite_any_of" in report:
        raise ValueError(f"Cannot extend the prior admission for {report['mission_id']}")
    report.pop("prerequisite_id")
    report["prerequisite_any_of"] = sorted({prior, *parents})


def bind_selected_reports(by_id, menus, declarations):
    """Replace only named legacy reports whose two contacts still match the installed route.

    Args:
        by_id: Mutable mounted mission rows keyed by mission ID.
        menus: Generated menu rows, including mutually exclusive branches.
        declarations: Explicit consent to replace a particular older predecessor.

    Raises:
        ValueError: A report would allow an alternate entry or an unrelated branch.
    """
    allowed = {"mission_id", "scene_class", "action", "npc", "turn_in_npc", "prerequisite_id", "experience", "silver"}
    for key, declaration in declarations.items():
        report = by_id.get(key)
        parents = declaration["menus"]
        if (
            not report
            or report.keys() - allowed
            or report.get("prerequisite_id") != declaration["replaces_parent"]
            or report["action"] != {"speak": True}
            or not report.get("npc", {}).get("data_id")
            or not report.get("turn_in_npc", {}).get("data_id")
            or not parents
        ):
            raise ValueError(f"Mission {key} is not the expected legacy speaking report")
        for parent in parents:
            menu = menus[parent]
            branch = menu["action"]["choose_branch"]
            if (
                menu["scene_class"] != report["scene_class"]
                or menu["npc"] != report["turn_in_npc"]
                or len(parents) > 1
                and (
                    not branch.get("shared_successor")
                    or not (set(parents) - {parent}).issubset(menu.get("excluded_missions", []))
                )
            ):
                raise ValueError(f"Mission {key} requires exclusive choices at the installed reporting contact")
        report["npc"] = {"json_null": True}
        if len(parents) == 1:
            report.update(prerequisite_id=parents[0], choice_prerequisite=parents[0])
        else:
            report.pop("prerequisite_id")
            report.update(prerequisite_any_of=parents, merge_choices=True)


def author_choices(rows, pack):
    """Keep installed routes unless the author explicitly replaces a verified report.

    Args:
        rows: Inline quest rules from the author world.
        pack: Validated source relationships and the reviewed placements.

    Returns:
        Authored menu rows, client confirmation rows, and menus requiring built trials.

    Raises:
        ValueError: An ID, existing route or contact cannot support a selected successor.
    """
    by_id = {row["mission_id"]: row for row in rows}
    keys = [menu["id"] for menu in pack.get("menus", [])]
    heirs = {}
    for menu in pack.get("menus", []):
        for heir in {menu["left"], menu["right"]}:
            heirs.setdefault(heir, []).append(menu["id"])
    declared = pack.get("selected_reports", [])
    replacements = {entry["id"]: entry for entry in declared}
    if (
        len(set(keys)) != len(keys)
        or set(keys).intersection(by_id.keys() | heirs.keys())
        or len(replacements) != len(declared)
        or any(sorted(entry["menus"]) != sorted(heirs.get(key, [])) for key, entry in replacements.items())
        or any(len(parents) > 1 and key not in replacements for key, parents in heirs.items())
    ):
        raise ValueError("A package requires distinct new menus and explicit parents for every shared report")
    menus, bridges, trials = {}, [], {}
    for entry in pack.get("client_entries", []):
        key = entry["id"]
        if key in by_id or key in keys or key in heirs:
            raise ValueError(f"Client entry {key} would replace a mission")
        anchor = by_id[entry["contact_from"]]
        contact = (anchor.get("turn_in_npc") or anchor["npc"]).unwrap()
        report = {
            "mission_id": key,
            "scene_class": contact.get("scene_class", int(anchor["scene_class"])),
            "npc": contact,
            "access": {"min_level": entry["minimum_level"]},
            "action": {"speak": True},
        }
        after = entry.get("after", [])
        if after:
            report["prerequisite_any_of"] = after
        else:
            report["prerequisite_id"] = {"json_null": True}
        bridges.append(report)
        by_id[key] = tomlkit.item(report)
        if (followup := entry.get("followup")) is not None:
            extend_report_route(by_id[followup], [key])
    area_reports = {entry["id"]: entry for entry in pack.get("area_reports", [])}
    item_reports = {entry["id"]: entry for entry in pack.get("item_reports", [])}
    reports = {entry["id"]: entry for entry in pack.get("reports", [])}
    if item_reports.keys() & (by_id.keys() | set(keys) | area_reports.keys()):
        raise ValueError("An authored item report must be a new quest")
    if reports.keys() & (by_id.keys() | set(keys) | area_reports.keys() | item_reports.keys()):
        raise ValueError("An authored report must be a new quest")
    for key, entry in reports.items():
        if entry.get("selected", False) != (key in heirs):
            raise ValueError(f"Report {key} must declare whether it is an outcome")
        if key not in heirs:
            anchor = by_id[entry.get("contact_from", entry["after"])]
            contact = (anchor.get("turn_in_npc") or anchor["npc"]).unwrap()
            bridge = author_report(entry, contact, int(anchor["scene_class"]))
            bridges.append(bridge)
            by_id[key] = tomlkit.item(bridge)
            if (followup := entry.get("followup")) is not None:
                extend_report_route(by_id[followup], [key])
    for key, entry in item_reports.items():
        if entry.get("selected", True) != (key in heirs):
            raise ValueError(f"Item report {key} must declare whether it is an outcome")
        if key not in heirs:
            anchor = by_id[entry.get("contact_from", entry["after"])]
            contact = (anchor.get("turn_in_npc") or anchor["npc"]).unwrap()
            bridge = author_item_report(entry, contact, int(anchor["scene_class"]))
            bridges.append(bridge)
            by_id[key] = tomlkit.item(bridge)
    if set(area_reports) & (by_id.keys() | set(keys)):
        raise ValueError("An authored area action would replace an existing mission")
    for entry in area_reports.values():
        if not entry.get("selected"):
            anchor = by_id[entry.get("contact_from", entry["after"])]
            contact = (anchor.get("turn_in_npc") or anchor["npc"]).unwrap()
            bridge = author_area_report(entry, contact, int(anchor["scene_class"]))
            bridges.append(bridge)
            by_id[entry["id"]] = tomlkit.item(bridge)
    for entry in pack.get("menus", []):
        key, parent = entry["id"], entry.get("after")
        anchor = by_id[entry.get("contact_from", parent)]
        contact = (anchor.get("turn_in_npc") or anchor["npc"]).unwrap()
        scene_class = int(anchor["scene_class"])
        if not contact.get("data_id") or contact.get("scene_class", scene_class) != scene_class:
            raise ValueError(f"Menu {key} requires an existing local reporting contact")
        menus[key] = menu = {
            "mission_id": key,
            "scene_class": scene_class,
            "npc": contact,
            "access": {"min_level": entry.get("minimum_level", 1)},
            "action": {
                "choose_branch": {
                    "left_mission_id": entry["left"],
                    "right_mission_id": entry["right"],
                    "left_deltas": entry["left_deltas"],
                    "right_deltas": entry["right_deltas"],
                }
            },
            "experience": entry["experience"],
            "silver": entry["silver"],
            "skill_soul": entry["skill_soul"],
        }
        if notices := entry.get("notice_ids"):
            menu["action"]["choose_branch"]["notice_ids"] = notices
        if excluded := entry.get("exclude"):
            menu["excluded_missions"] = excluded
        if entry["left"] == entry["right"]:
            menu["action"]["choose_branch"]["shared_successor"] = True
        if others := entry.get("other_parents"):
            menu["prerequisite_any_of"] = [parent, *others]
        else:
            menu["prerequisite_id"] = parent if parent is not None else {"json_null": True}
        for heir in dict.fromkeys((entry["left"], entry["right"])):
            if heir in replacements:
                continue
            if heir in reports:
                report = reports[heir]
                if report["after"] != key:
                    raise ValueError(f"Menu {key} cannot select report {heir}")
                bridges.append(author_report(report, contact, scene_class))
            elif heir in item_reports:
                report = item_reports[heir]
                if report["after"] != key:
                    raise ValueError(f"Menu {key} cannot select item report {heir}")
                bridges.append(author_item_report(report, contact, scene_class))
            elif heir in area_reports:
                report = area_reports[heir]
                if not report.get("selected") or report["after"] != key:
                    raise ValueError(f"Menu {key} cannot select area report {heir}")
                bridges.append(author_area_report(report, contact, scene_class))
            elif heir == entry.get("client_report"):
                if heir in by_id:
                    raise ValueError(f"Menu {key} would replace the existing client report {heir}")
                bridges.append(
                    {
                        "mission_id": heir,
                        "scene_class": scene_class,
                        "npc": {"json_null": True},
                        "turn_in_npc": contact,
                        "prerequisite_id": key,
                        "choice_prerequisite": key,
                        "action": {"speak": True},
                        "experience": 2,
                        "silver": 3,
                    }
                )
            elif heir in by_id:
                existing = by_id[heir]
                action = existing.get("action", {})
                operation = action.get("item_operation", {})
                issued_delivery = operation.get("kind") == "deliver" and operation.get("issue_at_accept") is True
                if {"choice_prerequisite", "choice_alternative"} & existing.keys() or not (
                    action == {"speak": True}
                    or action.keys()
                    in ({"pay_silver"}, {"position", "radius"}, {"position", "radius", "requires_interaction"})
                    or issued_delivery
                ):
                    raise ValueError(f"Menu {key} needs a compatible installed heir for {heir}")
                existing.update(choice_prerequisite=key, choice_alternative=True)
            else:
                trials[key] = menu
        for route in entry.get("followups", []):
            after = route["after"] if isinstance(route["after"], list) else [route["after"]]
            extend_report_route(by_id[route["id"]], after)
        if fee_id := entry.get("continuing_fee"):
            fee = by_id[fee_id]
            outcomes = {entry["left"], entry["right"]}
            if fee["action"].keys() != {"pay_silver"} or fee.get("prerequisite_id") not in outcomes:
                raise ValueError(f"Menu {key} cannot preserve the existing payment route for {fee_id}")
            fee.pop("prerequisite_id")
            fee["prerequisite_any_of"] = sorted(outcomes)
    bind_selected_reports(by_id, menus, replacements)
    return menus, bridges, trials


@cache_catalog_reads()
def compile_package(config, pack_path, battle_config, output, combat_output, *, apk=None, schema=None):
    """Compile and reload the paired world and combat files before publishing either.

    Args:
        config: Base map, base combat profile and runtime support documents, in order.
        pack_path: Authored menu and continuation definitions.
        battle_config: Directory of the authored battle and balance rules.
        output: New sibling map file.
        combat_output: New sibling combat file.
        apk: Optional local client package for native countdowns and private arrivals.
        schema: Matching numeric table definitions for the package.

    Returns:
        Added quest IDs and the resulting count of ordinary assignments.

    Raises:
        ValueError: An authored route, companion profile or output path is invalid.
        OSError: An input or output file could not be opened.
    """
    world_file, combat_file, *support = config
    for source, target in ((world_file, output), (combat_file, combat_output)):
        if source.parent != target.parent or target.exists():
            raise ValueError("Write new output files beside their respective world and combat source")
    pack = read_profile_document(pack_path)
    settings, primary, options = load_profile(config)
    root = settings["game_profession_cdn_root"]
    graph = validate_sources(root, pack, apk=apk, schema=schema)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    automatic = (options.get("progression") or {}).get("automatic") or {}
    cap = automatic.get("max_auto_level", 1)
    trial_policy = pack.get("trials", {})
    gate_groups = [pack.get(group, []) for group in ("menus", "client_entries", "area_reports", "reports", "journeys")]
    gate_groups.extend(trial_policy.get(group, []) for group in ("starts", "outcomes", "continuations"))
    if any(entry.get("minimum_level", 1) > cap for group in gate_groups for entry in group):
        raise ValueError(f"The available level cap {cap} cannot reach this package's admissions")
    existing = parse_missions(options["quest"])
    world = tomlkit.parse(world_file.read_text(encoding="utf-8-sig"))
    combat = tomlkit.parse(combat_file.read_text(encoding="utf-8-sig"))
    profiles = world["scenario"]["profiles"]
    starts, early_actors, early_targets = build_menu_trials(root, trial_policy, "starts", graph, scenes, existing, {})
    menus, confirmations, trials = author_choices([*profiles["quest"], *map(tomlkit.item, starts)], pack)
    for menu in menus.values():
        contact = menu["npc"]
        scene = scenes[menu["scene_class"]]
        if not any(
            npc.data_id == contact["data_id"] and npc.position[::2] == tuple(contact["position"][::2])
            for npc in scene.npcs
        ):
            raise ValueError(f"Menu {menu['mission_id']} requires its active local NPC")
    if trial_policy:
        prior = existing | {row["mission_id"]: parse_mission(dict(row, prerequisite_id=None), None) for row in starts}
        selected = {key: parse_mission(row, None) for key, row in trials.items()}
        battles, actors, targets = build_menu_trials(root, trial_policy, "outcomes", graph, scenes, prior, selected)
    else:
        battles, actors, targets = (
            build_choice_battles(root, battle_config, scenes, existing, trials) if trials else ([], {}, [])
        )
    with cache_route_searches():
        for report in confirmations:
            if area := report.get("area_prerequisite"):
                scene = scenes[report["scene_class"]]
                origin = tuple(report["npc"]["position"])
                for step in area["areas"]:
                    route = route_to(scene, origin, MissionArea(tuple(step["position"]), step["radius"]), dry_only=True)
                    origin = route[-1] if route else origin
                npc = report["npc"]
                route_to(scene, origin, MissionArea(tuple(npc["position"]), npc["radius"]), dry_only=True)
    added = [*starts, *menus.values(), *confirmations, *battles]
    if trial_policy.get("continuations"):
        mounted = existing | {row["mission_id"]: parse_mission(row, None) for row in added}
        continuations, continuing_actors, continuing_targets = build_menu_trials(
            root, trial_policy, "continuations", graph, scenes, mounted, {}
        )
        rows = {row["mission_id"]: row for row in profiles["quest"]}
        for entry in trial_policy["continuations"]:
            if (followup := entry.get("followup")) is not None:
                extend_report_route(rows[followup], [entry["id"]])
        for scene, residents in continuing_actors.items():
            actors.setdefault(scene, []).extend(residents)
        targets.extend(continuing_targets)
        added.extend(continuations)
    if pack.get("journeys"):
        routes = [Journey.model_validate(row) for row in pack["journeys"]]
        mounted = existing | {row["mission_id"]: parse_mission(row, None) for row in added}
        arrivals, layouts = build_journeys(root, routes, scenes, mounted, apk=apk, schema=schema)
        add_journey_followups(profiles["quest"], routes)
        added.extend(arrivals)
        profiles["extra_scene"].extend(map(tomlkit.item, layouts))
    profiles["quest"] = order_quests([*profiles["quest"], *map(tomlkit.item, added)])
    for scene, residents in early_actors.items():
        actors.setdefault(scene, []).extend(residents)
    append_scene_actors(world, actors)
    combat["scenario"]["profiles"]["combat"]["targets"].extend(tomlkit.item([*early_targets, *targets]))
    with staged_toml(world_file, world) as candidate, staged_toml(combat_file, combat) as battle:
        _, _, options = load_profile([candidate, battle, *support])
        missions = parse_missions(options["quest"])
        additions = {row["mission_id"] for row in added}
        if missions.keys() != existing.keys() | additions:
            raise ValueError("The package changed the existing mission inventory")
        created = []
        try:
            for path, staged in ((output, candidate), (combat_output, battle)):
                with path.open("xb") as share:
                    created.append(path)
                    share.write(staged.read_bytes())
        except OSError:
            for path in created:
                path.unlink()
            raise
    return {"added": [row["mission_id"] for row in added], "ordinary_rules": len(missions)}


def main():
    """Compile two new sibling profiles from local author assignments and resources."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World, combat, then support files")
    for option in ("pack", "battle-config", "output", "combat-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--apk", type=Path, help="Local client package for countdowns and private arrivals")
    parser.add_argument("--schema", type=Path, help="Matching numeric schema for countdowns and private arrivals")
    args = parser.parse_args()
    print(
        json.dumps(
            compile_package(
                [path.resolve() for path in args.config],
                args.pack,
                args.battle_config,
                args.output.resolve(),
                args.combat_output.resolve(),
                apk=args.apk,
                schema=args.schema,
            )
        )
    )


if __name__ == "__main__":
    main()
