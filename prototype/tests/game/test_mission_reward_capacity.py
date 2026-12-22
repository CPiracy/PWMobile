"""Exercise atomic mission rewards when delivery fails."""

from functools import partial

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions as mission_store
from pwm.db.errors import IntegrityError
from pwm.db.titles import award_title, load_titles
from pwm.game.global_game import GlobalGameServer, Scene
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


def test_first_title_write_failure_rolls_back_mission_and_all_rewards(tmp_path):
    """Retain the completed objective until the entire reward can be committed.

    Args:
        tmp_path: Isolated world database shared across two server launches.
    """
    scene = Scene(41, (0.0, 0.0, 0.0))
    mission_id, title, reward = 701, 91001, 92001
    quest = {
        "mission_id": mission_id,
        "scene_class": scene.class_id,
        "npc": {"data_id": 123, "position": list(scene.spawn), "radius": 2},
        "action": {"complete_on_accept": True},
        "experience": 7,
        "silver": 11,
        "skill_soul": 3,
        "title_id": title,
        "items": [{"item_id": reward, "quantity": 1}],
    }
    world = partial(
        LocalWorldServer, tmp_path / "title-reward.db", port=0, accounts={"local": "synthetic-title-reward-account-key"}
    )
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=scene,
        send_mask=b"synthetic",
        quest=quest,
        bag={"slots": 2, "items": {str(reward): {"max_stack": 5, "bound": True}}},
        starting_stats={"1:0": {"max_hp": 11, "max_mp": 13, "strength": 1, "dexterity": 2, "vitality": 3, "magic": 4}},
    )
    with world() as web, launch(web) as game:
        web.clock = lambda: 1000
        role = game.create_role("local", "RewardCheck", {2: 0, 3: 1}, ())["id"]
        mission = game.missions[mission_id]
        assert game.change_mission("local", role, mission, commit=False)
        before = game.role("local", role)
        with web.transaction(write=True) as db:
            silver = wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
            assert mission_store.mission_stage(db, role, mission_id) == mission_store.COMPLETED
            db.connection().exec_driver_sql(
                "CREATE TRIGGER skip_title BEFORE INSERT ON global_role_titles BEGIN SELECT RAISE(IGNORE); END"
            )
        with pytest.raises(IntegrityError, match="title award"):
            game.change_mission("local", role, mission, commit=True)
        assert game.role("local", role) == before
        with web.transaction() as db:
            assert mission_store.mission_stage(db, role, mission_id) == mission_store.COMPLETED
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == silver
            assert not load_bag(db, role) and not load_titles(db, role)

    with world() as web, launch(web) as game:
        web.clock = lambda: 1001
        mission = game.missions[mission_id]
        with web.transaction(write=True) as db:
            db.connection().exec_driver_sql("DROP TRIGGER skip_title")
        assert game.change_mission("local", role, mission, commit=True) is not None
        after = game.role("local", role)
        assert after["experience"] == before["experience"] + 7
        assert after["skill_soul"] == (before["skill_soul"] or 0) + 3
        assert game.change_mission("local", role, mission, commit=True) is None
        assert game.role("local", role) == after
        with web.transaction(write=True) as db:
            assert mission_store.mission_stage(db, role, mission_id) == mission_store.TURNED_IN
            assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == silver + 11
            assert [(stack.item_id, stack.quantity) for stack in load_bag(db, role).values()] == [(reward, 1)]
            assert not award_title(db, role, title, 1002)
            assert [tuple(row) for row in load_titles(db, role)] == [(title, 1001)]
