"""Exercise the acceptance refinement objective using earned mission rewards."""

from dataclasses import replace

import acceptance_starts
import pytest
import test_global_game as fixture
from acceptance_navigation import route_to
from loopback_client import integer, position
from test_acceptance_reach_navigation import flat_scene

from pwm.db import missions as mission_store
from pwm.db.refinement import refinement_levels
from pwm.game.global_equipment import EQUIP_ITEM, WEAPON_SLOT, load_equipment
from pwm.game.global_game import SceneNpc
from pwm.game.global_inventory import EquipmentRule, load_bag, parse_bag


@pytest.mark.parametrize("equipped", [False, True], ids=["backpack", "equipped"])
@pytest.mark.parametrize("material_count", [1, 2], ids=["single-stone", "stacked-stones"])
@pytest.mark.parametrize("local_lesson", [False, True], ids=["configured", "quest-trainer"])
def test_acceptance_refinement_spends_one_earned_stone(tmp_path, equipped, material_count, local_lesson):
    """Refine the original earned item's GUID through ordinary TCP and settle the quest.

    Args:
        tmp_path: Isolated database directory for the two server lifetimes.
        equipped: Whether to equip the earned weapon before refinement.
        material_count: Amount of earned material before the one-rank step.
        local_lesson: Use the quest contact where the default workshop is absent.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "refine-route.sqlite3"
    weapon, material = 96514, 2000
    scene = replace(
        flat_scene(4),
        class_id=41,
        npcs=(
            SceneNpc(6001, 601, (0.25, 2.5, 0.25), 1, 0),
            SceneNpc(6002, 602, (1.25, 2.5, 0.25), 1, 0),
        ),
    )
    giver = {"data_id": 601, "position": list(scene.spawn), "radius": 0.25}
    refiner = {"data_id": 602, "position": list(scene.npcs[1].position), "radius": 0.25}
    bag = parse_bag(
        {
            "slots": 4,
            "items": {
                str(item): {"max_stack": 10 if item == material else 1, "bound": True} for item in (weapon, material)
            },
            "refinement": {
                "item_id": weapon,
                "material_id": material,
                "material_quantity": 1,
                "min_level": 1,
                "npc_data_id": 603 if local_lesson else 602,
                "npc_radius": 1,
            },
        }
    )
    bag = replace(bag, equipment={weapon: EquipmentRule(0, 1, 999, 4)})
    quests = [
        {
            "scene_class": 41,
            "mission_id": 7101,
            "npc": giver,
            "turn_in_npc": giver,
            "action": {"complete_on_accept": True},
            "items": [{"item_id": weapon, "quantity": 1}, {"item_id": material, "quantity": material_count}],
        },
        {
            "scene_class": 41,
            "mission_id": 7102,
            "prerequisite_id": 7101,
            "npc": giver,
            "turn_in_npc": giver if local_lesson else refiner,
            "action": {"refine_gear": {"item_ids": [weapon], "level": 1}},
        },
    ]
    options = dict(quest=quests, starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS, bag=bag)
    with case.serve(scene, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "RefineRoute", profession=4)
            case.read_scene(client, role, class_id=41)
            client.send(10276, integer(1, 1))
            client.send(1)
            acceptance_starts.wait_for(client, 2)
            client.send(11257, integer(1, 7101))
            assert acceptance_starts.wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, 7101))
            assert acceptance_starts.wait_for(client, 12550) == {1: 7101, 2: 1}
            if local_lesson:
                with web.transaction() as database:
                    rewards = {item.item_id: item.guid for item in load_bag(database, role).values()}
                client.send(
                    acceptance_starts.REFINE_EQUIPMENT,
                    integer(1, acceptance_starts.BACKPACK)
                    + integer(2, rewards[weapon])
                    + integer(3, rewards[material])
                    + integer(7, 6001),
                )
                client.send(1)
                acceptance_starts.wait_for(client, 2)
                with web.transaction() as database:
                    assert refinement_levels(database, role, weapon) == {}
                    assert {item.item_id: item.quantity for item in load_bag(database, role).values()} == {
                        weapon: 1,
                        material: material_count,
                    }
            client.send(11257, integer(1, 7102))
            assert acceptance_starts.wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, 7102))
            assert acceptance_starts.wait_for(client, 12550) == {1: 7102, 2: 0}
            with web.transaction() as database:
                (gear,) = [stack for stack in load_bag(database, role).values() if stack.item_id == weapon]
                assert refinement_levels(database, role, weapon) == {}
                assert mission_store.mission_stage(database, role, 7102) == mission_store.ACCEPTED
            if equipped:
                client.send(EQUIP_ITEM, integer(1, gear.guid))
                client.send(1)
                acceptance_starts.wait_for(client, 2)
                with web.transaction() as database:
                    assert load_equipment(database, role)[WEAPON_SLOT] == gear

            def walk_area(connection, state, current_scene, start, area):
                """Walk the checked fixture route to the refiner.

                Args:
                    connection: Connected loopback client for the selected role.
                    state: Persisted account and role checkpoint.
                    current_scene: Checked scene containing the refiner.
                    start: Saved position before walking.
                    area: Objective area of the refiner.

                Returns:
                    Confirmed persisted position after the movement.
                """
                for point in route_to(current_scene, start, area):
                    connection.send(13032, position(point))
                connection.send(1)
                acceptance_starts.wait_for(connection, 2)
                saved = tuple(game.role(state[0], state[1])[axis] for axis in "xyz")
                assert current_scene.reaches_objective(saved, area, inclusive=False)
                return saved

            state = ("local", role, 41, scene.spawn, 7102, "4:0")
            saved, refined = acceptance_starts.complete_refinement(
                client, state, game.missions[7102], web, game, walk_area
            )
            saved = walk_area(client, state, scene, saved, game.missions[7102].turn_in_npc.area)
            assert refined == (weapon, gear.guid, 1)
            client.send(12895, integer(1, 7102))
            assert acceptance_starts.wait_for(client, 12550) == {1: 7102, 2: 1}
    with case.serve(scene, **options) as (web, game):
        with web.transaction() as database:
            assert refinement_levels(database, role, weapon) == {gear.guid: 1}
            assert (
                sum(stack.quantity for stack in load_bag(database, role).values() if stack.item_id == material)
                == material_count - 1
            )
            assert mission_store.mission_stage(database, role, 7102) == mission_store.TURNED_IN
