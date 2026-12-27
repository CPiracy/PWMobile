"""Exercise the native G3 purchase and food delivery over the Global lab socket."""

import json
from unittest.mock import patch

from acceptance_exorcism import checkpoint, inventory, receipts, timed_action
from acceptance_late_progression import Clock, fields, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from quest_profile_balance import path_resources
from test_global_game import ACCOUNTS, TEST_KEY

from pwm.db import missions
from pwm.db.roles import save_role_progression
from pwm.db.wallet import save_wallet_balance
from pwm.game.global_craft import MAKE
from pwm.game.global_game import ENTER_SCENE, LEAVE_COPY_SCENE
from pwm.game.global_inventory import DISCARD_ITEM, USE_ITEM, load_bag
from pwm.game.global_mission_forge import CRAFTSMAN_FORGE, ELIXIR_RESULT, EQUIP_ELIXIR
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST, MissionArea
from pwm.game.global_pneuma import SYNC_PNEUMA
from pwm.game.global_shop import SHOP_BUY, SILVER_COIN


def native_receipt_matches_estimate(career, quest, opening, balances, *, accepted=False):
    """Compare the analysis quote with actual item and currency movements."""
    items = inventory(career)
    profession = career.role()["profession"]
    snapshot = {
        "items": opening,
        "silver": balances[1],
        "stages": {quest.mission_id: missions.ACCEPTED} if accepted else {},
    }
    expected = path_resources([quest], profession, career.game.bag, snapshot=snapshot, include_ledger=True)
    observed = {key: items[key] - opening[key] for key in items.keys() | opening.keys() if items[key] != opening[key]}
    assert expected["first_unfunded_operation"] is None
    assert observed == expected["items"]
    experience, silver, spirit = (actual - before for actual, before in zip(career.holdings(), balances, strict=True))
    assert (experience, silver, spirit) == (expected["experience"], expected["silver"], quest.skill_soul)
    print(json.dumps({"mission": quest.mission_id, "receipts": expected["ledger"], "net_items": observed}), flush=True)


def trade(career):
    """Check level, distance, exact debit and single delivery at the native vendor."""
    key = 2048
    quest = career.game.missions[key]
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    career.accept(key, False)
    with career.game.world.transaction(write=True) as db:
        save_role_progression(db, dict(career.role(), level=quest.access.min_level))
    career.walk(quest.npc.area)
    career.accept(key)
    opening = inventory(career)
    with career.game.world.transaction(write=True) as db:
        save_wallet_balance(db, career.role_id, SILVER_COIN, 999)
    before = career.holdings()
    career.commit(key, False)
    assert career.holdings() == before and inventory(career) == opening
    with career.game.world.transaction(write=True) as db:
        save_wallet_balance(db, career.role_id, SILVER_COIN, 1000)
    before = career.holdings()
    career.walk(MissionArea(tuple(career.scene().spawn), 1.0))
    career.commit(key, False)
    assert inventory(career) == opening
    career.walk(quest.npc.area)
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    assert career.holdings()[1] == 0 and inventory(career)[1042] == opening[1042] + 1
    native_receipt_matches_estimate(career, quest, opening, before, accepted=True)
    print(json.dumps({"mission": key, "price": 1000, "item": 1042}), flush=True)


