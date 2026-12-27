"""Verify that the mounted 2339 delivery can use a locally gathered and cooked supply."""

import json
from math import dist
from unittest.mock import patch

from acceptance_exorcism import checkpoint, inventory
from acceptance_late_progression import Clock, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from test_global_game import ACCOUNTS, TEST_KEY

from pwm.db import missions
from pwm.db.craft import craft_state
from pwm.game.global_craft import COOKING, GATHER, HERB_GATHERING, MAKE, craft_ranks
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MISSION_STATE_REQUEST, MissionArea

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


def make_and_deliver(career, recipe, starting_holdings):
    """Make four lots, then observe the ordinary quest debit and its one payout.

    Args:
        career: Authenticated test character with the harvested materials.
        recipe: Mounted recipe for one batch.
        starting_holdings: Progression and wallet state before harvesting.
    """
    game = career.game
    quest = game.missions[DELIVERY]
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
            career.commit(DELIVERY, False)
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
    career.commit(DELIVERY)
    career.commit(DELIVERY, False)
    payout = tuple(new - old for new, old in zip(career.holdings(), before, strict=True))
    assert payout == (quest.experience, quest.silver, quest.skill_soul)
    assert career.stage(DELIVERY) == missions.TURNED_IN
    assert inventory(career)[PRODUCT] == 0
    assert crafting_state(career) == (960, 2, 4)
    print(
        json.dumps(
            {
                "mission": DELIVERY,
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
