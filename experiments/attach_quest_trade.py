"""Compose a separate world profile that runs a daily exchange on public ground."""

import argparse
import json
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import tomlkit
from acceptance_navigation import dry_step, route_to
from attach_quest_dialogues import load_profile
from compile_quest_trade_plan import compile_trade_plan
from pydantic import Field
from quest_source_spawns import compact_route

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_trade_cycle import TradeCycle, TradePrerequisite
from pwm.config.profile_fields import Distance, Id, Point
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions


class TradeRoute(Model):
    """Local placement for the ten compatible merchant markers on one public map."""

    scene_class: Id
    first_server_id: Id
    radius: Distance
    merchants: list[Point] = Field(min_length=10, max_length=10)


def trade_walks(scene, start, contacts):
    """Prove continuous dry movement between the start and each ordered contact.

    Args:
        scene: Registered public terrain used by normal movement.
        start: Last confirmed position before the first leg.
        contacts: Trade contacts in the order they are visited.
    Returns:
        Each leg's checked wire waypoints.
    """
    walks = []
    for contact in contacts:
        area = MissionArea(tuple(contact.position), contact.radius)
        path = route_to(scene, start, area, dry_only=True)
        short = compact_route(scene, start, path)
        if all(dry_step(scene, a, b) for a, b in pairwise((start, *short))):
            path = short
        walks.append(path)
        if path:
            start = path[-1]
    return walks


def merchant_additions(route, scenes, data_ids):
    """Reuse only an identical, unambiguous actor already on the trade route.

    Args:
        route: Public merchant positions in traversal order.
        scenes: All maps whose actor IDs share the world namespace.
        data_ids: Expected merchant models in route order.

    Returns:
        New inline actors to append, excluding verified existing contacts.

    Raises:
        ValueError: A contact is off the surface or conflicts with another actor.
    """
    scene = scenes[route.scene_class]
    actor_ids = range(route.first_server_id, route.first_server_id + len(data_ids))
    if len(set(data_ids)) != len(data_ids) or actor_ids.stop > 2**31:
        raise ValueError("The authored trade contacts need distinct, available actor IDs in their scene")
    additions = []
    for server_id, data_id, position in zip(actor_ids, data_ids, route.merchants, strict=True):
        point = tuple(position)
        if not scene.accepts_entry_position(point, scene.ground_profile) or scene.ground.in_water(point):
            raise ValueError(f"Trade contact {data_id} is off the dry public surface")
        matches = [
            (city.class_id, npc)
            for city in scenes.values()
            for npc in city.npcs
            if npc.server_id == server_id or (city is scene and npc.data_id == data_id)
        ]
        if not matches:
            additions.append({"server_id": server_id, "data_id": data_id, "position": position, "level": 1, "force": 1})
        elif matches != [(scene.class_id, SceneNpc(server_id, data_id, point, 1, 1))]:
            raise ValueError(f"Trade contact {data_id} conflicts with an existing actor")
    return additions


def author_cycle(plan, route, scenes):
    """Place the shared contact circuit and retain the compiled trading rules.

    Args:
        plan: Trade plan compiled from local compatibility IDs and authored balance.
        route: Public map and local merchant positions.
        scenes: Resolved public scene profiles before adding any merchants.
    Returns:
        Runtime trade cycle, new actor records and the per-leg dry waypoints.
    Raises:
        ValueError: The route conflicts with an actor or a position cannot be used.
    """
    scene = scenes[route.scene_class]
    if not scene.supports_public_return or scene.arrival_only or not scene.require_ground_contact or not scene.ground:
        raise ValueError("The authored trade circuit requires accessible public terrain")
    data_ids = [step.giver.npc_id for step in plan.variants[0].steps]
    actors = merchant_additions(route, scenes, data_ids)
    document = plan.model_dump(include=set(TradeCycle.model_fields), exclude_none=True)
    document["policy"]["calendar"] = "world_day"
    positions = dict(zip(data_ids, route.merchants, strict=True))
    for variant in document["variants"]:
        for step in variant["steps"]:
            for name in ("giver", "recipient"):
                old = step[name]
                old.update(
                    scene_id=scene.class_id,
                    position=positions[old["npc_id"]],
                    radius=route.radius,
                )
            step["route_status"] = "in_scene_unverified"
    cycle = TradeCycle.model_validate(document)
    steps = cycle.variants[0].steps
    approach, *walks = trade_walks(scene, scene.spawn, [steps[0].giver, *(step.recipient for step in steps)])
    if not all(walks):
        raise ValueError("Each distinct trade contact must require a checked walk")
    return cycle, actors, (approach, *walks)


