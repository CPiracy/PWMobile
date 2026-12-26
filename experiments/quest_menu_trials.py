"""Build numeric combat prerequisites and outcomes for an authored menu pack."""

import csv

from attach_quest_defeats import build_clear_trials
from pwm.config.mission_catalog import localized_rows, predecessor_links, progress_counts
from quest_campaign import mounted_opponents


def combat_variant(root, mission_id, variant):
    """Require the catalog's peaceful contact and the requested enemy to name the same actor."""
    column = "TarNpcDataID0"
    original = localized_rows(root, "MisDictionary", {mission_id}, (column,), integers=True)[mission_id][column]
    ids = {original, str(variant)}
    paths = sorted((root / "UpdateResPackage/ResData").glob("*/Table/NpcAttr_JD.txt"))
    if not paths or len(ids) != 2:
        raise ValueError(f"Trial {mission_id} needs a distinct mounted actor variant")
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            names = {row["Id"]: row["Name"] for row in rows if row["Id"] in ids}
        if names.keys() != ids or len(set(names.values())) != 1 or not all(names.values()):
            raise ValueError(f"Trial {mission_id} actor variant differs in {path}")
    return [variant]


def build_menu_trials(root, policy, group, graph, scenes, previous, menus):
    """Validate the mounted battles and attach their assigned personal opponents."""
    entries = policy.get(group, [])
    if not entries:
        return [], {}, []
    by_id = {entry["id"]: entry for entry in entries}
    incoming = predecessor_links(graph, by_id)
    counters = progress_counts(root, set(by_id))
    models = mounted_opponents(
        root,
        [
            dict(
                entry,
                opponents=combat_variant(root, entry["id"], entry["combat_variant"])
                if "combat_variant" in entry
                else "cdn",
            )
            for entry in entries
        ],
    )
    trials = []
    jobs = sorted({job for scene in scenes.values() for job in scene.start_professions})
    for key, entry in by_id.items():
        parent = entry.get("after")
        known_menu = menus.get(parent)
        if (
            graph[key][0]
            or graph[key][2][1] != 7
            or counters.get(key) != [1] * len(models[key])
            or (group == "starts" and (parent is not None or incoming[key]))
            or (
                group == "continuations"
                and (
                    parent is None
                    or set(incoming[key]) != {parent}
                    or (entry.get("followup") is not None and entry["followup"] not in graph[key][1].values())
                )
            )
            or (
                group == "outcomes"
                and (known_menu is None or key not in known_menu.choice or parent not in incoming[key])
            )
        ):
            raise ValueError(f"Trial {key} has no matching numeric battle or admission")
        trials.append(
            {
                "id": key,
                "room": policy["room"],
                "opponents": models[key],
                "opponent_hp": entry["hp"],
                "predecessors": [parent] if parent is not None else [],
                "professions": jobs,
                "min_level": entry.get("minimum_level", 1),
                "experience": entry["experience"],
                "silver": entry["silver"],
            }
        )
    rows, actors, targets = build_clear_trials(
        {
            "trials": trials,
            "arenas": [{"room": policy["room"], "contact": policy["contact"]}],
            "mission_count": len(entries),
            "actor_base": policy["actor_base"],
            "slots_per_trial": policy["slots_per_trial"],
        },
        scenes,
        previous | menus,
    )
    for row in rows:
        entry = by_id[row["mission_id"]]
        row["skill_soul"] = entry["skill_soul"]
        if group == "starts":
            row["access"]["min_level"] = entry.get("minimum_level", 1)
            row["prerequisite_id"] = {"json_null": True}
        elif group == "outcomes":
            row.pop("access")
            row["choice_prerequisite"] = entry["after"]
    return rows, actors, targets
