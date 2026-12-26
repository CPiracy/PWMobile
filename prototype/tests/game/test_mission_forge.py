"""Exercise the native one-cycle tutorial forge with real local TCP."""

from functools import partial

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import LOGIN_RESULT

FORGE = 12221


def forge_rows():
    """Mount the native two-step tutorial and its verified one-cycle necklace recipe."""
    contact = {"position": list(SPAWN), "radius": 0.2, "data_id": flat_scene().npcs[0].data_id}
    materials = [{"item_id": item_id, "quantity": amount} for item_id, amount in ((8802, 1), (8600, 1), (8500, 10))]
    recipe = {"materials": materials, "silver": 10000}
    first = {
        "mission_id": 640,
        "prerequisite_id": None,
        "scene_class": CITY,
        "npc": contact,
        "action": {
            "item_operation": {
                "kind": "craft",
                "item_id": 35350,
                "count": 1,
                "source_id": 1,
                "count_by": "operations",
                "forge_recipe": recipe,
            },
        },
        "entry_items": [{**item, "quantity": item["quantity"] * 2} for item in materials],
    }
    second = {key: value for key, value in first.items() if key != "entry_items"} | {
        "mission_id": 647,
        "prerequisite_id": 640,
    }
    return [first, second]


def test_forge_charges_actual_materials_and_credits_the_active_lesson(tmp_path):
    """Refuse an early or underfunded cycle and complete each accepted objective once.

    Args:
        tmp_path: Isolated SQLite store hosting this role and its supplies.
    """
    bag = {"slots": 7, "items": {str(key): {"bound": True, "max_stack": 99} for key in (8802, 8600, 8500, 35350)}}
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "forge.sqlite3"
    configured = dict(
        quest=forge_rows(),
        bag=bag,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    with (
        case.serve(flat_scene(), **configured) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "ForgeLearner")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        payload = b"".join(integer(field, value) for field, value in enumerate((1, 0, 1, 0, 0, 1), 1))
        assert request_result(client, MISSION_ACCEPT, 647, MISSION_ACCEPT_RESULT)[2] == 0
        assert request_result(client, MISSION_ACCEPT, 640, MISSION_ACCEPT_RESULT)[2] == 1
        client.send(FORGE, payload)
        packets_through_heartbeat(client)
        with game.world.transaction(write=True) as db:
            assert missions.mission_stage(db, role, 640) == missions.ACCEPTED
            save_wallet_balance(db, role, SILVER_COIN, 20000)
        for key in (640, 647):
            client.send(FORGE, payload)
            packets_through_heartbeat(client)
            client.send(FORGE, payload)
            packets_through_heartbeat(client)
            assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 1
            if key == 640:
                assert request_result(client, MISSION_ACCEPT, 647, MISSION_ACCEPT_RESULT)[2] == 1
        with game.world.transaction() as db:
            assert {stack.item_id: stack.quantity for stack in load_bag(db, role).values()} == {35350: 2}
            assert wallet_balance(db, role, SILVER_COIN, 0) == 0
