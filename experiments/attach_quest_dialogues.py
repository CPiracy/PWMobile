"""Attach an authored dialogue pack to a new copy of a world launch profile."""

import argparse
import json
import os
import tomllib
from dataclasses import replace
from math import dist
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options, read_quest_profile
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions


def load_profile(config):
    """Resolve launch options and terrain from paths or loaded documents without opening the database."""
    files = config if isinstance(config, ConfigFiles) else ConfigFiles.load(config)
    settings = resolve_scenario(files)
    _, launch = parse_options(
        [],
        database=Path("unused.db"),
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=settings,
    )
    scene, options = game_options(launch)
    return settings, scene, options


def toml_values(value):
    """Preserve explicit nulls from legacy JSON rules using the server's TOML marker."""
    if value is None:
        return {"json_null": True}
    if isinstance(value, dict):
        return {key: toml_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [toml_values(item) for item in value]
    return value


def contact_point(scene, start, contact, radius):
    """Return a walkable point where this actor can be interacted with."""
    area = MissionArea(contact.position, radius)
    steps = route_to(scene, start, area, dry_only=True)
    return steps[-1] if steps else start


def build_dialogues(policy, scene):
    """Build authored quest chains and verify walking approaches between their contacts."""
    actors = {npc.server_id: npc for npc in scene.npcs}
    contacts = {name: actors[server_id] for name, server_id in policy["contacts"].items()}
    size, radius = policy["maximum_route_length"], policy["radius"]
    if type(size) is not int or size < 1:
        raise ValueError("maximum_route_length must be a positive integer")
    missions = []
    for route in policy["routes"].values():
        giver, recipient = (contacts[route[key]] for key in ("giver", "recipient"))
        if giver.data_id == recipient.data_id:
            raise ValueError("Dialogue routes require two distinct actor data IDs")
        start = contact_point(scene, scene.spawn, giver, radius)
        end = contact_point(scene, start, recipient, radius)
        contact_point(scene, end, giver, radius)
        quest_ids = route["missions"]
        for index, mission_id in enumerate(quest_ids):
            missions.append(
                {
                    "mission_id": mission_id,
                    "scene_class": scene.class_id,
                    "npc": {"data_id": giver.data_id, "position": list(giver.position), "radius": radius},
                    "turn_in_npc": {
                        "data_id": recipient.data_id,
                        "position": list(recipient.position),
                        "radius": radius,
                    },
                    "action": {"speak": True},
                    "prerequisite_id": quest_ids[index - 1] if index % size else None,
                    "experience": route["experience"],
                    "silver": route["silver"],
                }
            )
    ids = {row["mission_id"] for row in missions}
    if len(missions) != len(ids) or len(ids) != policy["mission_count"] or parse_missions(missions).keys() != ids:
        raise ValueError("Dialogue pack contains missing, duplicate or invalid missions")
    return missions, ids


def build_dialogue_followups(policy, scenes, previous):
    """Resolve explicit conversations in the same public world as their prerequisites.

    Args:
        policy: Authored public reports, actors, prerequisites, and payouts.
        scenes: Mounted scenes indexed by class.
        previous: Effective mission rules before adding the report pack.

    Returns:
        Ordered native mission definitions.

    Raises:
        ValueError: A contact, prerequisite, or its walking approach is invalid.
    """
    radius = policy["contact_radius"]
    known = dict(previous)
    rows = []
    with cache_route_searches():
        for rule in policy["reports"]:
            mission_id, scene_class = rule["mission_id"], rule["scene_class"]
            scene = scenes[scene_class]
            if mission_id in known or not scene.supports_public_return or not scene.require_ground_contact:
                raise ValueError(f"Dialogue follow-up {mission_id} requires a new quest in a public ground scene")
            parents = rule["prerequisites"]
            if not isinstance(parents, list) or not parents:
                raise ValueError(f"Dialogue follow-up {mission_id} needs a mounted public prerequisite")
            actors = {npc.server_id: npc for npc in scene.npcs if npc.force == 1}
            giver, recipient = (actors.get(rule[role]) for role in ("giver", "recipient"))
            if (
                giver is None
                or recipient is None
                or giver.data_id == recipient.data_id
                or dist(giver.position, recipient.position) <= radius * 2
            ):
                raise ValueError(f"Dialogue follow-up {mission_id} needs distinct reachable public contacts")
            start = contact_point(scene, scene.spawn, giver, radius)
            route_to(scene, start, MissionArea(recipient.position, radius), require_step=True, dry_only=True)
            for parent_id in parents:
                parent = known.get(parent_id)
                contact = parent.turn_in_npc if parent is not None else None
                if contact is None or contact.scene_class != scene_class or contact.area is None:
                    raise ValueError(f"Dialogue follow-up {mission_id} needs a mounted public prerequisite")
                path = route_to(scene, scene.spawn, contact.area, dry_only=True)
                contact_point(scene, path[-1] if path else scene.spawn, giver, radius)
            prerequisite = {"prerequisite_id": parents[0]} if len(parents) == 1 else {"prerequisite_any_of": parents}
            row = {
                "mission_id": mission_id,
                "scene_class": scene_class,
                "npc": {"data_id": giver.data_id, "position": list(giver.position), "radius": radius},
                "turn_in_npc": {"data_id": recipient.data_id, "position": list(recipient.position), "radius": radius},
                "action": {"speak": True},
                "experience": rule["experience"],
                "silver": rule["silver"],
                **prerequisite,
            }
            known[mission_id] = parse_mission(row, None)
            rows.append(row)
    return rows


def link_automatic_followups(rows, previous, additions, links, *, kind):
    """Set only the declared empty automatic links on installed public quests.

    Args:
        rows: Explicit authored rows before adding this pack.
        previous: Effective installed rules before writing.
        additions: Newly parsed mission rules.
        links: Existing parent IDs mapped to the new objectives.
        kind: Reading or delayed private visit accepted after the installed quest.

    Returns:
        Updated source rows and the exact expected installed rules.

    Raises:
        ValueError: A parent cannot open the requested new quest.
    """
    explicit = {row["mission_id"] for row in rows}
    expected = dict(previous)
    for parent_id, child_id in links.items():
        parent, child = previous.get(parent_id), additions.get(child_id)
        copy = child.copy_scene if child is not None else None
        compatible = child is not None and (
            child.read_message if kind == "reading" else
            child.npc is None and copy is not None and copy.entry_area is not None
            and len(copy.events) == 1 and copy.events[0].interaction is not None
        )
        if (
            parent_id not in explicit
            or parent is None
            or parent.auto_accept_next is not None
            or parent.turn_in_npc is None
            or parent.turn_in_npc.scene_class != parent.scene_class
            or not compatible
            or child.scene_class != parent.scene_class
            or child.prerequisites != (parent_id,)
        ):
            raise ValueError(f"Mission {parent_id} needs an empty {kind} follow-up to {child_id}")
        expected[parent_id] = replace(parent, auto_accept_next=child_id)
    return [
        row | {"auto_accept_next": links[row["mission_id"]]} if row["mission_id"] in links else row for row in rows
    ], expected


@cache_catalog_reads()
def attach_quests(config, output, build_pack, comment, *, with_previous=False, reading_links=None, visit_links=None):
    """Write a new launch profile only if its quest rules load unchanged.

    Args:
        config: Launch documents, beginning with the owner of the authored quest list.
        output: New launch document beside the quest owner.
        build_pack: Callable that receives loaded scenes by class and returns quest rows.
        comment: Source comment identifying the authored addition.
        with_previous: Pass the effective existing mission rules as a second builder argument.
        reading_links: Optional explicit links from installed reports to new readings.
        visit_links: Optional explicit links from installed reports to new private visits.

    Returns:
        Counts of original, added, and loaded missions.

    Raises:
        FileExistsError: The destination profile is already present.
        ValueError: The launch paths, quest identities, or resulting rules disagree.
    """
    owner, *extras = config
    quest_field = ("scenario", "profiles", "quest")
    if output in config or output.parent != owner.parent:
        raise ValueError("Output must be a new profile beside the original quest owner")
    if output.exists():
        raise FileExistsError(output)
    if ConfigFiles.load(config).owners.get(quest_field) != owner:
        raise ValueError("Pass the config that defines scenario.profiles.quest first")
    settings, primary, options = load_profile(config)
    before = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    rows = build_pack(scenes, before) if with_previous else build_pack(scenes)
    ids = {row["mission_id"] for row in rows}
    if not ids or len(ids) != len(rows):
        raise ValueError("Quest pack contains missing, duplicate or invalid missions")
    if overlap := before.keys() & ids:
        raise ValueError(f"Quest pack missions already present in the base profile: {sorted(overlap)}")
    parsed = {}
    previous_mission_id = None
    for row in rows:
        mission = parse_mission(row, previous_mission_id)
        parsed[mission.mission_id] = mission
        previous_mission_id = mission.mission_id
    base = read_quest_profile(settings["game_quest"])
    base = base if isinstance(base, list) else [base]
    if reading_links is not None:
        base, before = link_automatic_followups(base, before, parsed, reading_links, kind="reading")
    if visit_links is not None:
        base, before = link_automatic_followups(base, before, parsed, visit_links, kind="visit")
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    document["scenario"]["profiles"]["quest"] = toml_values([*base, *rows])
    document.add(tomlkit.comment(comment))
    text = tomlkit.dumps(document)

    with NamedTemporaryFile(dir=output.parent, suffix=".toml", delete=False) as stream:
        staging = Path(stream.name)
        stream.write(text.encode("utf-8"))
    try:
        _, _, combined = load_profile([staging, *extras])
        after = parse_missions(combined["quest"])
        if after != before | parsed:
            raise ValueError("The merged profile changed or omitted a quest rule")
        if os.name == "nt":
            staging.rename(output)
        else:
            output.hardlink_to(staging)
    finally:
        staging.unlink(missing_ok=True)
    return {"base": len(before), "added": len(ids), "loaded": len(after)}


def attach_dialogues(config, policy, output):
    """Write the authored dialogue pack with every existing quest rule intact.

    Args:
        config: Launch documents starting with the quest owner.
        policy: Authored dialogue routes, actor bindings, and rewards.
        output: Destination beside the quest owner.

    Returns:
        Mission counts and the dialogue scene class or classes.
    """
    if "reports" in policy:

        def build_followups(scenes, previous):
            """Resolve explicit report chains with mounted prerequisites."""
            return build_dialogue_followups(policy, scenes, previous)

        report = attach_quests(
            config,
            output,
            build_followups,
            "Includes authored dialogue follow-ups on public maps.",
            with_previous=True,
        )
        return report | {"scenes": sorted({row["scene_class"] for row in policy["reports"]})}
    scene_class = policy["scene_class"]

    def build(scenes):
        """Resolve the authored pack's single dialogue scene."""
        if scene_class not in scenes:
            raise ValueError(f"Dialogue scene {scene_class} is not loaded")
        rows, _ = build_dialogues(policy, scenes[scene_class])
        return rows

    report = attach_quests(config, output, build, "Includes the authored dialogue pack. Rewards are test values.")
    return report | {"scene": scene_class}


def main():
    """Compile an authored dialogue pack using the operator's mounted profiles."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_dialogues([path.resolve() for path in args.config], policy, args.output.resolve())
    print(json.dumps(report))


if __name__ == "__main__":
    main()
