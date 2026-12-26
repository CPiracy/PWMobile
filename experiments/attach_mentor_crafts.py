"""Attach authored daily mentor recipes, supplies, and lessons to a mounted world."""

import argparse
import json
import tomllib
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import attach_quests
from pwm.config.documents import ConfigFiles
from pwm.game.global_shop import SILVER_COIN


def workshop_contact(policy, scenes, previous):
    """Resolve the existing public mentor contact and validate its physical actor.

    Args:
        policy: Production and assignment rules.
        scenes: Mounted scenes by class.
        previous: Active ordinary missions by ID.

    Returns:
        The contact's scene and mission NPC definition.

    Raises:
        ValueError: The workshop is unavailable in the selected world.
    """
    workshop = previous.get(policy["contact_mission"])
    contact = workshop.npc if workshop is not None else None
    scene = scenes.get(contact.scene_class) if contact is not None else None
    if scene is None or not scene.supports_public_return or not any(
        actor.data_id == contact.data_id
        and actor.force in (0, 1)
        and scene.reaches_objective(actor.position, contact.area)
        for actor in scene.npcs
    ):
        raise ValueError("The mentor production lessons need a mounted public workshop")
    return scene, {"data_id": contact.data_id, "position": list(contact.area.position), "radius": contact.area.radius}


def build_mentor_crafts(policy, scenes, previous):
    """Bind each production objective to its recipe and the public workshop."""
    scene, npc = workshop_contact(policy, scenes, previous)
    rows = []
    for lesson in policy["lessons"]:
        recipe = policy["recipes"][lesson["recipe"]]
        rows.append(
            {
                "scene_class": scene.class_id,
                "mission_id": lesson["mission_id"],
                "prerequisite_id": None,
                "repeat_daily": True,
                "npc": npc,
                "turn_in_npc": npc,
                "experience": lesson["experience"],
                "silver": lesson["silver"],
                "action": {
                    "item_operation": {
                        "kind": "craft",
                        "count_by": "operations",
                        "item_id": recipe["item_id"],
                        "source_id": recipe["material_id"],
                        "count": lesson["count"],
                        "scene_class": scene.class_id,
                    }
                },
            }
        )
    return rows


def add_workshop_supplies(document, bag, policy):
    """Append the authored workshops' materials to existing shops and the backpack.

    Args:
        document: World profile receiving additive shop terms.
        bag: Item selections used by the world.
        policy: Authored prices, stock and production rules.

    Raises:
        ValueError: A supply conflicts with an existing offer or item binding.
    """
    profiles = document["scenario"]["profiles"]
    common = profiles.get("common_limit_shop", {})
    stocks = dict(common.get("offers", {}))
    economy = document.get("economy", {})
    merchant = dict(economy.get("shop", {}))
    for supply in policy["supplies"]:
        item = str(supply["item_id"])
        slot = str(supply["vendor_slot"])
        existing = bag["items"].setdefault(item, {"bound": supply["bound"]})
        if existing["bound"] != supply["bound"] or item in stocks or slot in merchant:
            raise ValueError(f"Mentor workshop supply {item} conflicts with the mounted profiles")
        stocks[item] = {
            "shop_type": 1,
            "tab_type": 0,
            "item_id": supply["item_id"],
            "price": supply["price"],
            "limit": supply["early_stock"],
            "expires_at": -1,
            "min_level": supply.get("min_level", 1),
            "include_in_rotation": False,
        }
        merchant[slot] = {"id": supply["item_id"], "quantity": 1, "currency": SILVER_COIN, "price": supply["price"]}
    common["offers"] = stocks
    profiles["common_limit_shop"] = common
    economy["shop"] = merchant
    document["economy"] = economy
    for recipe in policy.get("recipes", {}).values():
        bag["items"].setdefault(str(recipe["item_id"]), {"bound": True})


def attach_mentor_crafts(config, policy, output, bag_output):
    """Mount the six lessons while preserving the original recipes and mentor offers.

    Args:
        config: Launch layers starting with the main quest, craft and bag owner.
        policy: Production recipes, supply catalog and mentor assignment definitions.
        output: New world file beside its original.
        bag_output: New catalog file beside the world file.

    Returns:
        Mission counts and the prior pure mentor layer included in the new world.

    Raises:
        FileExistsError: An output already exists.
        ValueError: The mounted profile cannot accept the additive pack.
    """
    owner, *extras = config
    if output.parent != owner.parent or bag_output.parent != owner.parent or output == bag_output:
        raise ValueError("Use distinct sibling outputs for the world and catalog")
    if output.exists():
        raise FileExistsError(output)
    loaded = ConfigFiles.load(config)
    root = ("scenario", "profiles")
    if any(loaded.owners.get((*root, name)) != owner for name in ("quest", "bag")):
        raise ValueError("Pass the quest and bag owner as the first config")
    if loaded.model.scenario.profiles.shop is None or loaded.model.scenario.profiles.common_limit_shop is None:
        raise ValueError("The workshop requires a mounted common catalog and ordinary merchant")
    mentor_owner = loaded.owners.get(("game", "mentor", "missions"))
    if mentor_owner is None or mentor_owner != owner and any(
        path[:2] != ("game", "mentor") for path, provider in loaded.owners.items() if provider == mentor_owner
    ):
        raise ValueError("Use an existing mentor policy in the world or its own launch layer")
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    bag_path = owner.parent / profiles["bag"]
    bag = tomlkit.parse(bag_path.read_text(encoding="utf-8-sig"))
    craft = profiles.get("craft")
    if not isinstance(craft, dict) or not craft.get("recipe"):
        raise ValueError("The main world must own the live gathering and production profile")
    craft["additional_recipes"] = [*craft.get("additional_recipes", ()), *policy["recipes"].values()]
    craft["potion_level"] = max(craft.get("potion_level", 0), policy["potion_level"])
    craft.setdefault("vigor_cap", policy["vigor_cap"])
    add_workshop_supplies(document, bag, policy)
    profiles["bag"] = bag_output.name
    added_ids = [lesson["mission_id"] for lesson in policy["lessons"]]
    mentor = loaded.model.game.mentor.model_dump(exclude_none=True)
    mentor["missions"].extend(added_ids)
    document.setdefault("game", {})["mentor"] = mentor
    remaining = [path for path in extras if path != mentor_owner]
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(owner, document) as staging:
            report = attach_quests(
                [staging.resolve(), *remaining],
                output,
                lambda scenes, previous: build_mentor_crafts(policy, scenes, previous),
                "Includes authored daily mentor production lessons.",
                with_previous=True,
            )
        cleanup.callback(output.unlink)
        combined = ConfigFiles.load([output, *remaining]).model
        supply_ids = {row["item_id"] for row in policy["supplies"]}
        offers = combined.scenario.profiles.common_limit_shop.offers.values()
        if not supply_ids <= {offer.item_id for offer in offers if offer.include_in_rotation is False}:
            raise ValueError("The merged workshop profile does not publish its fixed supplies")
        cleanup.pop_all()
    return report | {"mentor_layer_included": mentor_owner.name, "new_daily_missions": added_ids}


def main():
    """Compile the mentor workshop using the ordinary world layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_mentor_crafts(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.bag_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