def deliver(career):
    """Buy the native fish, cook the recipe and hand over exactly four bowls."""
    key, fish, product = 2841, 7202, 6302
    quest = career.game.missions[key]
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    career.accept(key, False)
    with career.game.world.transaction(write=True) as db:
        assert missions.accept(db, career.role_id, quest.prerequisite_id, missions.TURNED_IN, None)
    career.accept(key)
    career.commit(key, False)
    shop = career.game.shop
    ((slot, offer),) = tuple((index, row) for index, row in shop.catalogs[shop.shop_id].items() if row.item_id == fish)
    travel(career, shop.scene_class)
    actor = next(actor for actor in career.scene().npcs if actor.data_id == shop.npc_data_id)
    career.request(MAKE, (1, product), (2, fish), (3, 1))
    assert inventory(career)[product] == 0
    with career.game.world.transaction(write=True) as db:
        save_wallet_balance(db, career.role_id, SILVER_COIN, 240)
    career.request(SHOP_BUY, (1, shop.shop_id), (2, slot), (3, 20))
    assert inventory(career)[fish] == 0
    career.walk(MissionArea(tuple(actor.position), shop.radius))
    career.request(SHOP_BUY, (1, shop.shop_id), (2, slot), (3, 20))
    assert inventory(career)[fish] == 20
    assert offer.quantity == 1 and career.holdings()[1] == 240 - offer.buy_price * 20
    for count in range(1, 5):
        career.request(MAKE, (1, product), (2, fish), (3, 1))
        assert inventory(career)[fish] == 20 - 5 * count and inventory(career)[product] == count
    travel(career, quest.scene_class)
    career.walk(quest.turn_in_npc.area)
    opening, balances = inventory(career), career.holdings()
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN and inventory(career)[product] == 0
    native_receipt_matches_estimate(career, quest, opening, balances, accepted=True)
    print(json.dumps({"mission": key, "fresh_fish": 20, "bowls": 4, "price": offer.buy_price * 20}), flush=True)


def open_later_chapter(career, quest):
    """Provide an isolated late chapter checkpoint before ordinary gameplay.

    Args:
        career: Connected character using the actual Global client messages.
        quest: Native mission requiring a prior paid chapter and level.
    """
    with career.game.world.transaction(write=True) as db:
        for parent in quest.prerequisites:
            if missions.mission_stage(db, career.role_id, parent) is None:
                assert missions.accept(db, career.role_id, parent, missions.TURNED_IN, None)
        level = quest.access.min_level if quest.access else quest.copy_scene.min_level
        save_role_progression(db, dict(career.role(), level=level))


def reject_note_discard(career, *items):
    """Keep irreplaceable notebook pages and their assembled result in the backpack."""
    opening = inventory(career)
    with career.game.world.transaction() as db:
        stacks = [stack for stack in load_bag(db, career.role_id).values() if stack.item_id in items]
    assert {stack.item_id for stack in stacks} == set(items)
    for stack in stacks:
        assert not career.game.bag.items[stack.item_id].discardable
        career.request(DISCARD_ITEM, (1, stack.guid))
    assert inventory(career) == opening


def assemble_note(career):
    """Spend four distinct pages with the bag action and hand in the result."""
    key = 4181
    quest = career.game.missions[key]
    open_later_chapter(career, quest)
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    held, balances = inventory(career), career.holdings()
    career.accept(key)
    career.accept(key, False)
    career.commit(key, False)
    with career.game.world.transaction() as db:
        trigger = quest.item_operation.use_recipe.trigger_item
        (guid,) = (stack.guid for stack in load_bag(db, career.role_id).values() if stack.item_id == trigger)
    opening = inventory(career)
    assert all(opening[item] == 1 for item in range(1160, 1164))
    reject_note_discard(career, *range(1160, 1164))
    career.walk(MissionArea(tuple(career.scene().spawn), 1.0))
    career.request(USE_ITEM, (1, 0), (2, guid), (3, 1))
    assert inventory(career) == opening
    career.walk(quest.turn_in_npc.area)
    career.request(USE_ITEM, (1, 0), (2, guid), (3, 1))
    career.request(USE_ITEM, (1, 0), (2, guid), (3, 1))
    assert all(inventory(career)[item] == 0 for item in range(1160, 1164))
    assert inventory(career)[1164] == 1
    reject_note_discard(career, 1164)
    career.commit(key)
    career.commit(key, False)
    assert inventory(career)[1164] == 0
    assert inventory(career)[1165] == 1
    native_receipt_matches_estimate(career, quest, held, balances)
    print(json.dumps({"mission": key, "pages": 4, "product": 1164}), flush=True)


