"""Exercise native treasure digging with owned maps and persisted quest progress."""

from functools import partial
from unittest.mock import Mock, patch

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer
from test_daily_mission_attempts import select
from test_personal_copy_trials import CONTACT, PUBLIC, START, fields, trial_profiles

from pwm.config.models import Settings
from pwm.db import missions
from pwm.db.wallet import wallet_balance
from pwm.game.global_inventory import BagItem, BagProfile, load_bag
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.game.global_world_time import DAY_SECONDS
from pwm.protocol.catalog import command_type

DIG, DIG_RESULT = 11611, 11488
MAP = 25640
MISSION = 5240
DAY = 200000


def test_treasure_map_spends_one_owned_unit_per_valid_dig_and_credits_the_quest(tmp_path):
    """Use a real stack at its configured site with no credit for false or repeated frames."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "treasure.sqlite3"
    scene, _, _, _ = trial_profiles()
    contact = {"data_id": CONTACT, "position": list(START), "radius": 0.3}
    quest = {
        "mission_id": MISSION,
        "prerequisite_id": None,
        "scene_class": PUBLIC,
        "npc": contact,
        "turn_in_npc": contact,
        "repeat_daily": True,
        "silver": 11,
        "action": {
            "item_operation": {
                "kind": "dig_treasure",
                "count_by": "operations",
                "count": 2,
                "item_id": MAP,
                "source_id": MAP,
                "scene_class": PUBLIC,
            }
        },
    }
    settings = Settings.model_validate(
        {
            "game": {
                "treasure_maps": [
                    {
                        "item_id": MAP,
                        "scene_class": PUBLIC,
                        "position": list(START),
                        "radius": 0.2,
                        "min_level": 1,
                        "silver": 3,
                    }
                ]
            }
        }
    )
    serve = partial(
        case.serve,
        scene,
        settings=settings,
        quest=quest,
        starting_stats=fixture.LAB_STARTING_STATS,
        bag=BagProfile(8, {MAP: BagItem(99, False)}),
    )
    now = Mock(return_value=DAY)
    request = command_type(DIG)

    def send(client, opcode, body):
        """Collect the application responses for one native request."""
        client.send(opcode, body)
        return practice.GlobalPracticeTest.replies(case, client)

    with serve() as (world, game):
        world.clock = now
        role = game.create_role("local", "Treasure Witness", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        assert game.grant_item("local", role, MAP, 3)
        with world.transaction() as database:
            (stack,) = load_bag(database, role).values()
            initial = wallet_balance(database, role, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0))
        action = request(f1=stack.guid, f2=0, f3=START[0], f4=START[1], f5=START[2])
        good = action.SerializeToString()
        with select(case, world, game, role) as client:
            assert fields(send(client, MISSION_ACCEPT, integer(1, MISSION)), MISSION_ACCEPT_RESULT)[0][2] == 1
            action.f3 += 0.5
            assert not fields(send(client, DIG, action.SerializeToString()), DIG_RESULT)
            action.f3 = START[0]
            action.f1 += 1
            assert not fields(send(client, DIG, action.SerializeToString()), DIG_RESULT)
            sequence = client.sequence
            assert fields(send(client, DIG, good), DIG_RESULT)[0][1] == 1
            client.sequence = sequence
            client.send(DIG, good)
            assert not fields(practice.GlobalPracticeTest.replies(case, client), DIG_RESULT)
            assert fields(send(client, DIG, good), MISSION_STATE) == [{1: MISSION, 2: 0, 3: missions.COMPLETED}]
            assert fields(send(client, MISSION_COMMIT, integer(1, MISSION)), MISSION_COMMIT_RESULT)[0][2] == 1
            assert fields(send(client, MISSION_COMMIT, integer(1, MISSION)), MISSION_COMMIT_RESULT)[0][2] == 0
        with world.transaction() as database:
            (stack,) = load_bag(database, role).values()
            assert (stack.item_id, stack.quantity) == (MAP, 1)
            assert wallet_balance(database, role, SILVER_COIN, 0) == initial + 17

    with serve() as (world, game):
        now.return_value += DAY_SECONDS
        world.clock = now
        with select(case, world, game, role) as client:
            assert fields(send(client, MISSION_ACCEPT, integer(1, MISSION)), MISSION_ACCEPT_RESULT)[0][2] == 1
            assert fields(send(client, DIG, good), DIG_RESULT)[0][1] == 1
            assert not fields(send(client, DIG, good), DIG_RESULT)
        with world.transaction() as database:
            assert list(missions.snapshot(database, role)) == [(MISSION, missions.ACCEPTED, 1)]
            assert not load_bag(database, role)
            assert wallet_balance(database, role, SILVER_COIN, 0) == initial + 20


def test_treasure_map_opens_one_repeatable_battle_without_a_second_payment(tmp_path):
    """Use a map as the exclusive admission to a persisted daily private battle."""
    from test_personal_copy_trials import COPY, ENTER_SCENE, SKILL, TARGETS

    from pwm.game.global_combat import USE_SKILL
    from pwm.game.global_game import ENTER_SCENE_OK
    from pwm.game.global_missions import MISSION_SPECIAL_OPERATE

    case = fixture.GlobalGameTest()
    case.database = tmp_path / "treasure-hunt.sqlite3"
    scene, room, quests, combat = trial_profiles()
    quests = [row | {"repeat_daily": True} for row in quests]
    key, alternate = (row["mission_id"] for row in quests)
    other_map = MAP + 1
    settings = Settings.model_validate(
        {
            "game": {
                "treasure_maps": [
                    {
                        "item_id": item,
                        "scene_class": PUBLIC,
                        "position": list(START),
                        "radius": 0.2,
                        "min_level": 1,
                        "silver": 0,
                        "hunts": {str(mission): action},
                    }
                    for item, mission, action in ((MAP, key, 26), (other_map, alternate, 27))
                ]
            }
        }
    )
    serve = partial(
        case.serve,
        scene,
        settings=settings,
        quest=quests,
        combat=combat,
        extra_scenes=(room,),
        bag=BagProfile(8, {item: BagItem(99, False) for item in (MAP, other_map)}),
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    now = Mock(return_value=DAY)
    request = command_type(DIG)

    def send(client, opcode, *args):
        """Send a native operation and collect its responses."""
        client.send(opcode, b"".join(integer(field, value) for field, value in enumerate(args, 1)))
        return practice.GlobalPracticeTest.replies(case, client)

    def dig(client, action):
        """Collect acceptance and result from a real owned-map operation."""
        client.send(DIG, action)
        return practice.GlobalPracticeTest.replies(case, client)

    with serve() as (world, game):
        world.clock = now
        role = game.create_role("local", "Treasure Hunter", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        assert game.grant_item("local", role, MAP, 2)
        assert game.grant_item("local", role, other_map, 1)
        with world.transaction() as database:
            stacks = {stack.item_id: stack for stack in load_bag(database, role).values()}
        actions = {
            item: request(f1=stack.guid, f2=0, f3=START[0], f4=START[1], f5=START[2]).SerializeToString()
            for item, stack in stacks.items()
        }
        action = actions[MAP]
        with select(case, world, game, role) as client:
            assert fields(send(client, MISSION_ACCEPT, key), MISSION_ACCEPT_RESULT) == [{2: 0}]
            assert not fields(send(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)
            accepted = dig(client, action)
            assert fields(accepted, DIG_RESULT) == [{1: 1, 2: 26}]
            assert fields(accepted, MISSION_ACCEPT_RESULT)[0][2] == 1
            assert not fields(dig(client, action), DIG_RESULT)
            assert not fields(dig(client, actions[other_map]), DIG_RESULT)
            with world.transaction() as database:
                assert load_bag(database, role)[0].quantity == 1

    with serve() as (world, game):
        world.clock = now
        with select(case, world, game, role) as client:
            assert fields(send(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)[0][1] == COPY
            send(client, ENTER_SCENE_OK, 1)
            assert not fields(dig(client, action), DIG_RESULT)
            combat_clock = Mock(return_value=1_000_000_000)
            with patch("pwm.game.global_game.time_ns", combat_clock):
                for actor in TARGETS[0]:
                    combat_clock.return_value += 2_000_000_000
                    outcome = send(client, USE_SKILL, SKILL, actor)
            assert fields(outcome, ENTER_SCENE)[0][1] == PUBLIC
            send(client, ENTER_SCENE_OK, 1)
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT)[0][2] == 1
            assert not fields(dig(client, action), DIG_RESULT)
            assert not fields(dig(client, actions[other_map]), DIG_RESULT)
            now.return_value -= DAY_SECONDS
            assert not fields(dig(client, action), DIG_RESULT)
            now.return_value += 2 * DAY_SECONDS
            assert fields(dig(client, action), DIG_RESULT) == [{1: 1, 2: 26}]
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT)[0][2] == 0
            assert fields(send(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)[0][1] == COPY
            send(client, ENTER_SCENE_OK, 1)
            with patch("pwm.game.global_game.time_ns", combat_clock):
                for actor in TARGETS[0]:
                    combat_clock.return_value += 2_000_000_000
                    outcome = send(client, USE_SKILL, SKILL, actor)
            assert fields(outcome, ENTER_SCENE)[0][1] == PUBLIC
            send(client, ENTER_SCENE_OK, 1)
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT)[0][2] == 1
        with world.transaction() as database:
            (remaining,) = load_bag(database, role).values()
            assert (remaining.item_id, remaining.quantity) == (other_map, 1)
