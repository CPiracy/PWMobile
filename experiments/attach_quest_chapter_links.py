"""Restore reciprocal CDN chapter links while retaining earned local entrances."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

import tomlkit
from attach_quest_dialogues import load_profile
from attach_quest_letters import join_chapter
from attach_quest_rank_ladder import publish_ladder
from audit_mission_limits import load_tables
from pydantic import Field

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_links, read_mission_server_rows
from pwm.config.profile_fields import Id
from pwm.game.global_missions import parse_missions


class Chapter(Model):
    """Select an installed chapter and pin the local receipt it must still accept."""

    id: Id
    previous: Id


class Bridges(Model):
    """Limit the repair to manually reviewed public handoffs."""

    chapters: list[Chapter] = Field(min_length=1)


def source_parent(key, links, limit):
    """Read an unbranched server handoff from both directions of the graph.

    Args:
        key: Installed successor.
        links: Locale-checked links and client flags.
        limit: Numeric admission fields for the successor.

    Returns:
        The sole required predecessor shared by both tables.

    Raises:
        ValueError: A prerequisite, branch or source restriction needs review.
    """
    parents = [value for value in limit["m_PreMisIDOr"] if value > 0]
    for name, value in limit.items():
        if name in {"m_Id", "m_LowLevel", "m_PreMisIDOr"}:
            continue
        if any(entry != -1 for entry in (value if isinstance(value, list) else [value])):
            raise ValueError(f"Unreviewed source restriction {name} for {key}")
    if len(parents) != 1 or limit["m_LowLevel"] < 1:
        raise ValueError(f"Ambiguous source admission for {key}")
    parent = parents[0]
    if (
        parent == key
        or parent not in links
        or links[parent][0]
        or links[key][0]
        or list(links[parent][1].values()) != [key]
    ):
        raise ValueError(f"No reciprocal server handoff to {key}")
    return parent


def apply_links(rows, previous, chapters, parents):
    """Add the new earned paths without removing eligibility on older saves.

    Args:
        rows: Mutable world rows by mission ID.
        previous: All previously loaded missions.
        chapters: Approved changes with their expected existing entrances.
        parents: Reciprocal source predecessors by successor.

    Returns:
        The changed definitions for full profile validation.

    Raises:
        ValueError: A definition is outside the editable world or no longer matches.
    """
    if len(chapters) != len(parents) or {item.id for item in chapters} != parents.keys():
        raise ValueError("Duplicate or missing chapter links")
    for item in chapters:
        key, parent = item.id, parents[item.id]
        quest = previous.get(key)
        if (
            key not in rows
            or quest is None
            or parent not in previous
            or parent in (item.previous, key)
            or quest.prerequisite_id != item.previous
            or quest.access is not None
            or quest.excluded_missions
            or quest.choice_prerequisite is not None
            or quest.repeat_daily
            or previous[parent].repeat_daily
        ):
            raise ValueError(f"Recheck installed admission for {key}")
    changed = {}
    for key, parent in parents.items():
        quest, row = previous[key], rows[key]
        if previous[parent].prerequisite_id == key:
            permits = (quest.prerequisite_id, parent)
            row["prerequisite_id"] = {"json_null": True}
            row["access"] = {"any_of": list(permits)}
            changed[key] = replace(quest, prerequisite_id=None, access=MissionAccess(any_of=permits))
        else:
            changed[key] = join_chapter(row, quest, parent)
    return changed


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output):
    """Check all links and reload the complete composition before publishing.

    Args:
        configs: Editable world followed by its support layers.
        policy: Approved local chapters.
        apk: Local numeric table source.
        schema: Layout for the selected release.
        output: New sibling world path.

    Returns:
        Added entrances and the final number of loaded ordinary quests.

    Raises:
        ValueError: The output conflicts with the inputs or resource versions differ.
    """
    owner = configs[0]
    if output.parent != owner.parent or output in configs or output.exists():
        raise ValueError("Choose a new sibling world")
    launch, _, options = load_profile(configs)
    previous = parse_missions(options["quest"])
    root = Path(launch["game_profession_cdn_root"])
    links, refs = read_mission_links(root), read_mission_server_rows(root)
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("MisBase", "MisLimit"))
    parents = {}
    for item in policy.chapters:
        key = item.id
        limit_id = int(refs[key]["LimitID"])
        if tables["MisBase"][0][key]["m_LimitID"] != limit_id:
            raise ValueError(f"Source admission mismatch for {key}")
        parents[key] = source_parent(key, links, tables["MisLimit"][0][limit_id])
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    rows = {row["mission_id"]: row for row in document["scenario"]["profiles"]["quest"]}
    changed = apply_links(rows, previous, policy.chapters, parents)
    publish_ladder(configs, document, previous, changed, set(), output)
    return {"parents": parents, "loaded": len(previous)}


def main(argv=None):
    """Build the approved handoffs on the supplied world.

    Args:
        argv: Optional arguments for a direct invocation.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World first, then support layers")
    for option in ("pack", "apk", "schema", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    policy = Bridges.model_validate(read_profile_document(args.pack))
    report = attach([path.resolve() for path in args.config], policy, args.apk, args.schema, args.output.resolve())
    print(json.dumps(report))


if __name__ == "__main__":
    main()
