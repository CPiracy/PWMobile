"""Play the mounted worn ring lesson through earned and purchased supplies."""

import json
import os
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from acceptance_ascension import copy_progress, finish_arrival
from acceptance_late_progression import ACCOUNTS, Clock, fields, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from attach_quest_ring_refinement import workshop_stock

from pwm.db import missions, refinement
from pwm.game import global_heavenfall
from pwm.game.global_equipment import EQUIPMENT_PACK, load_equipment
from pwm.game.global_inventory import BACKPACK, load_bag
from pwm.game.global_shop import SHOP_BUY, Offer
from pwm.game.lab_refinement import REFINE_RESULT

RING, STONE, SLOT = 35000, 2000, 2
QUEST, WORKSHOP, WORKSHOP_ACTOR = 1967, 592, 2006627


def supplies(career):
    """Read the character's own current gear and materials from committed slots."""
    with career.game.world.transaction() as connection:
        return tuple(load_bag(connection, career.role_id).values())


def quantity(career, item_id):
    """Count only the chosen item in the current backpack."""
    return sum(stack.quantity for stack in supplies(career) if stack.item_id == item_id)


def acquire_at_workshop(career):
    """Buy a ring and four stones with the character's regular silver purse."""
    purchase(career, RING, 1)
    purchase(career, STONE, 4)


def purchase(career, item_id, count):
    """Buy units from the mounted primary workshop catalog."""
    vendor = career.game.shop
    before = career.holdings()[1]
    ((index, offer),) = (
        (index, offer) for index, offer in vendor.catalogs[vendor.shop_id].items() if offer.item_id == item_id
    )
    opening = quantity(career, item_id)
    career.request(SHOP_BUY, (1, vendor.shop_id), (2, index), (3, count))
    assert quantity(career, item_id) == opening + count
    assert before - career.holdings()[1] == offer.buy_price * count


def refine_worn_ring(career, *, ring_item=RING, slot=SLOT):
    """Perform four authorized upgrades and claim payment after the worn ring reaches +4."""
    (ring,) = [item for item in supplies(career) if item.item_id == ring_item]
    career.accept(QUEST)
    career.commit(QUEST, False)
    career.request(11816, (1, ring.guid))
    with career.game.world.transaction() as connection:
        assert load_equipment(connection, career.role_id)[slot].guid == ring.guid
    for rank in range(1, 5):
        stone = next(item for item in supplies(career) if item.item_id == STONE)
        before = quantity(career, STONE)
        if rank == 1:
            denied = career.request(10180, (1, BACKPACK), (2, ring.guid), (3, stone.guid), (7, WORKSHOP_ACTOR))
            assert not fields(denied, REFINE_RESULT)
            assert quantity(career, STONE) == before
        packets = career.request(10180, (1, EQUIPMENT_PACK), (2, ring.guid), (3, stone.guid), (7, WORKSHOP_ACTOR))
        assert fields(packets, REFINE_RESULT) == [{1: 1, 2: rank}]
        assert quantity(career, STONE) == before - 1
        assert career.stage(QUEST) == (missions.COMPLETED if rank == 4 else missions.ACCEPTED)
        if rank < 4:
            career.commit(QUEST, False)
    before = career.holdings()
    career.commit(QUEST)
    career.commit(QUEST, False)
    assert career.stage(QUEST) == missions.TURNED_IN
    assert tuple(after - value for value, after in zip(before, career.holdings(), strict=True)) == (1073, 108, 110)
    return ring.guid


def test_workshop_stock_preserves_existing_vendor_and_economy_slots():
    """Allocate distinct permitted slots around existing catalog entries."""
    prior = {index: Offer(100 + index, 0, 1) for index in (0, 1, 2, 70, 75, 79)}
    assert workshop_stock(prior, ((101, 9), (2000, 10), (35000, 50))) == {
        "78": {"id": 2000, "quantity": 1, "currency": 0, "price": 10},
        "77": {"id": 35000, "quantity": 1, "currency": 0, "price": 50},
    }