def workshop(career, key):
    """Use one real material and verify the role-owned room and its return.

    Args:
        career: A connected character using the ordinary mission dispatcher.
        key: Workshop mission requiring the existing chapter and physical contact.
    """
    quest = career.game.missions[key]
    copy = quest.copy_scene
    recipe = copy.production
    open_later_chapter(career, quest)
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    opening, balances = inventory(career), career.holdings()
    career.accept(key)
    career.accept(key, False)
    assert inventory(career)[recipe.material] == opening[recipe.material] + recipe.quantity
    report = ((1, key), (2, 0), (3, missions.COMPLETED))
    assert not fields(career.request(MISSION_STATE_REQUEST, *report), ENTER_SCENE)
    career.commit(key, False)
    enter = career.request(MISSION_SPECIAL_OPERATE, (1, key))
    assert fields(enter, ENTER_SCENE)[0][2] == career.role_id
    career.acknowledge(enter, copy.scene_class)
    career.acknowledge(career.request(LEAVE_COPY_SCENE), quest.scene_class)
    assert inventory(career)[recipe.product] == opening[recipe.product]
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), copy.scene_class)
    career.walk(copy.events[0].interaction)
    career.acknowledge(career.request(MISSION_STATE_REQUEST, *report), quest.scene_class)
    assert inventory(career)[recipe.material] == opening[recipe.material]
    assert inventory(career)[recipe.product] == opening[recipe.product] + 1
    career.commit(key)
    career.commit(key, False)
    native_receipt_matches_estimate(career, quest, opening, balances)
    print(json.dumps({"mission": key, "workshop": copy.scene_class, "product": recipe.product}), flush=True)


def garden(career, key, successor):
    """Grow one selected branch, buy fertilizer and apply it before the day resets.

    Args:
        career: Connected ordinary character.
        key: Native gardener purchase in the character's chosen branch.
        successor: Subsequent daily reset objective.
    """
    quest = career.game.missions[key]
    reset = career.game.missions[successor]
    opening = inventory(career)
    with career.game.world.transaction(write=True) as db:
        assert missions.accept(db, career.role_id, quest.prerequisite_id, missions.TURNED_IN, None)
        save_wallet_balance(db, career.role_id, SILVER_COIN, 4999)
    career.walk(quest.npc.area)
    career.accept(key, False)
    last = quest.pickup_chain[-1]
    career.walk(last.targets[0].objects[0].area, pickup=True)
    timed_action(career, last.pickup_mission_id, 0, seconds=5)
    assert not receipts(career, last.pickup_mission_id)
    for step in quest.pickup_chain:
        target = step.targets[0].objects[0]
        career.walk(target.area, require_step=True, pickup=True)
        timed_action(career, step.pickup_mission_id, 0, seconds=5)
        assert receipts(career, step.pickup_mission_id) == {target.object_id}
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    career.walk(MissionArea(tuple(career.scene().spawn), 1.0))
    career.walk(quest.turn_in_npc.area)
    career.commit(key, False)
    with career.game.world.transaction(write=True) as db:
        save_wallet_balance(db, career.role_id, SILVER_COIN, 5000)
    before_purchase, purchase_balance = inventory(career), career.holdings()
    career.commit(key)
    career.commit(key, False)
    native_receipt_matches_estimate(career, quest, before_purchase, purchase_balance, accepted=True)
    fertilizer, _ = quest.items[0]
    assert career.holdings()[1] == 0
    assert inventory(career)[fertilizer] == opening[fertilizer] + 1
    career.walk(MissionArea(tuple(career.scene().spawn), 1.0))
    career.walk(reset.npc.area)
    career.accept(successor, False)
    apply = reset.pickup_prerequisite
    before_application, reset_balance = inventory(career), career.holdings()
    career.walk(apply.targets[0].objects[0].area, pickup=True)
    timed_action(career, apply.pickup_mission_id, 0, seconds=5)
    assert inventory(career)[fertilizer] == opening[fertilizer]
    career.walk(reset.npc.area)
    career.accept(successor)
    career.commit(successor, False)
    career.clock.value += 86401
    career.commit(successor)
    career.commit(successor, False)
    assert career.stage(successor) == missions.TURNED_IN
    native_receipt_matches_estimate(career, reset, before_application, reset_balance)
    print(
        json.dumps({"mission": key, "price": 5000, "fertilize": apply.pickup_mission_id, "reset": successor}),
        flush=True,
    )


