"""Deliver one-time letters to eligible characters and connect their existing chapters."""

import argparse
import json
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches
from attach_quest_attuned import contact, native_bonus
from attach_quest_defeats import CONTACT_RADIUS
from attach_quest_dialogues import contact_point, load_profile
from attach_quest_progression_levels import grounded_position
from attach_quest_rank_ladder import publish_ladder
from attach_quest_veteran_reports import selected_reward_catalog
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id
from pwm.game.global_missions import parse_missions
from pydantic import Field


class Letter(Model):
    """Specify client-only steps that may be bridged at a public mailbox."""

    id: Id
    after: Id | None = None
    tutorials: list[Id] = Field(default_factory=list)
    before_chapter: list[Id] = Field(default_factory=list)
    recipient: bool = False


class Correspondence(Model):
    """Select authored letters and their approved local routes."""

    letters: list[Letter] = Field(min_length=1)


def resolve_route(letter, links, limit, installed):
    """Resolve the nearest server receipts without skipping a playable checkpoint.

    Args:
        letter: Approved client tutorial bridges.
        links: Current numeric mission graph.
        limit: Admission fields for the incoming letter.
        installed: Server missions available before this pack.

    Returns:
        Access conditions and the first playable successor.

    Raises:
        ValueError: A route skips gameplay, branches ambiguously or changes admission.
    """
    key = letter.id
    client, _, pair = links[key]
    parents = [value for value in limit["m_PreMisIDOr"] if value > 0]
    level = limit["m_LowLevel"]
    if (
        client
        or pair not in ((3, 3), (4, 3), (12, 3))
        or key in installed
        or level < 1
        or limit.get("m_IsLoop", 0) > 0
        or any(
            value > 0
            for name in ("m_PreMisIDAnd", "m_PreMisIDNot")
            for value in limit.get(name, ())
        )
        or len(parents) > 1
        or bool(letter.after) != bool(letter.tutorials)
        or any(
            not links[step][0] for step in (*letter.tutorials, *letter.before_chapter)
        )
    ):
        raise ValueError(f"Unverified delivery conditions for {key}")
    access = {"min_level": level}
    if letter.tutorials:
        route = [letter.after, *letter.tutorials, key]
        if parents != letter.tutorials[-1:] or any(
            b not in links[a][1].values() for a, b in pairwise(route)
        ):
            raise ValueError(f"Missing tutorial route to {key}")
        parents = [letter.after]
    if parents:
        if parents[0] not in installed or links[parents[0]][0]:
            raise ValueError(f"Missing prior receipt for {key}")
        access["all_of"] = parents
    chapter = key
    for expected in [*letter.before_chapter, None]:
        branches = list(links[chapter][1].values())
        if len(branches) != 1 or expected is not None and branches[0] != expected:
            raise ValueError(f"Ambiguous chapter after {key}")
        chapter = branches[0]
    if chapter not in installed or links[chapter][0]:
        raise ValueError(f"Missing playable chapter {chapter}")
    return access, chapter


def letter_recipient(root, key, record, scene):
    """Use only the original contact when the same model appears at several sites."""
    model = int(record["ComitNpcDataID"])
    facts = localized_rows(
        root, "NpcAttr", {model}, ("ForceId", "Level", "CombatNPC"), integers=True
    )[model]
    if (
        int(record["ComitIsFly"])
        or int(facts["CombatNPC"]) == 1
        or int(facts["ForceId"]) > 1
    ):
        raise ValueError(f"Unavailable recipient for {key}")
    point = grounded_position(
        scene, [float(record[f"ComitPos{axis}"]) for axis in "XYZ"]
    )
    matches = [
        npc for npc in scene.npcs if npc.data_id == model and npc.position == point
    ]
    if len(matches) != 1:
        raise ValueError(
            f"No unique mounted recipient at the original location for {key}"
        )
    actor = matches[0]
    contact_point(scene, scene.spawn, actor, CONTACT_RADIUS)
    return actor


