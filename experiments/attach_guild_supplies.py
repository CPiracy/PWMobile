"""Install daily guild supplies and a mentor result in a mounted world."""

import argparse
import json
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

import tomlkit
from attach_guild_commissions import check_approach
from attach_mentor_crafts import add_workshop_supplies
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_world import reference, relocate_document
from pydantic import Field

from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.models import GuildSupplies
from pwm.config.profile_fields import Id, ItemAmount
from pwm.game.global_game import SceneNpc
from pwm.game.global_mentor_results import CRAZY_STONE
from pwm.game.global_missions import parse_missions
from pwm.game.global_shop import OFFER_INDICES, SILVER_COIN, parse_shop


class Order(ItemAmount):
    """One local material choice and its contribution grade."""

    grade: Id


class Offer(Model):
    """Local vendor terms for a missing material."""

    item_id: Id
    vendor_slot: Id = Field(le=max(map(int, OFFER_INDICES)))
    price: Id
    early_stock: Id
    bound: bool
    min_level: Id


class SupplyPack(Model):
    """Link the activity and mentor board to the authored stock."""

    mentor: Id
    mentor_contact_quest: Id
    activity: Id
    npc_server_id: Id
    orders: list[Order]
    supplies: list[Offer]


def supply_rewards(orders, rates):
    """Build the personal list and the ordered, independent claim thresholds.

    Args:
        orders: Material IDs, counts and chosen grades.
        rates: Matching numeric JianMuXBReward records.

    Returns:
        Contribution per order and per reached milestone.

    Raises:
        ValueError: A row has unsupported effects or the final claim cannot be reached.
    """
    slots, rewards = [], []
    for order in orders:
        rate = rates.get(order["grade"])
        if not rate or rate["m_Type"] != 1 or any(item > 0 for item in rate["m_Item"]):
            raise ValueError(f"Unknown or unsupported supply grade {order['grade']}")
        slots.append(
            {
                "item_id": order["item_id"],
                "quantity": order["quantity"],
                "contribution": rate["m_GuildContribute"],
            }
        )
    for rate in sorted(rates.values(), key=lambda row: row["m_PrayItemNum"]):
        if rate["m_Type"] != 2:
            continue
        if any(item > 0 for item in rate["m_Item"]):
            raise ValueError("Guild milestone needs an additional item reward")
        rewards.append({"delivered": rate["m_PrayItemNum"], "contribution": rate["m_GuildContribute"]})
    if not rewards or rewards[-1]["delivered"] != len(slots):
        raise ValueError("The final milestone must cover the entire supply list")
    return {"slots": slots, "rewards": rewards}


def source_board(root, apk, schema, pack, scenes):
    """Join the mission goal, activity gate, physical contact and reward rows.

    Args:
        root: Selected CDN root.
        apk: Local numeric table source.
        schema: Matching field declarations.
        pack: Reviewed local selection.
        scenes: Mounted map profiles indexed by class.

    Returns:
        Actor, base scene and validated daily policy.

    Raises:
        ValueError: The linked records or traversable ground disagree.
    """
    key = pack.mentor
    activity = localized_rows(
        root, "ActivityInfo", {pack.activity}, ("JionLevel", "UnlockNewFunctionID"), integers=True
    )
    site = read_mission_contacts(root, {key})[key]
    npc = int(site["TarNpcDataID0"])
    scene = scenes[int(site["TarNpcSceneID0"])]
    marker = tuple(float(site[f"TarPos{axis}0"]) for axis in "XYZ")
    attr = localized_rows(root, "NpcAttr", {npc}, ("Level", "ForceId", "DialogRadius"))[npc]
    rare = {entry.item_id for entry in pack.supplies}
    classes = localized_rows(root, "CommonItem", rare, ("ClassID", "SubClassID"), integers=True)
    names = ("MisLimit", "JianMuXBReward", "GuildAutoSearchNpc")
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), names)
    limits, rates, contacts = (tables[name][0] for name in names)
    limit = limits[int(read_mission_server_rows(root)[key]["LimitID"])]
    if (
        read_mission_links(root)[key] != (False, {}, (17, 34))
        or progress_counts(root, {key}) != {key: [1]}
        or limit["m_IsLoop"] != 1
        or int(activity[pack.activity]["UnlockNewFunctionID"]) != 49
        or npc != 20309
        or int(attr["ForceId"]) != 1
        or marker != tuple(contacts[npc][f"m_Pos{axis}"] for axis in "xyz")
        or not rare.issubset({order.item_id for order in pack.orders})
        or any((int(classes[item]["ClassID"]), int(classes[item]["SubClassID"])) != (2, 10) for item in rare)
    ):
        raise ValueError("The daily supply contact, goods or activity no longer match the selected mentor result")
    board = GuildSupplies(
        npc_id=npc,
        radius=float(attr["DialogRadius"]),
        minimum_level=max(limit["m_LowLevel"], int(activity[pack.activity]["JionLevel"])),
        **supply_rewards([order.model_dump() for order in pack.orders], rates),
    )
    if any(entry.min_level > board.minimum_level for entry in pack.supplies):
        raise ValueError("The authored shop gate exceeds the board's minimum level")
    point = grounded_position(scene, marker)
    normalized = replace(scene, spawn=tuple(scene.spawn), recovery_point=tuple(scene.recovery_point or scene.spawn))
    check_approach(normalized, point, board.radius)
    return SceneNpc(pack.npc_server_id, npc, point, int(attr["Level"]), 1), scene.class_id, board


