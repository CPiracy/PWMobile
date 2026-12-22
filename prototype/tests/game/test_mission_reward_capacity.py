"""Exercise mission item delivery when the regular backpack is full."""

import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer

from pwm.db import missions as mission_store
from pwm.game.global_game import Scene
from pwm.game.global_inventory import consume_item_stack, load_bag
from pwm.game.global_shop import SILVER_COIN, wallet_balance


def test_full_backpack_preserves_completed_mission_until_reward_can_fit(tmp_path):
    """Keep the mission and existing items unchanged on refusal, then deliver once."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mission-reward.sqlite3"
    scene = Scene(41, (0.0, 0.0, 0.0))
    mission_id, filler, reward = 17, 6001, 6002
    quest = {
        "mission_id": mission_id,
        "scene_class": scene.class_id,
        "npc": {"data_id": 123, "position": list(scene.spawn), "radius": 2},
        "action": {"complete_on_accept": True},
        "experience": 7,
        "silver": 11,
        "items": [{"item_id": reward, "quantity": 1}],
    }
    bag = {"slots": 1, "items": {str(key): {"max_stack": 1, "bound": True} for key in (filler, reward)}}
    with case.serve(scene, quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        _, ticket = case.ticket(web, fixture.TEST_KEY)
        with case.connect(game, ticket) as client:
            case.take(client, 10003)
            role = case.create(client, "FullMissionBag")
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            wait_for(client, 11306, repeated=True)
            assert game.grant_item("local", role, filler, 1)
            request = integer(1, mission_id)
            client.send(11257, request)
            assert wait_for(client, 10482)[2] == 1
            before = game.role("local", role)
            with web.transaction() as database:
                occupied = load_bag(database, role)
                silver = wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
                assert mission_store.mission_stage(database, role, mission_id) == mission_store.COMPLETED
            client.send(12895, request)
            assert wait_for(client, 12550) == {1: mission_id, 2: 0}
            assert game.role("local", role) == before
            with web.transaction(write=True) as database:
                assert load_bag(database, role) == occupied
                assert wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == silver
                assert mission_store.mission_stage(database, role, mission_id) == mission_store.COMPLETED
                ((slot, stack),) = occupied.items()
                consume_item_stack(database, role, slot, stack, 1)
            client.send(12895, request)
            assert wait_for(client, 12550) == {1: mission_id, 2: 1}
            client.send(12895, request)
            assert wait_for(client, 12550) == {1: mission_id, 2: 0}
            after = game.role("local", role)
            assert after["experience"] == before["experience"] + 7
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, mission_id) == mission_store.TURNED_IN
                assert wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == silver + 11
                assert [(stack.item_id, stack.quantity) for stack in load_bag(database, role).values()] == [(reward, 1)]