def train_forge(career):
    """Forge and settle each lesson using its genuine client formula request."""
    quest = career.game.missions[640]
    open_later_chapter(career, quest)
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    with career.game.world.transaction(write=True) as db:
        save_wallet_balance(db, career.role_id, SILVER_COIN, 20000)
    product = quest.item_operation.item_id
    opening = inventory(career)[product]
    arguments = ((1, quest.item_operation.source_id), (2, 0), (3, 1), (4, 0), (5, 0), (6, 1))
    career.accept(647, False)
    for count, key in enumerate((640, 647), 1):
        supplies, balances = inventory(career), career.holdings()
        career.accept(key)
        career.commit(key, False)
        career.request(CRAFTSMAN_FORGE, *arguments)
        career.request(CRAFTSMAN_FORGE, *arguments)
        assert inventory(career)[product] == opening + count
        career.commit(key)
        career.commit(key, False)
        native_receipt_matches_estimate(career, career.game.missions[key], supplies, balances)
        print(json.dumps({"mission": key, "necklace": product}), flush=True)


def train_elixir(career):
    """Keep the supplied native elixir in the bag while equipping it once."""
    key = 644
    quest = career.game.missions[key]
    open_later_chapter(career, quest)
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    item = quest.item_operation.item_id
    opening = inventory(career)[item]
    assert not fields(career.request(EQUIP_ELIXIR, (1, item + 1)), ELIXIR_RESULT)
    assert fields(career.request(EQUIP_ELIXIR, (1, item)), ELIXIR_RESULT) == [{1: item}]
    career.commit(key)
    assert opening > 0 and inventory(career)[item] == opening
    print(json.dumps({"mission": key, "elixir": item}), flush=True)


def light_artifact(career):
    """Consume one actual note to start the eight-second timer."""
    key = 4726
    quest = career.game.missions[key]
    open_later_chapter(career, quest)
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    career.accept(key)
    career.clock.value += 8
    career.commit(key, False)
    with career.game.world.transaction() as db:
        (guid,) = (stack.guid for stack in load_bag(db, career.role_id).values() if stack.item_id == quest.timer_item)
    opening = inventory(career)[quest.timer_item]
    career.request(USE_ITEM, (1, 0), (2, guid), (3, 1))
    career.request(USE_ITEM, (1, 0), (2, guid), (3, 1))
    assert inventory(career)[quest.timer_item] == opening - 1
    career.clock.value += 7
    career.commit(key, False)
    career.clock.value += 1
    career.commit(key)
    career.commit(key, False)
    print(json.dumps({"mission": key, "timer": 8, "note": quest.timer_item}), flush=True)


def observe_copy(career, key):
    """Follow a personal objective through two separate positions and return once.

    Args:
        career: Connected character owning the scene instance.
        key: Native Spirit Hall or jade search story quest.
    """
    quest = career.game.missions[key]
    private = quest.copy_scene
    if key != 4727:
        open_later_chapter(career, quest)
    travel(career, quest.scene_class)
    career.walk(quest.npc.area)
    career.accept(key)
    enter = career.request(MISSION_SPECIAL_OPERATE, (1, key))
    assert fields(enter, ENTER_SCENE)[0][2] == career.role_id
    career.acknowledge(enter, private.scene_class)
    report = ((1, key), (2, 0), (3, missions.COMPLETED))
    first, second = private.events
    assert not fields(career.request(MISSION_STATE_REQUEST, *report), ENTER_SCENE)
    before = inventory(career)
    career.walk(first.interaction)
    assert not fields(career.request(MISSION_STATE_REQUEST, *report), ENTER_SCENE)
    if first.consume_item:
        item = first.consume_item.item_id
        assert inventory(career)[item] == before[item] - 1
    assert not fields(career.request(MISSION_STATE_REQUEST, *report), ENTER_SCENE)
    career.walk(second.interaction)
    career.acknowledge(career.request(MISSION_STATE_REQUEST, *report), quest.scene_class)
    career.commit(key)
    career.commit(key, False)
    print(json.dumps({"mission": key, "personal": private.scene_class, "instance": career.role_id}), flush=True)