def follow_up_gates(cycle, ordinary, replaced):
    """Translate ordinary successors of a terminal into paid trade prerequisites.

    Args:
        cycle: Compiled runtime rotations with their final mission IDs.
        ordinary: Original resolved ordinary quest definitions.
        replaced: Inline ordinary assignments moving to the trade journal.
    Returns:
        The gate for each ordinary successor whose terminal is being replaced.
    Raises:
        ValueError: Another ordinary quest would lose or change its prerequisite.
    """
    previous = parse_missions(ordinary)
    terminals = {variant.steps[-1].mission_id for variant in cycle.variants}
    gated = {
        key: TradePrerequisite(family_id=cycle.statistics_id, mission_id=quest.prerequisite_id)
        for key, quest in previous.items()
        if key not in replaced and quest.prerequisite_id in terminals
    }
    remaining = []
    for row in ordinary:
        key = row["mission_id"]
        if key not in replaced:
            gate = gated.get(key)
            remaining.append(
                row if gate is None else row | {"prerequisite_id": None, "trade_prerequisite": gate.model_dump()}
            )
    expected = {
        key: replace(quest, prerequisite_id=None, trade_prerequisite=gated[key]) if key in gated else quest
        for key, quest in previous.items()
        if key not in replaced
    }
    if parse_missions(remaining) != expected:
        raise ValueError("The replacement would change other ordinary missions")
    return gated


def attach(profiles, policy_dir, route_path, output):
    """Move all forty ordinary assignments to an opt-in trade schedule in a new file.

    Args:
        profiles: Original maps document followed by supporting launch profiles.
        policy_dir: Existing authored balance and trade policy directory.
        route_path: Independent local placement for the ten trade contacts.
        output: Unused destination beside the maps document to preserve relative paths.
    Returns:
        The attached roots and the number of validated movements per leg.
    Raises:
        ValueError: The source or replacement is incomplete or conflicts with existing settings.
        FileExistsError: The destination already exists.
    """
    if output.parent.resolve() != profiles[0].parent.resolve():
        raise ValueError("Write the new profile beside the original so its relative inputs keep working")
    if output.exists():
        raise FileExistsError(output)
    launch, primary, options = load_profile(profiles)
    root = Path(launch["game_profession_cdn_root"])
    scenes = {city.class_id: city for city in (primary, *options["extra_scenes"])}
    plan = compile_trade_plan(root, policy_dir / "quest-balance.toml", policy_dir / "quest-trade-plan.toml")
    route = TradeRoute.model_validate(read_profile_document(route_path))
    cycle, actors, walks = author_cycle(plan, route, scenes)
    for step in cycle.variants[0].steps:
        token = options["bag"].items.get(step.debit.item_id)
        if token is None or token.max_stack != 1 or not token.bound:
            raise ValueError(f"Trade token {step.debit.item_id} needs a single bound slot in the existing catalog")
    document = tomlkit.parse(profiles[0].read_text(encoding="utf-8-sig"))
    profile = document["scenario"]["profiles"]
    if launch.get("game_mission_trade") is not None:
        raise ValueError("The original profile already has an exchange schedule")
    replaced = {step.mission_id for variant in cycle.variants for step in variant.steps}
    quests = profile["quest"]
    remove = [i for i, quest in enumerate(quests) if quest.get("mission_id") in replaced]
    if len(remove) != len(replaced) or {quests[i]["mission_id"] for i in remove} != replaced:
        raise ValueError("Every recurring mission must replace exactly one inline ordinary assignment")
    gated = follow_up_gates(cycle, options["quest"], replaced)
    if not gated.keys() <= {row["mission_id"] for row in quests}:
        raise ValueError("Every ordinary trade successor must be inline in the maps profile")
    for row in quests:
        if gate := gated.get(row["mission_id"]):
            row["prerequisite_id"] = {"json_null": True}
            row["trade_prerequisite"] = gate.model_dump()
    for index in reversed(remove):
        del quests[index]
    location = next(
        (city for city in [profile["scene"], *profile["extra_scene"]] if city["class_id"] == route.scene_class),
        None,
    )
    if location is None:
        raise ValueError("The authored trade scene must be inline in the maps profile")
    for actor in actors:
        location["npcs"].append(tomlkit.item(actor))
    profile["mission_trade"] = cycle.model_dump(exclude_none=True)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(tomlkit.dumps(document))
    return {
        "roots": [variant.root_mission_id for variant in cycle.variants],
        "replaced_ordinary": len(remove),
        "trade_follow_ups": {key: gate.mission_id for key, gate in gated.items()},
        "scene_class": route.scene_class,
        "moves": [len(walk) for walk in walks],
    }


def main(argv=None):
    """Write an independent profile with its unchanged supporting layers.

    Args:
        argv: Optional arguments following the CLI contract.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile",
        type=Path,
        action="append",
        required=True,
        help="Maps first, then support profiles",
    )
    parser.add_argument(
        "--policy-dir",
        required=True,
        type=Path,
        help="Existing balance and trade rules",
    )
    parser.add_argument("--route", required=True, type=Path, help="Authored contact placement")
    parser.add_argument("--output", required=True, type=Path, help="New sibling of the maps profile")
    args = parser.parse_args(argv)
    print(
        json.dumps(
            attach(args.profile, args.policy_dir, args.route, args.output),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
