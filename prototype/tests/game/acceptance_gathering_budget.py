"""Verify mounted quest deliveries using locally gathered and cooked supplies."""

import json
from math import dist
from unittest.mock import patch

from acceptance_exorcism import checkpoint, inventory, timed_action
from acceptance_late_progression import Clock, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from acceptance_rank_ladder import private_fight
from test_global_game import ACCOUNTS, TEST_KEY

from pwm.db import missions
from pwm.db.craft import craft_state
from pwm.db.roles import save_role_progression
from pwm.game.global_craft import COOKING, GATHER, HERB_GATHERING, MAKE, craft_ranks
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST, MissionArea

MATERIAL, PRODUCT = 7102, 6202
CHOICE, DELIVERY = 2337, 2339


def crafting_state(career):
    """Read the real transaction counts and remaining vigor.

    Args:
        career: Authenticated test character.

    Returns:
        Remaining vigor and completed gather and craft counts.
    """
    with career.game.world.transaction() as connection:
        return craft_state(connection, career.role_id, career.game.craft.starting_vigor)


def collect_material(career, source):
    """Harvest two loads from the authored node and verify its respawn delay.

    Args:
        career: Authenticated test character starting in the quest's city.
        source: Mounted source whose center determines the real gathering radius.
    """
    assert crafting_state(career) == (1000, 0, 0)
    assert inventory(career)[MATERIAL] == 0
    arguments = ((1, source.pos_id), (2, source.index))
    career.request(GATHER, *arguments)
    assert crafting_state(career) == (1000, 0, 0)

    travel(career, source.scene_class)
    approach = career.scene().ground.resolve_entry(source.position, recovery=True)
    margin = source.radius - dist(approach, source.position)
    assert margin > 0
    career.walk(MissionArea(approach, min(1.0, margin)))
    role = career.role()
    point = tuple(role[axis] for axis in "xyz")
    assert dist(point, source.position) <= source.radius
    print(json.dumps({"gather_approach": point, "source": source.position, "radius": source.radius}))
    career.request(GATHER, *arguments)
    assert crafting_state(career) == (990, 1, 0)
    assert inventory(career)[MATERIAL] == 10
    career.request(GATHER, *arguments)
    assert crafting_state(career) == (990, 1, 0)
    assert inventory(career)[MATERIAL] == 10

    career.clock.value += source.respawn_seconds
    career.game.service_actions()
    career.request(GATHER, *arguments)
    assert crafting_state(career) == (980, 2, 0)
    assert inventory(career)[MATERIAL] == 20
    with career.game.world.transaction() as connection:
        material = [stack for stack in load_bag(connection, career.role_id).values() if stack.item_id == MATERIAL]
    assert sum(stack.quantity for stack in material if not stack.bound) == 20


def make_and_deliver(career, recipe, starting_holdings, mission_id=DELIVERY):
    """Make four lots, then observe the ordinary quest debit and its one payout.

    Args:
        career: Authenticated test character with the harvested materials.
        recipe: Mounted recipe for one batch.
        starting_holdings: Progression and wallet state before harvesting.
        mission_id: Active food delivery to settle after crafting.
    """
    game = career.game
    quest = game.missions[mission_id]
    travel(career, quest.scene_class)
    career.walk(quest.turn_in_npc.area)
    assert inventory(career)[PRODUCT] == 0

    arguments = ((1, recipe.item_id), (2, recipe.material_id), (3, 1))
    for batch in range(1, 5):
        career.request(MAKE, *arguments)
        assert crafting_state(career) == (980 - 5 * batch, 2, batch)
        goods = inventory(career)
        assert (goods[MATERIAL], goods[PRODUCT]) == (20 - 5 * batch, 5 * batch)
        if batch < 4:
            career.commit(mission_id, False)
            assert inventory(career) == goods
    career.request(MAKE, *arguments)
    assert crafting_state(career) == (960, 2, 4)
    assert inventory(career)[PRODUCT] == 20

    with game.world.transaction() as connection:
        prepared = [stack for stack in load_bag(connection, career.role_id).values() if stack.item_id == PRODUCT]
    bound = game.bag.items[PRODUCT].bound
    assert sum(stack.quantity for stack in prepared if stack.bound == bound) == 20
    before = career.holdings()
    assert before == starting_holdings
    career.commit(mission_id)
    career.commit(mission_id, False)
    payout = tuple(new - old for new, old in zip(career.holdings(), before, strict=True))
    assert payout == (quest.experience, quest.silver, quest.skill_soul)
    assert career.stage(mission_id) == missions.TURNED_IN
    assert inventory(career)[PRODUCT] == 0
    assert crafting_state(career) == (960, 2, 4)
    print(
        json.dumps(
            {
                "mission": mission_id,
                "material": MATERIAL,
                "product": PRODUCT,
                "product_bound": bound,
                "vigor_spent": 40,
                "operations": {"gather": 2, "make": 4},
                "payout": payout,
            }
        )
    )


