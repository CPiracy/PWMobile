"""Check that accepting a one-time quest can issue all of its bound materials."""

from functools import partial

import pytest
import test_global_game as fixture
from loopback_client import integer
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_inventory import USE_ITEM, add_items, load_bag
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE_REQUEST,
)
from pwm.protocol.global_wire import LOGIN_RESULT


@pytest.mark.parametrize("filled", (False, True))
def test_acceptance_issues_all_materials_once_or_leaves_no_state(tmp_path, filled):
    """Use real accept packets with and without enough space to grant the kit.

    Args:
        tmp_path: Isolated world database directory.
        filled: Whether a previous item occupies one of the four slots.
    """
    materials = (1160, 1161, 1162, 1163)
    old_item = 9001
    bag = {"slots": 4, "items": {str(key): {"bound": True, "max_stack": 1} for key in (*materials, old_item)}}
    actor = flat_scene().npcs[0]
    row = {
        "mission_id": 4181,
        "prerequisite_id": None,
        "scene_class": CITY,
        "npc": {"position": list(SPAWN), "radius": 2, "data_id": actor.data_id},
        "action": {"speak": True},
        "entry_items": [{"item_id": key, "quantity": 1} for key in materials],
    }
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "entry.sqlite3"
    configured = dict(
        quest=[row],
        bag=bag,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    with (
        case.serve(flat_scene(), **configured) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "NoteCollector")
        case.read_scene(client, role, class_id=CITY)
        client.send(ENTER_SCENE_OK, integer(1, 1))
        packets_through_heartbeat(client)
        if filled:
            with game.world.transaction(write=True) as db:
                assert add_items(db, role, game.bag, old_item, 1)
        result = request_result(client, MISSION_ACCEPT, 4181, MISSION_ACCEPT_RESULT)
        assert result[2] == (not filled)
        assert request_result(client, MISSION_ACCEPT, 4181, MISSION_ACCEPT_RESULT)[2] == 0
        with game.world.transaction() as db:
            state = missions.mission_stage(db, role, 4181)
            assert state == (missions.ACCEPTED if not filled else None)
            assert {stack.item_id: stack.quantity for stack in load_bag(db, role).values()} == (
                dict.fromkeys(materials, 1) if not filled else {old_item: 1}
            )


def test_page_use_requires_all_materials_then_delivers_once(tmp_path):
    """Assemble four owned pages and verify the product hand-in over TCP.

    Args:
        tmp_path: Isolated gameplay database and disposable roles.
    """
    materials, note = (1160, 1161, 1162, 1163), 1164
    actor = flat_scene().npcs[0]
    row = {
        "mission_id": 4181,
        "prerequisite_id": None,
        "scene_class": CITY,
        "npc": {"position": list(SPAWN), "radius": 2, "data_id": actor.data_id},
        "action": {
            "item_operation": {
                "kind": "deliver",
                "item_id": note,
                "count": 1,
                "source_id": actor.data_id,
                "use_recipe": {
                    "trigger_item": materials[0],
                    "materials": [{"item_id": key, "quantity": 1} for key in materials],
                },
            }
        },
    }
    bag = {"slots": 4, "items": {str(key): {"bound": True, "max_stack": 1} for key in (*materials, note)}}
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "note.sqlite3"
    configured = dict(
        quest=[row],
        bag=bag,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    with (
        case.serve(flat_scene(), **configured) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "Librarian")
        case.read_scene(client, role, class_id=CITY)
        client.send(ENTER_SCENE_OK, integer(1, 1))
        packets_through_heartbeat(client)
        with game.world.transaction(write=True) as db:
            for key in materials[:-1]:
                assert add_items(db, role, game.bag, key, 1)
            guid = next(stack.guid for stack in load_bag(db, role).values() if stack.item_id == materials[0])
        use = integer(1, 0) + integer(2, guid) + integer(3, 1)
        client.send(USE_ITEM, use)
        packets_through_heartbeat(client)
        assert request_result(client, MISSION_ACCEPT, 4181, MISSION_ACCEPT_RESULT)[2] == 1
        client.send(USE_ITEM, use)
        packets_through_heartbeat(client)
        with game.world.transaction(write=True) as db:
            assert {stack.item_id for stack in load_bag(db, role).values()} == set(materials[:-1])
            assert add_items(db, role, game.bag, materials[-1], 1)
        client.send(USE_ITEM, use)
        packets_through_heartbeat(client)
        client.send(USE_ITEM, use)
        packets_through_heartbeat(client)
        with game.world.transaction() as db:
            assert {stack.item_id for stack in load_bag(db, role).values()} == {note}
        assert request_result(client, MISSION_COMMIT, 4181, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 4181, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            assert missions.mission_stage(db, role, 4181) == missions.TURNED_IN
            assert not load_bag(db, role)


def test_crucible_contact_recipe_recognizes_production_not_preexisting_result(tmp_path):
    """Require the explicit local assembly before accepting any matching Time Mark.

    Args:
        tmp_path: Isolated world database for the simulated Crucible.
    """
    materials, mark = (1153, 1154, 1155), 1157
    actor = flat_scene().npcs[0]
    row = {
        "mission_id": 3412,
        "prerequisite_id": None,
        "scene_class": CITY,
        "npc": {"position": list(SPAWN), "radius": 2, "data_id": actor.data_id},
        "action": {
            "item_operation": {
                "kind": "deliver",
                "item_id": mark,
                "count": 1,
                "source_id": actor.data_id,
                "use_recipe": {"materials": [{"item_id": key, "quantity": 1} for key in materials]},
            }
        },
        "entry_items": [{"item_id": key, "quantity": 1} for key in materials],
    }
    bag = {"slots": 4, "items": {str(key): {"bound": True, "max_stack": 10} for key in (*materials, mark)}}
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "crucible.sqlite3"
    configured = dict(
        quest=[row],
        bag=bag,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    with (
        case.serve(flat_scene(), **configured) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "Refiner")
        case.read_scene(client, role, class_id=CITY)
        client.send(ENTER_SCENE_OK, integer(1, 1))
        packets_through_heartbeat(client)
        with game.world.transaction(write=True) as db:
            assert add_items(db, role, game.bag, mark, 1)
        assert request_result(client, MISSION_ACCEPT, 3412, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 3412, MISSION_COMMIT_RESULT)[2] == 0
        use = integer(1, 3412) + integer(2, 0) + integer(3, missions.COMPLETED)
        client.send(MISSION_STATE_REQUEST, use)
        packets_through_heartbeat(client)
        client.send(MISSION_STATE_REQUEST, use)
        packets_through_heartbeat(client)
        with game.world.transaction() as db:
            assert {stack.item_id: stack.quantity for stack in load_bag(db, role).values()} == {mark: 2}
        assert request_result(client, MISSION_COMMIT, 3412, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 3412, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            assert {stack.item_id: stack.quantity for stack in load_bag(db, role).values()} == {mark: 1}