def mount(world, bag, pack, board, balance):
    """Add the contact assignment and verify that one complete list is for sale.

    Args:
        world: Relocated, mutable map owner.
        bag: New inventory catalog.
        pack: Authored material and mentor selectors.
        board: Verified supply activity.
        balance: Reward rules shared with ordinary mentor work.

    Raises:
        ValueError: A board already exists, or an offer or mentor assignment is inconsistent.
    """
    game = world["game"]
    offers = game["mentor"]["missions"]
    rows = world["scenario"]["profiles"]["quest"]
    previous = {row["mission_id"]: row for row in rows}
    if (
        "guild_supplies" in game
        or pack.mentor in offers
        or pack.mentor in previous
        or pack.mentor_contact_quest not in offers
    ):
        raise ValueError("Install guild orders and a single mentor contact before the daily supplies")
    add_workshop_supplies(world, bag, pack.model_dump())
    available = {offer["id"] for offer in world["economy"]["shop"].values() if offer["currency"] == SILVER_COIN}
    if any(slot.item_id not in available for slot in board.slots):
        raise ValueError("A daily guild order cannot be bought from the silver vendor")
    mentor = previous[pack.mentor_contact_quest]
    goal = next(goal for goal in balance.goals if pack.mentor in goal.ids)
    if goal.kind != "finish_activity":
        raise ValueError("The mentor must require a fully completed event")
    game["guild_supplies"] = board.model_dump()
    offers.append(pack.mentor)
    rows.append(
        tomlkit.item(
            {
                "mission_id": pack.mentor,
                "scene_class": mentor["scene_class"],
                "npc": mentor["npc"],
                "turn_in_npc": mentor["turn_in_npc"],
                "prerequisite_id": {"json_null": True},
                "access": {"min_level": board.minimum_level},
                "action": {"mentor_result": {"kind": CRAZY_STONE, "count": 1}},
                "repeat_daily": True,
                **balance.payouts[goal.pay].model_dump(exclude_none=True),
            }
        )
    )


@cache_catalog_reads()
def attach(configs, pack_file, apk, schema, output, bag_output):
    """Write two new profiles only after reloading the complete combined route.

    Args:
        configs: Established launch layers after the guild guide.
        pack_file: Supply policy beside the local balance rules.
        apk: Local numeric table source.
        schema: Local numeric layout.
        output: New map owner.
        bag_output: New inventory owner.

    Returns:
        Original size, final size, new mentor ID and the delivery thresholds.

    Raises:
        ValueError: The combined profile changes any previous mission.
        FileExistsError: Either output already exists.
    """
    if output == bag_output or output.exists() or bag_output.exists():
        raise FileExistsError("Use two distinct new profile paths")
    pack = SupplyPack.model_validate(read_profile_document(pack_file))
    balance = BalancePlan.model_validate(read_profile_document(pack_file.with_name("quest-balance.toml")))
    launch, primary, options = load_profile(configs)
    previous = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    actor, base, board = source_board(Path(launch["game_profession_cdn_root"]), apk, schema, pack, scenes)
    world = relocate_document(configs[0], output.parent, arguments=launch)
    bag = tomlkit.parse(Path(launch["game_bag"]).read_text(encoding="utf-8-sig"))
    append_scene_actors(world, {base: [actor]})
    mount(world, bag, pack, board, balance)
    world["scenario"]["profiles"]["bag"] = reference(bag_output, output.parent)
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(output, world) as temporary:
            updated = [temporary, *configs[1:]]
            _, _, combined = load_profile(updated)
            parse_shop(combined["shop"], combined["bag"], offers=ConfigFiles.load(updated).model.economy.shop)
            current = parse_missions(combined["quest"])
            if current.keys() - previous.keys() != {pack.mentor} or any(
                current.get(key) != row for key, row in previous.items()
            ):
                raise ValueError("A previous quest changed while installing the supplies")
            publish_profiles(((temporary, output),))
        cleanup.pop_all()
    return {
        "base": len(previous),
        "loaded": len(current),
        "added": [pack.mentor],
        "thresholds": [tier.delivered for tier in board.rewards],
    }


def main(argv=None):
    """Compose the complete daily guild activity from the provided profile layers.

    Args:
        argv: Optional explicit command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    for flag in ("pack", "apk", "schema", "output", "bag-output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            attach(
                [p.resolve() for p in args.config],
                args.pack,
                args.apk,
                args.schema,
                args.output.resolve(),
                args.bag_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