def test_native_gather_make_and_deliver_6202(tmp_path):
    """Check travel, respawn and hand-in from the configured skill and vigor defaults.

    Args:
        tmp_path: Isolated campaign database directory.
    """
    clock = Clock(1_810_000_000.0)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "cooking.sqlite", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = checkpoint(game, "GatherCook", 2336)
        with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
            profile = game.craft
            (source,) = (source for source in profile.sources if source.item_id == MATERIAL)
            (recipe,) = (recipe for recipe in profile.recipes if recipe.item_id == PRODUCT)
            with game.world.transaction() as connection:
                levels, _ = craft_ranks(connection, role, profile)
            assert career.role()["level"] >= profile.min_role_level == 1
            assert levels[HERB_GATHERING] == levels[COOKING] == 50
            assert (source.scene_class, source.pos_id, source.respawn_seconds) == (92, 22, 3)
            assert (source.skill_type, recipe.skill_type) == (HERB_GATHERING, COOKING)
            assert (source.quantity, source.vigor, source.skill_level) == (10, 10, 20)
            assert (
                recipe.material_id,
                recipe.material_quantity,
                recipe.quantity,
                recipe.vigor,
                recipe.skill_level,
            ) == (
                MATERIAL,
                5,
                5,
                5,
                20,
            )

            career.walk(game.missions[CHOICE].npc.area)
            career.accept(CHOICE)
            career.request(MISSION_STATE_REQUEST, (1, CHOICE), (2, 1), (3, missions.COMPLETED))
            assert career.stage(CHOICE) == missions.TURNED_IN
            assert career.stage(DELIVERY) == missions.ACCEPTED
            starting_holdings = career.holdings()
            collect_material(career, source)
            make_and_deliver(career, recipe, starting_holdings)


def late_cook(game, profession, name, *, trial_paid=False):
    """Restore a role immediately before 3233 or a saved pre-level menu check.

    Args:
        game: Mounted game with ordinary progression rules.
        profession: Creation profession for this role.
        name: Distinct character name in the isolated account.
        trial_paid: Prepare a level-99 negative control with 3233 already settled.

    Returns:
        The character ID at the public arrival with the selected predecessor.
    """
    scene = game.scenes[11]
    role = game.create_role("local", name, {2: 0, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131])
    game.save_position("local", role["id"], tuple(scene.spawn), scene=scene)
    experience = game.automatic_progression.rules[profession][99][0]
    trial_xp = game.missions[3233].experience
    with game.world.transaction(write=True) as db:
        save_role_progression(db, dict(role, level=99, experience=experience - trial_xp))
        predecessor = 3233 if trial_paid else 3232
        assert missions.accept(db, role["id"], predecessor, missions.TURNED_IN, None)
    return role["id"]


def start_late_choice(career, option, delivery, timed):
    """Earn level 100 through the mounted copy and commit the selected branch once.

    Args:
        career: Level-99 role whose 3232 predecessor is already paid.
        option: Selected index of the 3234 menu.
        delivery: Food delivery on the selected branch.
        timed: Area action on the selected branch.
    """
    game = career.game
    quest = game.missions[3234]
    career.walk(quest.npc.area)
    career.accept(3234, False)
    career.request(MISSION_SPECIAL_OPERATE, (1, 3233))
    assert career.scene().class_id == 11 and career.stage(3233) is None
    private_fight(career, 3233)
    assert career.role()["level"] == 100
    assert career.scene().class_id == 11

    career.accept(3234)
    before = career.holdings()
    career.request(MISSION_STATE_REQUEST, (1, 3234), (2, option), (3, missions.COMPLETED))
    outcome = delivery if option == 0 else timed
    with game.world.transaction() as db:
        assert missions.selected_successor(db, career.role_id, 3234) == outcome
    assert career.stage(3234) == missions.TURNED_IN
    career.request(MISSION_STATE_REQUEST, (1, 3234), (2, 1 - option), (3, missions.COMPLETED))
    assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
        quest.experience,
        quest.silver,
        quest.skill_soul,
    )