@pytest.mark.parametrize("legacy", [False, True])
def test_earned_worn_ring_refinement_tcp(tmp_path, legacy):
    """Play the return visit, supply recovery for older saves, and a real worn +4."""
    current = load_profile()
    previous = current
    if legacy:
        with patch.dict(os.environ, {"PWM_ACCEPTANCE_PROFILE": os.environ["PWM_RING_PREVIOUS_PROFILE"]}):
            previous = load_profile()
    database = tmp_path / "ring.sqlite3"
    copy_progress(os.environ["PWM_RING_START_DB"], database)
    clock = Clock(datetime(2027, 1, 2, 16, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(previous, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == 4
            travel(career, 11)
            for key in (150, 165, 166, 167, 168, 169, 170, 186, 265, 591):
                if career.stage(key) != missions.TURNED_IN:
                    career.finish(key)
            before = quantity(career, STONE)
            finish_arrival(career, 557)
            assert quantity(career, RING) == int(not legacy)
            assert quantity(career, STONE) == before + (0 if legacy else 4)
        with serve_profile(current, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.stage(557) == missions.TURNED_IN
            travel(career, WORKSHOP)
            career.walk(game.missions[QUEST].npc.area)
            if legacy:
                acquire_at_workshop(career)
            guid = refine_worn_ring(career)
        with serve_profile(current, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            with game.world.transaction() as connection:
                assert load_equipment(connection, career.role_id)[SLOT].guid == guid
                assert refinement.refinement_levels(connection, career.role_id, RING)[guid] == 4
            assert career.stage(QUEST) == missions.TURNED_IN
            print(
                json.dumps({"mission": QUEST, "worn_slot": SLOT, "rank": 4, "purchased_supplies": legacy}), flush=True
            )


def win_first_floor(career):
    """Clear the native Heavenfall entrance used by the profession-ring branch."""
    quest = career.game.missions[299]
    career.walk(quest.npc.area)
    career.accept(299)
    career.acknowledge(
        career.request(global_heavenfall.CHALLENGE, (1, global_heavenfall.FIRST_FLOOR)),
        global_heavenfall.SCENE,
    )
    (target,) = quest.copy_scene.defeat_targets
    scene = career.scene()
    actor = next(actor for actor in scene.npcs if actor.server_id == target)
    career.victory(actor, target, career.game.combat_targets[scene.class_id, target].hp)
    assert career.stage(299) == missions.COMPLETED
    career.acknowledge(career.request(10449), quest.scene_class)
    career.walk(quest.turn_in_npc.area)
    career.commit(299)


@pytest.mark.skipif("PWM_PROFESSION_RING_DB" not in os.environ, reason="Requires the earned profession-one career")
def test_earned_profession_ring_from_second_trial_tcp(tmp_path):
    """Earn level 27, win both copies and refine the actual profession ring in slot ten."""
    account, role_id, ring_item, slot = "role1x0", 1, 47537, 10
    current = load_profile()
    database = tmp_path / "profession-ring.sqlite3"
    copy_progress(os.environ["PWM_PROFESSION_RING_DB"], database)
    accounts = {account: next(iter(ACCOUNTS.values()))}
    clock = Clock(datetime(2027, 1, 2, 16, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(current, database, accounts, clock=clock) as (_, game),
        selected(game, clock, role_id, account=account) as career,
    ):
        assert (career.role()["profession"], career.role()["level"]) == (1, 9)
        travel(career, 11)
        weapon = next(item for item in supplies(career) if item.item_id == 47010)
        career.request(11816, (1, weapon.guid))
        career.train(25)
        travel(career, 6)
        career.train(27)
        win_first_floor(career)
        timer = game.missions[582]
        career.walk(timer.npc.area)
        career.accept(582)
        career.commit(582, False)
        clock.value += timer.countdown_seconds + 1
        career.commit(582)
        career.finish(556)
        assert quantity(career, ring_item) == 1
        travel(career, 11)
        assert career.stage(265) is None
        career.finish(591)
        finish_arrival(career, 557)
        travel(career, WORKSHOP)
        career.walk(game.missions[QUEST].npc.area)
        guid = refine_worn_ring(career, ring_item=ring_item, slot=slot)
        with game.world.transaction() as connection:
            assert load_equipment(connection, career.role_id)[slot].guid == guid
            assert refinement.refinement_levels(connection, career.role_id, ring_item)[guid] == 4
        print(json.dumps({"mission": QUEST, "worn_slot": slot, "rank": 4, "trial": 556}), flush=True)
