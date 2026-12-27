"""Exercise construction, a real artifact rating gain and both onward conversations."""

import json
from collections import Counter
from functools import partial
from unittest.mock import patch

from acceptance_exorcism import checkpoint, inventory
from acceptance_late_progression import Clock, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from quest_profile_balance import path_resources
from quest_purchase_quote import PurchaseContext
from test_global_game import ACCOUNTS, TEST_KEY

from pwm.db import missions
from pwm.db.roles import save_role_progression
from pwm.game.global_artifacts import EQUIP_ARTIFACT
from pwm.game.global_inventory import USE_ITEM, load_bag
from pwm.game.global_missions import MissionArea
from pwm.game.global_shop import SHOP_BUY

CONTRIBUTIONS = (4233, 4235, 4236, 4237, 4238, 4239)


def barrier_purchase_quote(career):
    """Price a specific missing keystone at the live role's saved shop position."""
    game, role = career.game, career.role()
    snapshot = {
        "items": inventory(career),
        "silver": career.holdings()[1],
        "level": role["level"],
        "scene_class": role["scene_class"],
        "position": tuple(role[axis] for axis in "xyz"),
        "scene_acknowledged": True,
    }
    context = PurchaseContext(game.shop, game.scenes, game.world.settings.economy.delivery.get("purchase", "bag"))
    estimate = path_resources(
        [game.missions[4233]],
        role["profession"],
        game.bag,
        snapshot=snapshot,
        purchase_context=context,
    )
    assert estimate["first_unfunded_operation"] == {
        "mission_id": 4233,
        "kind": "item",
        "item_id": 2303,
        "need": 1,
        "available": 0,
    }
    quote = estimate["purchase_offer"]
    assert quote["eligibility"]["near_vendor_at_snapshot"]
    assert quote["eligibility"]["level_at_snapshot_meets_minimum"]
    assert quote["wallet"]["covers_price"]
    return quote


def buy_materials(career):
    """Buy only the missing quantities, including both batches of keystones.

    Args:
        career: Current role and native connection.
    """
    required = Counter()
    for key in CONTRIBUTIONS:
        operation = career.game.missions[key].item_operation
        required[operation.item_id] += operation.count
    shop = career.game.shop
    travel(career, shop.scene_class)
    actor = next(npc for npc in career.scene().npcs if npc.data_id == shop.npc_data_id)
    career.walk(MissionArea(tuple(actor.position), shop.radius))
    for item, amount in (required - inventory(career)).items():
        (slot,) = (key for key, offer in shop.catalogs[shop.shop_id].items() if offer.item_id == item)
        quote = barrier_purchase_quote(career) if item == 2303 else None
        career.request(SHOP_BUY, (1, shop.shop_id), (2, slot), (3, amount))
        assert inventory(career)[item] == required[item], (item, amount, inventory(career))
        if quote is not None:
            assert quote["vendor"]["offer_index"] == slot
            with career.game.world.transaction() as connection:
                purchased = [stack for stack in load_bag(connection, career.role_id).values() if stack.item_id == item]
            assert sum(stack.quantity for stack in purchased) == quote["units_received"] == amount
            assert all(stack.bound == quote["bound"] for stack in purchased)
            debit = quote["wallet"]["at_snapshot"] - career.holdings()[1]
            assert debit == quote["total_price"]
            print(json.dumps({"shop_quote": quote, "observed_silver_debit": debit}))
    travel(career, career.game.missions[CONTRIBUTIONS[0]].scene_class)


def contribute(career, key):
    """Check all debits, native payout channels, order and duplicate reporting.

    Args:
        career: Current role and native connection.
        key: Expected active construction step.
    """
    quest = career.game.missions[key]
    operation = quest.item_operation
    assert career.stage(key) == missions.ACCEPTED
    career.walk(quest.turn_in_npc.area)
    expected = inventory(career)
    expected[operation.item_id] -= operation.count
    expected.update(dict(quest.items))
    before = career.holdings()
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    assert inventory(career) == expected
    assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
        quest.experience,
        quest.silver,
        quest.skill_soul,
    )
    if quest.auto_accept_next is not None:
        assert career.stage(quest.auto_accept_next) == missions.ACCEPTED


def improve(career):
    """Use one acquired artifact and equip it before claiming the rating lesson.

    Args:
        career: Reconnected role with an unclaimed pack and saved target.
    """
    key = 4234
    quest = career.game.missions[key]
    ((item, count),) = quest.entry_items
    career.walk(quest.npc.area)
    career.accept(key, False)
    assert inventory(career)[item] == count == 1
    with career.game.world.transaction() as db:
        (guid,) = (stack.guid for stack in load_bag(db, career.role_id).values() if stack.item_id == item)
    career.request(USE_ITEM, (1, 0), (2, guid), (3, 1))
    assert inventory(career)[item] == 0
    assert career.stage(key) == missions.ACCEPTED
    career.commit(key, False)
    artifact, position = career.game.artifacts.acquisitions[item]
    career.request(EQUIP_ARTIFACT, (1, position))
    assert career.game.artifact_rating(career.role_id) == career.game.artifacts.artifacts[artifact].equipped_rating
    assert career.stage(key) == missions.COMPLETED
    career.finish(key)


def test_native_barrier_and_rating_across_restarts(tmp_path):
    """Start after the chapter boss, reconnect during construction and before opening the pack.

    Args:
        tmp_path: Isolated campaign save shared across all three server runs.
    """
    clock = Clock(1_810_000_000.0)
    serve = partial(serve_profile, load_profile(), tmp_path / "barrier.sqlite", ACCOUNTS, clock=clock)
    connect = partial(selected, account="local", ticket=TEST_KEY)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
    ):
        with serve() as (_, game):
            role = checkpoint(game, "Mason", 4230)
            with connect(game, clock, role) as career:
                travel(career, 6)
                career.walk(game.missions[4232].npc.area)
                career.accept(4232, False)
                with game.world.transaction(write=True) as db:
                    save_role_progression(db, dict(career.role(), level=239))
                career.finish(4232)
                career.accept(4235, False)
                career.accept(4233)
                career.commit(4233, False)
                buy_materials(career)
                for key in CONTRIBUTIONS[:3]:
                    contribute(career, key)
                career.accept(4234, False)
        with serve() as (_, game), connect(game, clock, role) as career:
            assert career.stage(4236) == missions.TURNED_IN
            for key in CONTRIBUTIONS[3:]:
                contribute(career, key)
            career.accept(4234)
            career.commit(4234, False)
        with serve() as (_, game), connect(game, clock, role) as career:
            improve(career)
            travel(career, 11)
            career.walk(game.missions[4280].npc.area)
            if career.role()["level"] < 250:
                career.accept(4280, False)
                with game.world.transaction(write=True) as db:
                    save_role_progression(db, dict(career.role(), level=250))
            career.finish(4280)
            career.finish(4281)
            assert all(career.stage(key) == missions.TURNED_IN for key in (4232, *CONTRIBUTIONS, 4234, 4280, 4281))