def join_chapter(row, original, key):
    """Add the letter to existing eligible entrances or gate a former placeholder."""
    if original.prerequisites:
        permits = (*original.prerequisites, key)
        row.pop("prerequisite_id", None)
        row["prerequisite_any_of"] = list(permits)
        return replace(original, prerequisite_id=None, prerequisite_any_of=permits)
    row["prerequisite_id"] = key
    return replace(original, prerequisite_id=key)


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, bag_output):
    """Publish a verified world and the bound gift items selected from its rewards.

    Args:
        configs: World, combat and auxiliary profiles.
        policy: Approved local chapter bridges.
        apk: Local numeric table source matching the CDN.
        schema: Table layout for this release.
        output: New sibling world.
        bag_output: New sibling bag.

    Returns:
        Installed letter IDs, known playable successors and count of effective rules.
    """
    if (
        output.parent != configs[0].parent
        or output in configs
        or output == bag_output
        or output.exists()
    ):
        raise ValueError("Choose new sibling world and bag files")
    launch, primary, options = load_profile(configs)
    previous = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    root = Path(launch["game_profession_cdn_root"])
    keys = {entry.id for entry in policy.letters}
    if len(keys) != len(policy.letters):
        raise ValueError("Duplicate letter")
    links, refs = read_mission_links(root), read_mission_server_rows(root)
    contacts = read_mission_contacts(root, keys)
    tables = {
        name: rows
        for name, (rows, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            ("MisBase", "MisBonus", "MisLimit"),
        ).items()
    }
    items, chapters = set(), {}
    additions = []
    for entry in policy.letters:
        key = entry.id
        source, base = refs[key], tables["MisBase"][key]
        if (
            int(source["AutoAccept"]) != 1
            or int(source["AutoComit"]) != 0
            or any(
                int(source[name]) != base["m_" + name]
                for name in ("LimitID", "BonusID")
            )
            or entry.recipient != (int(contacts[key]["ComitNpcDataID"]) > 0)
        ):
            raise ValueError(f"Mismatched letter metadata for {key}")
        access, chapter = resolve_route(
            entry, links, tables["MisLimit"][base["m_LimitID"]], previous
        )
        if chapter in chapters:
            raise ValueError(f"Duplicate chapter {chapter}")
        chapters[chapter] = key
        city = (
            int(contacts[key]["ComitNpcSceneID"])
            if entry.recipient
            else previous[chapter].scene_class
        )
        scene = scenes[city]
        if (
            scene.arrival_only
            or not scene.supports_public_return
            or not scene.require_ground_contact
        ):
            raise ValueError(
                f"The delivery city for {key} must be a grounded public map"
            )
        row = {
            "mission_id": key,
            "scene_class": city,
            "npc": {"json_null": True},
            "access": access,
            "can_abandon": False,
            "action": {"read_message": True, "deliver_on_arrival": True},
            **native_bonus(key, tables, award_experience=True),
        }
        if entry.recipient:
            actor = letter_recipient(root, key, contacts[key], scene)
            row["turn_in_npc"] = contact(actor, CONTACT_RADIUS)
        items.update(item["item_id"] for item in row.get("items", ()))
        additions.append(row)
    with selected_reward_catalog(configs, bag_output, items) as (owner, *extras):
        world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
        rows = world["scenario"]["profiles"]["quest"]
        changed = {
            row["mission_id"]: join_chapter(
                row, previous[row["mission_id"]], chapters[row["mission_id"]]
            )
            for row in rows
            if row["mission_id"] in chapters
        }
        if set(changed) != set(chapters):
            raise ValueError("A successor is not editable in this world")
        rows.extend(additions)
        publish_ladder([owner, *extras], world, previous, changed, keys, output)
    return {
        "added": sorted(keys),
        "loaded": len(previous) + len(keys),
        "chapters": sorted(chapters),
        "items": sorted(items),
    }


def main(argv=None):
    """Compile the selected one-time correspondence on a fresh world profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World first, then support layers",
    )
    for option in ("pack", "apk", "schema", "output", "bag-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    with cache_route_searches():
        report = attach(
            [path.resolve() for path in args.config],
            Correspondence.model_validate(read_profile_document(args.pack)),
            args.apk,
            args.schema,
            args.output.resolve(),
            args.bag_output.resolve(),
        )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
