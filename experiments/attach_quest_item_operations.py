"""Attach authored item operations to a mounted acceptance world."""

import argparse
import json
import tomllib
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import attach_quests, contact_point, load_profile
from pwm.config.documents import ConfigFiles
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea
from pwm.game.navigation import wire_height


def build_gather_quests(policy, scenes, radius):
    """Bind the authored succession of gathering counts to a reachable real node.

    Args:
        policy: Authored gather counts and their native craft profile.
        scenes: Mounted scenes keyed by their numeric class.
        radius: Contact interaction threshold in world units.

    Returns:
        Native quests counting successful operations on the configured node.
    """
    source = policy["craft"]["source"]
    scene = scenes[source["scene_class"]]
    npc = next((npc for npc in scene.npcs if npc.server_id == policy["contact"]), None)
    if npc is None or npc.force != 1 or not scene.require_ground_contact or not scene.supports_public_return:
        raise ValueError("The gather quest needs a peaceful contact on a public ground scene")
    start = contact_point(scene, scene.spawn, npc, radius)
    area = MissionArea(tuple(source["position"]), source["radius"])
    route = route_to(scene, start, area, require_step=True, dry_only=True)
    contact_point(scene, route[-1], npc, radius)
    contact = {"data_id": npc.data_id, "position": list(npc.position), "radius": radius}
    operation = {
        "kind": "gather",
        "item_id": source["item_id"],
        "source_id": source["pos_id"],
        "scene_class": scene.class_id,
        "count_by": "operations",
    }
    rows = []
    previous = None
    for step in policy["steps"]:
        rows.append(
            {
                "mission_id": step["mission_id"],
                "scene_class": scene.class_id,
                "npc": contact,
                "turn_in_npc": contact,
                "prerequisite_id": previous,
                "experience": step["experience"],
                "silver": step["silver"],
                "action": {"item_operation": operation | {"count": step["count"]}},
            }
        )
        previous = step["mission_id"]
    return rows


def build_item_quests(policy, scenes):
    """Resolve the public barter station and preserve each chain's token order.

    Args:
        policy: Authored contacts, dependencies, item rules, and nominal payouts.
        scenes: Mounted scenes keyed by their numeric class.

    Returns:
        Native item quests, new scene actors, and their shared combat targets.

    Raises:
        ValueError: A contact, scope, or ordered barter chain is invalid.
    """
    station = policy["contact"]
    scene = scenes[station["scene_class"]]
    npc = next((npc for npc in scene.npcs if npc.server_id == station["server_id"]), None)
    if npc is None or npc.force != 1 or not scene.require_ground_contact or not scene.supports_public_return:
        raise ValueError("The barter station requires a peaceful contact on a public ground scene")
    radius = station["radius"]
    start = contact_point(scene, scene.spawn, npc, radius)
    contact = {"data_id": npc.data_id, "position": list(npc.position), "radius": radius}
    barter = policy["barter"]
    tokens = barter["tokens"]
    if len(tokens) != len(set(tokens)) or not tokens:
        raise ValueError("The barter requires distinct payment and receipt tokens")
    rows = []
    for chain in barter["chains"]:
        if len(chain) != len(tokens) - 1:
            raise ValueError("The barter chain must use every token exactly once in order")
        previous = None
        for mission, payment, receipt in zip(chain, tokens[:-1], tokens[1:], strict=True):
            rows.append(
                {
                    "mission_id": mission,
                    "scene_class": scene.class_id,
                    "npc": contact,
                    "turn_in_npc": contact,
                    "prerequisite_id": previous,
                    "experience": barter["experience"],
                    "silver": barter["silver"],
                    "action": {
                        "item_operation": {
                            "kind": "exchange",
                            "item_id": receipt,
                            "count": 1,
                            "source_id": npc.data_id,
                            "payment": {"item_id": payment, "quantity": 1},
                            **({"entry_fee_silver": barter["entry_fee_silver"]} if previous is None else {}),
                        },
                    },
                }
            )
            previous = mission
    actors = defaultdict(list)
    targets = []
    occupied = {actor.server_id for local in scenes.values() for actor in local.npcs}
    positions = {actor.position for actor in scene.npcs}
    with cache_route_searches():
        if "gather" in policy:
            rows.extend(build_gather_quests(policy["gather"], scenes, radius))
        for delivery in policy.get("deliveries", ()):
            recipient = next((actor for actor in scene.npcs if actor.server_id == delivery["recipient"]), None)
            if recipient is None or recipient.force != 1 or recipient.data_id == npc.data_id:
                raise ValueError(f"Delivery {delivery['mission_id']} needs a distinct peaceful recipient")
            end = contact_point(scene, start, recipient, radius)
            contact_point(scene, end, npc, radius)
            report_contact = {"data_id": recipient.data_id, "position": list(recipient.position), "radius": radius}
            rows.append(
                {
                    "mission_id": delivery["mission_id"],
                    "scene_class": scene.class_id,
                    "npc": contact,
                    "turn_in_npc": report_contact,
                    "prerequisite_id": delivery["prerequisite_id"],
                    "experience": delivery["experience"],
                    "silver": delivery["silver"],
                    "action": {
                        "item_operation": {
                            "kind": "deliver",
                            "item_id": delivery["item_id"],
                            "count": 1,
                            "source_id": recipient.data_id,
                            "issue_at_accept": True,
                        },
                    },
                }
            )
        for pickup in policy.get("pickups", ()):
            point = tuple(map(wire_height, scene.ground.resolve_entry(pickup["ground_hint"], recovery=True)))
            if (
                pickup["server_id"] in occupied
                or point in positions
                or not scene.accepts_saved_position(point, scene.ground_profile)
            ):
                raise ValueError(f"Invalid ground loot source for mission {pickup['mission_id']}")
            path = route_to(scene, start, MissionArea(point, 0.6), dry_only=True)
            contact_point(scene, path[-1] if path else start, npc, radius)
            occupied.add(pickup["server_id"])
            positions.add(point)
            actors[scene.class_id].append(SceneNpc(pickup["server_id"], pickup["creature"], point, 1, 2))
            targets.append(
                {
                    "scene_class": scene.class_id,
                    "server_id": pickup["server_id"],
                    "hp": 40,
                    "shared_respawn_ms": 1500,
                    "victory_drop": {"item_id": pickup["item_id"], "quantity": 1},
                }
            )
            rows.append(
                {
                    "mission_id": pickup["mission_id"],
                    "scene_class": scene.class_id,
                    "npc": contact,
                    "turn_in_npc": contact,
                    "prerequisite_id": pickup["prerequisite_id"],
                    "experience": pickup["experience"],
                    "silver": pickup["silver"],
                    "action": {
                        "item_operation": {
                            "kind": "pickup",
                            "item_id": pickup["item_id"],
                            "count": pickup["count"],
                            "source_id": pickup["creature"],
                            "scene_class": scene.class_id,
                        },
                    },
                }
            )
    if len(rows) != policy["mission_count"]:
        raise ValueError("The item rules do not match the declared scope")
    return rows, actors, targets