def test_native_supply_routes_tcp(tmp_path):
    """Play both verified routes on a fresh isolated database and TCP ports."""
    profile = load_profile()
    clock = Clock(1_810_000_000.0)
    database = tmp_path / "supplies.sqlite3"
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        checkpoint(game, "SupplyReserve", 2193)
        role = checkpoint(game, "SupplyRunner", 2193)
        with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
            trade(career)
            deliver(career)
            assemble_note(career)
            workshop(career, 3243)
            workshop(career, 3304)
            train_forge(career)
            train_elixir(career)
            light_artifact(career)
            observe_copy(career, 4727)
            observe_copy(career, 4460)


def inspect_and_assemble_note(career):
    """Complete each preceding inspection and earn the note from its pages."""
    with career.game.world.transaction(write=True) as db:
        save_role_progression(db, dict(career.role(), level=career.game.missions[4181].access.min_level))
    for key in range(4177, 4181):
        quest = career.game.missions[key]
        career.walk(quest.npc.area)
        career.accept(key)
        timed_action(career, key, 0)
        assert career.stage(key) == missions.ACCEPTED
        career.walk(quest.action)
        timed_action(career, key, 0)
        assert career.stage(key) == missions.COMPLETED
        career.walk(quest.turn_in_npc.area)
        career.commit(key)
        career.commit(key, False)
        assert career.stage(key) == missions.TURNED_IN
    assemble_note(career)


def buy_replacement_note(career):
    """Buy the same timer item at the mounted supplier without completing 4181."""
    quest = career.game.missions[4726]
    open_later_chapter(career, quest)
    with career.game.world.transaction(write=True) as db:
        save_wallet_balance(db, career.role_id, SILVER_COIN, 1000)
    shop = career.game.shop
    travel(career, shop.scene_class)
    actor = next(actor for actor in career.scene().npcs if actor.data_id == shop.npc_data_id)
    career.walk(MissionArea(tuple(actor.position), shop.radius))
    catalog = shop.catalogs[shop.shop_id]
    ((index, offer),) = tuple((index, row) for index, row in catalog.items() if row.item_id == quest.timer_item)
    opening = career.holdings()[1]
    assert inventory(career)[quest.timer_item] == 0
    career.request(SHOP_BUY, (1, shop.shop_id), (2, index), (3, 1))
    assert inventory(career)[quest.timer_item] == 1
    assert opening - career.holdings()[1] == offer.buy_price == 100
    assert career.stage(4181) is None


def test_native_note_sources_tcp(tmp_path):
    """Complete the Spirit Hall with both an earned note and a purchased replacement."""
    profile = load_profile()
    clock = Clock(1_810_000_000.0)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(profile, tmp_path / "notebook.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        for name, predecessor, get_note in (
            ("NoteInspection", 4176, inspect_and_assemble_note),
            ("NoteReplacement", 4725, buy_replacement_note),
        ):
            role = checkpoint(game, name, predecessor)
            with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
                get_note(career)
                light_artifact(career)
                observe_copy(career, 4727)
                assert career.stage(4727) == missions.TURNED_IN
                assert inventory(career)[game.missions[4726].timer_item] == 0