def late_area_receipts(career, mission_id):
    """Read the recorded area prerequisite for a late branch.

    Args:
        career: Authenticated test character.
        mission_id: Owner of the timed public area.

    Returns:
        Confirmed area indices mapped to their persisted definition.
    """
    with career.game.world.transaction() as db:
        return missions.area_receipts(db, career.role_id, mission_id)


def finish_late_area(career, mission_id):
    """Enter, interrupt and finish the timed area before reporting at the NPC.

    Args:
        career: Authenticated test character with the active branch prerequisites.
        mission_id: Selected 3236 or 3237 public action.
    """
    quest = career.game.missions[mission_id]
    (area,) = quest.area_prerequisite.areas
    assert area.seconds == 2
    assert career.stage(mission_id) is None
    career.walk(quest.npc.area)
    career.accept(mission_id, False)
    career.walk(area)
    career.request(MISSION_STATE_REQUEST, (1, mission_id), (2, 0), (3, missions.ACCEPTED))
    career.clock.value += 1
    career.request(MISSION_STATE_REQUEST, (1, mission_id), (2, 0), (3, missions.COMPLETED))
    assert not late_area_receipts(career, mission_id)

    career.walk(quest.npc.area)
    career.walk(area)
    career.request(MISSION_STATE_REQUEST, (1, mission_id), (2, 0), (3, missions.COMPLETED))
    assert not late_area_receipts(career, mission_id)
    career.request(MISSION_STATE_REQUEST, (1, mission_id), (2, 0), (3, missions.ACCEPTED))
    timed_action(career, mission_id, 0, area.seconds)
    assert late_area_receipts(career, mission_id) == {0: quest.area_definition()}
    career.finish(mission_id)


def test_native_late_collection_choices_3235_and_3238(tmp_path):
    """Exercise both late choices with their real entry, food and area obligations.

    Args:
        tmp_path: Isolated campaign database directory.
    """
    clock = Clock(1_810_000_000.0)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "late-cooking.sqlite", ACCOUNTS, clock=clock) as (_, game),
    ):
        (source,) = (source for source in game.craft.sources if source.item_id == MATERIAL)
        (recipe,) = (recipe for recipe in game.craft.recipes if recipe.item_id == PRODUCT)
        assert tuple(game.missions[3233].copy_scene.allowed_professions) == (4, 5, 7, 12)
        for profession, paid in ((4, True), (0, False)):
            blocked = late_cook(game, profession, f"BlockedCook{profession}", trial_paid=paid)
            with selected(game, clock, blocked, account="local", ticket=TEST_KEY) as career:
                revision = 3234 if paid else 3233
                career.walk(game.missions[revision].npc.area)
                career.accept(revision, False)
                career.request(MISSION_SPECIAL_OPERATE, (1, 3233))
                assert career.scene().class_id == 11 and career.stage(revision) is None

        for profession, option, delivery, timed, opposite in ((4, 0, 3235, 3237, 3238), (5, 1, 3238, 3236, 3235)):
            role = late_cook(game, profession, f"LateCook{option}")
            with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
                start_late_choice(career, option, delivery, timed)
                career.accept(opposite, False)
                career.commit(opposite, False)
                if option == 1:
                    career.accept(delivery, False)
                    finish_late_area(career, timed)
                    career.accept(delivery)
                else:
                    career.accept(timed, False)
                    assert career.stage(delivery) == missions.ACCEPTED

                starting_holdings = career.holdings()
                collect_material(career, source)
                make_and_deliver(career, recipe, starting_holdings, delivery)
                if option == 0:
                    finish_late_area(career, timed)
                career.finish(3239)
                assert career.stage(opposite) is None
                assert all(career.stage(key) == missions.TURNED_IN for key in (3233, 3234, delivery, timed, 3239))
                print(json.dumps({"profession": profession, "choice": option, "delivery": delivery, "timed": timed}))