def attach_item_operations(config, policy, output, combat_output):
    """Attach the station, barter and gathering pack to a new profile."""
    craft = policy["gather"]["craft"] if "gather" in policy else None
    return attach_item_profile(
        config,
        output,
        combat_output,
        lambda scenes, _: build_item_quests(policy, scenes),
        craft=craft,
        catalog_items=policy["barter"]["tokens"],
    )


def attach_item_profile(
    config, output, combat_output, build, *, craft=None, catalog_items=(), discardable_items=(), ground_seconds=None
):
    """Attach item missions, actors and backpack additions to a new profile.

    Args:
        config: Launch paths, starting with the owner of the authored world and backpack.
        output: New launch document beside the existing quest owner.
        combat_output: New combat document beside the existing combat owner.
        build: Callable resolving authored rows, scene actors and combat targets.
        craft: Optional new gathering profile when the input has none.
        catalog_items: Additional item IDs to keep in the backpack catalog.
        discardable_items: Newly declared items the player can discard.
        ground_seconds: Default lifetime for drops when no input file sets one.

    Returns:
        Counts of original, added, and loaded missions.

    Raises:
        ValueError: Profile ownership or contents cannot support the additions.
        FileExistsError: An output path is already present.
    """
    owner = config[0]
    root = ("scenario", "profiles")
    owners = ConfigFiles.load(config).owners
    if output.parent != owner.parent or any(owners.get((*root, key)) != owner for key in ("bag", "quest")):
        raise ValueError("Use the existing quest and backpack owner and a sibling output")
    combat_owner = owners[COMBAT_OWNER]
    if combat_output.parent != combat_owner.parent or combat_owner == owner:
        raise ValueError("Use a separate combat owner and a sibling combat output")
    expanded_bag = output.with_name(f"{output.stem}-bag.toml")
    output_paths = (output, expanded_bag, combat_output)
    if len(set(output_paths)) != len(output_paths):
        raise ValueError("Item pack outputs require distinct paths")
    for path in output_paths:
        if path.exists():
            raise FileExistsError(path)
    _, primary, options = load_profile(config)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    rows, actors, targets = build(scenes, options)
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    if ground_seconds is not None and ("game", "ground_seconds") not in owners:
        document.setdefault("game", {})["ground_seconds"] = ground_seconds
    append_scene_actors(document, actors)
    profiles = document["scenario"]["profiles"]
    bag_path = owner.parent / profiles["bag"]
    bag = tomlkit.parse(bag_path.read_text(encoding="utf-8-sig"))
    items = bag["items"]
    items_to_add = set(catalog_items)
    for row in rows:
        if operation := row["action"].get("item_operation"):
            items_to_add.add(operation["item_id"])
            if payment := operation.get("payment"):
                items_to_add.add(payment["item_id"])
    unbound_items = set()
    if craft is not None:
        if (*root, "craft") in owners or (*root, "craft", "source", "pos_id") in owners:
            raise ValueError("The item pack would replace an existing gathering source")
        profiles["craft"] = craft
        unbound_items.update((craft["source"]["item_id"], craft["recipe"]["item_id"]))
        items_to_add.add(craft["recipe"]["item_id"])
    for item in sorted(items_to_add):
        if str(item) not in items:
            fields = {"bound": item not in unbound_items}
            if item in discardable_items:
                fields["discardable"] = True
            items[str(item)] = fields
    profiles["bag"] = expanded_bag.name
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    with ExitStack() as cleanup:
        with expanded_bag.open("x", encoding="utf-8") as stream:
            cleanup.callback(expanded_bag.unlink)
            stream.write(tomlkit.dumps(bag))
        with combat_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(combat_output.unlink)
            stream.write(tomlkit.dumps(combat))
        with staged_toml(owner, document) as staging:
            mapped = {owner: staging, combat_owner: combat_output}
            report = attach_quests(
                [mapped.get(path, path) for path in config],
                output,
                lambda _: rows,
                "Includes authored item operations and objectives.",
            )
        cleanup.pop_all()
    return report | {"pickup_sources": len(targets)}


def main():
    """Compile the authored item operation pack in the operator's mounted world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_item_operations(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.combat_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