def test_garden_routes_tcp(tmp_path):
    """Check both distinct paid and applied fertilizer paths on the mounted map."""
    profile = load_profile()
    clock = Clock(1_810_000_000.0)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(profile, tmp_path / "garden.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        for key, reset in ((2919, 2921), (2926, 2928)):
            gardener = checkpoint(game, f"Garden{key}", 2193)
            with selected(game, clock, gardener, account="local", ticket=TEST_KEY) as career:
                garden(career, key, reset)


def check_clue_route(career, key):
    """Confirm all distinct native clue steps, assemble the result and pay it once.

    Args:
        career: Connected ordinary character in the cumulative profile.
        key: One of the three Crucible hand-ins.
    """
    quest = career.game.missions[key]
    open_later_chapter(career, quest)
    travel(career, quest.scene_class)
    dry = not career.scene().allow_pole_swim
    career.walk(quest.npc.area, dry_only=dry)
    career.accept(key, False)
    for step in quest.pickup_chain:
        for index, target in enumerate(step.targets):
            obj = target.objects[0]
            career.walk(obj.area, require_step=True, pickup=True, dry_only=dry)
            timed_action(career, step.pickup_mission_id, index, seconds=obj.seconds)
            assert obj.object_id in receipts(career, step.pickup_mission_id)
    career.walk(quest.npc.area, dry_only=dry)
    career.accept(key)
    career.commit(key, False)
    opening = inventory(career)
    recipe = quest.item_operation.use_recipe
    report = ((1, key), (2, 0), (3, missions.COMPLETED))
    career.request(MISSION_STATE_REQUEST, *report)
    career.request(MISSION_STATE_REQUEST, *report)
    product = quest.item_operation.item_id
    assert inventory(career)[product] == opening[product] + 1
    assert all(
        inventory(career)[entry.item_id] == opening[entry.item_id] - entry.quantity for entry in recipe.materials
    )
    career.walk(quest.turn_in_npc.area, dry_only=dry)
    career.commit(key)
    career.commit(key, False)
    assert inventory(career)[product] == opening[product]
    print(
        json.dumps(
            {
                "mission": key,
                "crucible": product,
                "client_steps": [step.pickup_mission_id for step in quest.pickup_chain],
            }
        ),
        flush=True,
    )


def check_media_route(career):
    """Collect and convert three media before activating the real Flamedancer card."""
    gather, lesson = (career.game.missions[key] for key in (1937, 1939))
    open_later_chapter(career, gather)
    travel(career, gather.scene_class)
    career.walk(gather.npc.area)
    career.accept(gather.mission_id)
    career.commit(gather.mission_id, False)
    for quest in (gather, lesson):
        step = quest.pickup_prerequisite
        for index, target in enumerate(step.targets):
            obj = target.objects[0]
            career.walk(obj.area, require_step=True, pickup=True)
            timed_action(career, step.pickup_mission_id, index, seconds=obj.seconds)
            assert obj.object_id in receipts(career, step.pickup_mission_id)
        if quest == gather:
            career.walk(quest.turn_in_npc.area)
            career.commit(quest.mission_id)
            career.commit(quest.mission_id, False)
    materials = {item_id: quantity for item_id, quantity in gather.items}
    assert all(inventory(career)[item_id] == quantity for item_id, quantity in materials.items())
    career.walk(lesson.npc.area)
    career.accept(lesson.mission_id)
    career.commit(lesson.mission_id, False)
    assert all(inventory(career)[item_id] == 0 for item_id in materials)
    with career.game.world.transaction() as db:
        item = lesson.item_operation.item_id
        (guid,) = (stack.guid for stack in load_bag(db, career.role_id).values() if stack.item_id == item)
        assert (
            missions.mission_stage(db, career.role_id, lesson.pickup_prerequisite.pickup_mission_id)
            == missions.TURNED_IN
        )
    assert fields(career.request(USE_ITEM, (1, 0), (2, guid), (3, 1)), SYNC_PNEUMA)
    assert inventory(career)[item] == 0
    career.commit(lesson.mission_id)
    career.commit(lesson.mission_id, False)
    print(json.dumps({"mission": 1939, "card": item, "converted": len(materials), "gathering": 1937}), flush=True)


def test_native_crucibles_and_pneuma_tcp(tmp_path):
    """Replay the four remaining G3 item objectives and the necessary earlier island lesson."""
    profile = load_profile()
    clock = Clock(1_810_000_000.0)
    database = tmp_path / "crucibles.sqlite3"
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        role = checkpoint(game, "ClueCollector", 2193)
        with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
            for key in (2984, 2995, 3412):
                check_clue_route(career, key)
            check_media_route(career)
